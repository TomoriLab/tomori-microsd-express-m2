// node firmware_cosim.cjs <ngspice CSV directory> <results directory>
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createHash } = require("node:crypto");
const { CardOperator, runOperatorSuite } = require("./operator.cjs");
const { CPU, avrInstruction, SwitchBus, loadFlash, loadSwitch, cpuRegister } =
    require("../../work/A7-routing/rust/src/tests/watchdog_timing.cjs");

const ROOT = path.resolve(__dirname,"../..");
const FW = path.join(ROOT,"work/A7-routing/rust/dist/tomori-a7-attiny1616.hex");
const EEPROM = path.join(ROOT,"work/A7-routing/a7_eeprom_bench_only.bin");
const HZ = 20_000_000 / 6;
const VREF = 2.5, VLOW = 8 * 2 * VREF / 1024;
const BOD = 2.7; // assumed reset boundary; the HEX contains no fuse programming.
const MS = HZ / 1000;
const SOURCE = "https://onlinedocs.microchip.com/oxy/GUID-9175774B-9B45-45D7-A62D-28F07E411073-en-US-4/GUID-2B44FE8E-8629-4DEA-B069-591530964693.html";
const hash = (data) => createHash("sha256").update(data).digest("hex");
const round = v => Number.isFinite(v) ? Number(v.toFixed(6)) : null;

class Wave {
    constructor(file) {
        const data = fs.readFileSync(file);
        this.sha256 = hash(data);
        const [header,...lines] = data.toString("utf8").trim().split(/\r?\n/);
        this.columns = header.trim().split(",");
        this.index = Object.fromEntries(this.columns.map((v,i) => [v,i]));
        for (const k of ["time_s","protected_v","host_power_on","perst_n_v","refclk_enable_v",
                         "refclk_isolated","card18_v","card33_v","keep33_v"]) assert(k in this.index,k);
        this.rows = lines.map(line => line.split(",").map(Number));
        assert(this.rows.length > 1);
        assert(this.rows.every((r,i) => r.length === this.columns.length && r.every(Number.isFinite) &&
            (i===0 || this.time(i)>this.time(i-1))),"valid increasing ngspice samples");
    }
    time(i) {return this.rows[i][this.index.time_s] * 1000;}
    value(name,ms) {
        const k = this.index[name], last = this.rows.length-1;
        if (ms <= this.time(0)) return this.rows[0][k];
        if (ms >= this.time(last)) return this.rows[last][k];
        let l=0,r=last;
        while (r-l>1) {const m=(l+r)>>1; if (this.time(m)<=ms) l=m; else r=m;}
        return this.rows[l][k] + (this.rows[r][k]-this.rows[l][k]) * (ms-this.time(l))/(this.time(r)-this.time(l));
    }
    crossing(name,threshold,falling=true) {
        const k=this.index[name];
        for (let i=1;i<this.rows.length;i++) {
            const a=this.rows[i-1][k], b=this.rows[i][k];
            if (falling ? a>=threshold && b<threshold : a<=threshold && b>threshold) {
                return this.time(i-1) + (this.time(i)-this.time(i-1))*(threshold-a)/(b-a);
            }
        }
        return null;
    }
}

function experiment(flash,wave,opts) {
    const cpu = new CPU(new Uint16Array(flash.buffer),0xff00);
    cpu.data.set(flash,0x8000);
    const bus = new SwitchBus(loadSwitch(EEPROM),0,null);
    const now = () => cpu.cycles/MS;
    const trace = [], events = [];
    let origin = Infinity, active = true, pressed = false, outputB = 0, dirC = 0;
    let linkTime=null, requestTime=null, commandTime=null, indicated=null, stopped=null, hostOff=false;
    let offSnapshot=false, offCompleted=false, firstOffRead=null, witness=null;
    let presenceSnapshot=true;
    let recordedLow18=false, recordedLow33=false, lastGuards=3, last18=1023;
    let maxGap=0, lastWdr=null, unsafeReason=[], unsafeRises=0;
    const phaseEvents = {};
    let visible = false, shuntOn = Boolean(opts.indicator?.shunt);
    let reapplyOrigin = Infinity, reapplyStart = Infinity;
    const v = (name,t=now()) => t >= reapplyStart
        ? opts.reapply.value(name, t - reapplyOrigin) : wave.value(name, t - origin);
    const operator = opts.operator && new CardOperator(opts.operator, {
        schedule, now, ledOn: () => visible, record: (...args) => record(...args), revoke,
    });
    const record = (event,detail="",t=now()) => {
        trace.push([round(t),event,Number(hostOff),round(v("protected_v",t)),round(v("perst_n_v",t)),
            round(v("refclk_enable_v",t)),round(v("card18_v",t)),round(v("card33_v",t)),Number(visible),detail]);
        if (operator) operator.events.push({
            time_ms: round(t), event, detail, card: operator.card, led: visible,
            pb4_high: Boolean(outputB & 16), q45_conducting: shuntOn,
            host_off: hostOff, mcu_voltage_v: round(v("protected_v", t)), reset_v: round(v("perst_n_v", t)),
            refclk_isolated: v("refclk_isolated", t) >= 0.5, card18_v: round(v("card18_v", t)),
            card33_v: round(v("card33_v", t)),
        });
    };
    function schedule(t,fn) {
        events.push({cycle:Math.round(t*MS), fn});
        events.sort((a,b)=>a.cycle-b.cycle);
    }
    function switchShunt(on, at) {
        if (!opts.indicator?.shunt) return;
        schedule(at + opts.indicator.shunt_settling_allowance_us / 1000, () => {
            shuntOn = on;
            record(on ? "indicator_shunted" : "indicator_released", "U42 RUN_OK drives Q45 across D11");
            updateIndicator();
        });
    }
    function revoke() {
        hostOff = false;
        record("host_withdraws_off", "Host clears the P1 slot power-off bit");
        const hp = now() + opts.expanderDelay;
        schedule(hp, () => {
            if (opts.reapply) {
                const reference = opts.reapply.crossing("host_power_on", .5, false);
                assert(Number.isFinite(reference), "Missing expander power-on edge");
                reapplyStart = hp;
                reapplyOrigin = hp - reference;
                for (const [rail, volts] of [["card33_v", 3], ["card18_v", 1.65]]) {
                    const restored = opts.reapply.crossing(rail, volts, false);
                    assert(restored > reference, "Reapplication must restore " + rail);
                    schedule(reapplyOrigin + restored, () => record("analog_restored_" + rail));
                }
            }
            record("slot_power_io_on", opts.reapply ? "Replay solved loaded-card reapplication" :
                "Legacy R10 withdrawal fixture keeps the discharged rails fixed");
            switchShunt(operator.card !== null, hp);
        });
    }
    function startWave(eventTime) {
        const reference = opts.mode==="brownout" ? 5 : wave.crossing("host_power_on",0.5);
        assert(Number.isFinite(reference),"missing power command in input waveform");
        origin=eventTime-reference;
        for (const [id,net,threshold,down] of [
            ["reset_low","perst_n_v",0.65,true], ["clock_low","refclk_enable_v",0.60,true],
            ["isolated","refclk_isolated",0.5,false], ["rail18_low","card18_v",VLOW,true],
            ["rail33_low","card33_v",VLOW,true], ["keep33_low","keep33_v",0.65,true],
            ["bod","protected_v",BOD,true],
        ]) {
            const relative=wave.crossing(net,threshold,down);
            if (relative===null) continue;
            const t=origin+relative;
            if(t<now()-0.0005) throw Error("analog transition precedes playback: "+id);
            phaseEvents[id]=t;
            schedule(t,()=>{
                record("analog_"+id,"threshold="+threshold,t);
                if(id==="bod") {
                    active=false; stopped=t;
                    outputB=0;
                    updateIndicator();
                    record("mcu_reset_held","2.7V assumed BOD; stop instruction execution",t);
                }
            });
        }
    }
    function onAttention(t) {
        if(requestTime!==null) return;
        requestTime=t;
        record("attention_assert","PC2 open drain",t);
        // These timings are host/expander model inputs, independent of any I2C-read count.
        const decision=t+opts.hostDelay;
        if(opts.mode==="deny") {
            schedule(decision,()=>record("host_no_approval","P1 slot power remains on",decision));
        } else if(opts.mode==="brownout") {
            startWave(decision);
            schedule(decision,()=>record("input_power_drop","host still requests power",decision));
        } else {
            const hp=decision+opts.expanderDelay;
            startWave(hp);
            schedule(decision,()=>{
                hostOff=true; commandTime=decision;
                record("host_slot_off","modeled host writes P1 Slot Control.PowerControllerControl",decision);
            });
            schedule(hp,()=>{
                record("slot_power_io_off","ngspice HP power transition",hp);
                switchShunt(false, hp);
            });
        }
    }
    // Host PERST# is released and the card is initially powered and present.
    cpu.readHooks[0x428]=()=>32;
    cpu.readHooks[0x408]=()=>bus.input() | (pressed?0:64);
    for(const [reg,low] of [[0x401,true],[0x402,false]]) cpu.writeHooks[reg]=x=>{bus.drive(x,low);return true;};
    cpu.readHooks[0x448]=()=>{
        // U43/U44 non-inverting monitors. During a falling transition we only
        // treat a pin as low when it has reached the guaranteed 0.65 V VIL.
        const pins=(v("perst_n_v")>0.65?1:0) | (v("refclk_enable_v")>0.65?2:0);
        if(pins!==lastGuards) record("mcu_guard_sample","PC0/PC1="+pins);
        lastGuards=pins;
        return pins;
    };
    cpu.readHooks[0x424]=()=>outputB;
    cpu.writeHooks[0x425]=x=>{
        const previous=outputB; outputB|=x;
        if ((x&8) && !(previous&8)) {
            linkTime=now();record("upstream_link_enable");
            // Slow-bus test begins in service, after configuration.
            bus.extraLowPolls=opts.stretch;
        }
        if ((x & 16) && !(previous & 16)) {
            record("pb4_asserted");
            updateIndicator();
        }
        return true;
    };
    function updateIndicator() {
        const next = Boolean(outputB & 16) && !shuntOn && active;
        if (visible === next) return;
        visible = next;
        if (visible) {
            indicated=now();
            const conditions = {
                requested: requestTime!==null, host_commanded:hostOff, host_read_completed:offCompleted,
                ordered_adc_witness:witness!==null, powered:active && v("protected_v")>=BOD,
                command_before_guards:commandTime!==null && commandTime<=phaseEvents.reset_low,
                perst_asserted:v("perst_n_v")<=0.65, clock_isolated:v("refclk_isolated")>=0.5,
                rail18_low:v("card18_v")<VLOW, rail33_low:v("card33_v")<VLOW,
                guards_in_order:Number.isFinite(phaseEvents.reset_low) && phaseEvents.reset_low<=phaseEvents.clock_low,
                discharge_in_order:Number.isFinite(phaseEvents.clock_low) && phaseEvents.clock_low<=phaseEvents.rail18_low
                    && phaseEvents.rail18_low<=phaseEvents.rail33_low,
            };
            const bad=Object.keys(conditions).filter(k=>!conditions[k]);
            if(bad.length) unsafeRises++;
            unsafeReason.push(...bad);
            record("safe_led_rise",bad.length?"UNSAFE "+bad.join("+"):"externally checked conditions hold");
            operator?.sawLight();
        } else {
            record("safe_led_fall");
            operator?.lostLight();
        }
    }
    cpu.writeHooks[0x426]=x=>{
        const previous=outputB;outputB&=~x;
        if((previous&16)&&!(outputB&16)){
            record("pb4_cleared");
            updateIndicator();
        }
        return true;
    };
    for(const [reg,add] of [[0x441,true],[0x442,false]]) cpu.writeHooks[reg]=x=>{
        const previous=dirC;dirC=add?dirC|x:dirC&~x;
        if((dirC&4)&&!(previous&4))onAttention(now());
        if(!(dirC&4)&&(previous&4))record("attention_release");
        if((dirC&8)&&!(previous&8))record("slot_fault_assert");
        return true;
    };
    let channel=0, sampleDelay=0, adcStart=-Infinity, sampleAt=-Infinity, readyAt=-Infinity, code=0, latched=false;
    cpu.writeHooks[0x605]=x=>{sampleDelay=x&31;return true;};
    cpu.writeHooks[0x606]=x=>{channel=x;return true;};
    cpu.writeHooks[0x608]=x=>{
        assert.equal(x,1);assert(channel===4 || channel===5);
        adcStart=cpu.cycles; sampleAt=adcStart+(2+sampleDelay)*16; readyAt=adcStart+(13+sampleDelay)*16;
        latched=false;
        return true;
    };
    cpu.readHooks[0x60b]=()=>{
        if(cpu.cycles<readyAt) return 0;
        if(!latched) {
            latched=true;
            const t=sampleAt/MS;
            const rail=(channel===4?"card18_v":"card33_v");
            code=Math.min(1023,Math.max(0,Math.floor(1024*v(rail,t)/(2*VREF))));
            if(channel===4)last18=code;
            if(code<8 && !(channel===4?recordedLow18:recordedLow33)) {
                record("adc_first_low",rail+" code="+code,t);
                if(channel===4)recordedLow18=true; else recordedLow33=true;
            }
            if(channel===5 && offCompleted && !lastGuards && last18<8 && code>=8 && witness===null) {
                witness=t;record("adc_ordered_witness","first post-OFF pair with 1.8V discharged and 3.3V above threshold",t);
            }
        }
        return 1;
    };
    cpu.writeHooks[0x60b]=()=>true;
    cpu.readHooks[0x610]=()=>code&255;cpu.readHooks[0x611]=()=>code>>>8;
    cpu.writeHooks[cpuRegister(0x34)]=()=>true;
    cpu.writeHooks[0x100]=x=>{assert.equal(x,6);lastWdr=cpu.cycles;return true;};
    cpu.onWatchdogReset=()=>{maxGap=Math.max(maxGap,cpu.cycles-lastWdr);lastWdr=cpu.cycles;};
    bus.beforeRead=(port,addr)=>{
        if(port===1 && addr===0x80) {
            offSnapshot=hostOff;
            presenceSnapshot = !operator || operator.card !== null;
            bus.regs.put(1,0x80,(presenceSnapshot?1<<22:0)|(hostOff?1<<10:0));
        }
    };
    bus.afterRead=(port,addr)=>{
        if (operator && port===1 && addr===0x80) operator.slotRead(presenceSnapshot);
        if(port===1 && addr===0x80 && offSnapshot && !offCompleted) {
            offCompleted=true;firstOffRead=now();record("mcu_host_off_received","last byte received and STOP observed");
        }
    };
    for (const [time,next] of [[180,true],[180.35,false],[180.85,true],[181.15,false],[182,true],
                               [290,false],[290.3,true],[291,false]]) {
        schedule(time,()=>{pressed=next;record(next?"button_contact_closed":"button_contact_open","modeled contact bounce",time);});
    }
    record("start","powered operating point; host PERST# already released",0);
    const end=opts.endMs??650;
    while (active && now()<end) {
        while(events.length && events[0].cycle<=cpu.cycles) events.shift().fn();
        if(!active) break;
        if(lastWdr!==null && cpu.cycles-lastWdr>HZ/4) throw Error(opts.name+": unexpected watchdog reset");
        avrInstruction(cpu);
    }
    assert(linkTime!==null && requestTime!==null,opts.name+": link or attention did not occur");
    if(opts.mode==="brownout") assert(stopped!==null,"MCU supply must cross BOD assumption");
    if (opts.mode==="eject") assert(firstOffRead!==null,"P1 OFF not received");
    if (!stopped) record("end","bounded observation",end);
    trace.sort((a,b)=>a[0]-b[0]);
    return {trace, operator, stats:{
        name:opts.name,wave:opts.wave,host_delay_ms:opts.hostDelay,expander_delay_ms:opts.expanderDelay,
        extra_scl_low_polls:opts.stretch,link_ms:round(linkTime),attention_ms:round(requestTime),host_off_ms:round(commandTime),
        mcu_off_received_ms:round(firstOffRead),rail_witness_ms:round(witness),safe_led_ms:round(indicated),
        modeled_bod_stop_ms:round(stopped),max_wdt_feed_gap_ms:round(maxGap/MS),
        unsafe_rises:unsafeRises,unsafe_reasons:[...new Set(unsafeReason)],
        analog_edges_ms:Object.fromEntries(Object.entries(phaseEvents).map(([k,t])=>[k,round(t)])),
        verdict:unsafeReason.length?"unsafe rising indication":indicated!==null?"safe indication witnessed":
            opts.mode==="deny"?"host did not authorize; LED off":stopped!==null?"no SAFE before model cutoff":
            witness===null?"host OFF seen; intermediate evidence missed; LED off":"LED off by observation end",
    }};
}

const faultCases=[
    ["buck_stuck_on","buck_stuck_on","eject",0],
    ["switch33_stuck_on","switch33_stuck_on","eject",0],
];
const normalCases=[
    ["host_denied","clean_eject","deny",0],["ack_clean","clean_eject","eject",0],
    ["ack_loaded","loaded_eject","eject",0],["ack_fast","fast_eject","eject",0],
    ["ack_slow_i2c","clean_eject","eject",8],["brownout","brownout","brownout",0],
];
function sweepPhases(flash, wave, config, first) {
    const stepMs = config.stretch ? 1 : .5;
    const offsets = [];
    const observations = [];
    let unsafe = 0;
    for (let i = 0; i < 17; i++) {
        const offset = i * stepMs;
        const stats = i === 0 && first ? first :
            experiment(flash, wave, {...config, hostDelay: config.hostDelay + offset}).stats;
        if (stats.safe_led_ms !== null) offsets.push(offset);
        unsafe += stats.unsafe_rises;
        if (config.name === "earliest_hold_slow_i2c") {
            observations.push({offset_ms: offset, host_delay_ms: stats.host_delay_ms,
                host_off_ms: stats.host_off_ms, mcu_off_received_ms: stats.mcu_off_received_ms,
                rail_witness_ms: stats.rail_witness_ms, safe_led_ms: stats.safe_led_ms,
                extra_scl_low_polls: stats.extra_scl_low_polls, unsafe_rises: stats.unsafe_rises});
        }
    }
    return {name: config.name, base_host_delay_ms: config.hostDelay, offset_step_ms: stepMs,
        phases: 17, qualified: offsets.length, unsafe_rises: unsafe, qualifying_offsets_ms: offsets,
        ...(observations.length ? {observations} : {})};
}
function replayCircuit(waveDir,outputDir,suite,flash) {
    const waves={};
    const manifest=JSON.parse(fs.readFileSync(path.join(waveDir, "analog-manifest.json"), "utf8"));
    const cases=suite==="faults" ? faultCases : normalCases;
    const summary={format:1,firmware_full_flash_sha256:hash(flash),eeprom_sha256:hash(fs.readFileSync(EEPROM)),
        adc_timing_source:SOURCE,clock_hz:HZ,adc_vref_v:VREF,adc_voltage_divider:2,adc_sample_cycles:18,
        adc_conversion_cycles:29,adc_clock_divider:16,adc_discharge_boundary_v:VLOW,assumed_mcu_cutoff_v:BOD,
        phase_definition:"Host decision follows the first actual PC2 attention falling edge. Host decision precedes physical HP expander output by modeled latency. No host OS or enumeration is emulated.",
        power_boundary:"Initially energized operating point; simulation halts the CPU and floats GPIO at 2.7 V. The fixture's factory fuse profile disables BOD. Actual behavior during supply collapse is unverified.",
        interpolation:"Linear interpolation between ngspice samples, steady endpoints held outside the CSV interval.",
        waveform_sha256:{},cases:[],phase_sweep:[]};
    fs.mkdirSync(outputDir,{recursive:true});
    const headings="time_ms,event,host_power_off,mcu_v,perst_n_v,refclk_enable_v,card18_v,card33_v,safe_led,detail\n";
    for(const [name,waveName,mode,stretch] of cases) {
        const wave=waves[waveName]??=new Wave(path.join(waveDir,waveName+".csv"));
        summary.waveform_sha256[waveName]=wave.sha256;
        const config={name,wave:waveName,mode,stretch,hostDelay:64.25,expanderDelay:0.73,indicator:manifest.indicator};
        const {trace,stats}=experiment(flash,wave,config);
        summary.cases.push(stats);
        fs.writeFileSync(path.join(outputDir,"cosim-"+name+".csv"),headings+trace.map(row=>row.join(",")).join("\n")+"\n");
        if(mode==="eject" && suite!=="faults") {
            // Vary the software command arrival relative to the independently
            // clocked ADC/I2C loop. Count every sampled phase, including misses.
            summary.phase_sweep.push(sweepPhases(flash, wave, config, stats));
        }
    }
    if (suite !== "faults" && manifest.shutdown_template_sha256) {
        const corner = new Wave(path.join(waveDir, "fast_grace.csv"));
        assert.equal(corner.sha256, manifest.fast_grace?.sha256, "Stale early 3.3 V cutoff corner");
        const config = {name: "earliest_hold_slow_i2c", mode: "eject", wave: "fast_grace", stretch: 8,
            hostDelay: 64.25, expanderDelay: .73, indicator: manifest.indicator};
        summary.fast_grace = {...sweepPhases(flash, corner, config), waveform_sha256: corner.sha256};
        if (summary.fast_grace.qualified !== 17 || summary.fast_grace.unsafe_rises) process.exitCode = 1;
    }
    fs.writeFileSync(path.join(outputDir,"cosim-summary.json"),JSON.stringify(summary,null,2)+"\n");
    for(const s of summary.cases) console.log(s.name,s.verdict,s.safe_led_ms);
    if(summary.cases.some(s=>s.unsafe_rises)||summary.phase_sweep.some(s=>s.unsafe_rises)) process.exitCode=1;
}

const [waveDir,outputDir,suite,...options] = process.argv.slice(2);
if (!waveDir || !outputDir) throw Error("Expected arguments: <waveform directory> <output directory>");
const flash=loadFlash(FW);
if (suite === "operator") {
    runOperatorSuite(waveDir, outputDir, options, {
        Wave, experiment, flash, normalCases, faultCases, flashHash: hash(flash),
        eepromHash: hash(fs.readFileSync(EEPROM)), lowVoltage: VLOW, brownoutVoltage: BOD,
    });
} else {
    if (suite && suite !== "faults") throw Error("Unknown co-simulation suite: " + suite);
    replayCircuit(waveDir,outputDir,suite,flash);
}
