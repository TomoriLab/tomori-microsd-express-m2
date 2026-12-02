// Node + avr8js 0.21.0. PYTHON names a Python 3 interpreter for independent keyed BLAKE2s.
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const {CPU, avrInstruction, SwitchBus, cpuRegister} = require("../../src/tests/watchdog_timing.cjs");

const base = 0x1e00, limit = 0x4000, hz = 20000000 / 6;
const fixtureKey = Buffer.from(Array.from({length: 32}, (_, i) => i + 1));
const witness = Buffer.from("544f4d4f5249375551a61378c24d90ef", "hex");
const dist = path.join(__dirname, "../dist");
const image = Buffer.alloc(limit, 255);
for (const [file, start, end] of [["boot.hex",0,base],["app.hex",base,limit]]) {
    for (const line of fs.readFileSync(path.join(dist,file),"ascii").trim().split(/\s+/)) {
        const rec = Buffer.from(line.slice(1),"hex");
        assert.equal(rec.reduce((s,b)=>s+b,0)&255, 0);
        if (rec[3] === 0) {
            const a = rec.readUInt16BE(1);
            assert(a >= start && a + rec[0] <= end);
            rec.copy(image,a,4,4+rec[0]);
        } else assert([1,3].includes(rec[3]));
    }
    for (let a=start; a<start+124; a+=4) {
        assert.equal(image.readUInt16LE(a),0x940c);
        const target = image.readUInt16LE(a+2)*2;
        assert(target>=start+124 && target<end);
    }
}

function release(number, bytes) {
    const head = Buffer.alloc(32);
    head.write("TOMORI7U"); head.writeUInt16LE(1,8); head.writeUInt16LE(0x709,10);
    head.writeUInt32LE(number,12); head.writeUInt32LE(limit-base,16); head.writeUInt32LE(base,20);
    const program = "import sys,hashlib; d=sys.stdin.buffer.read(); sys.stdout.buffer.write(hashlib.blake2s(d[32:],key=d[:32]).digest())";
    const tag = execFileSync(process.env.PYTHON || "python", ["-c", program], {input:Buffer.concat([fixtureKey,head,bytes])});
    return Buffer.concat([head,tag]);
}
function crc32(data) {
    let c=0xffffffff;
    for (const b of data) {
        c ^= b;
        for (let i=0;i<8;i++) c=(c>>>1)^((c&1)?0xedb88320:0);
    }
    return (~c)>>>0;
}

function scenario(name, factoryDir) {
    const shouldInstall = ["update","real-update","resume"].includes(name);
    const hasCandidate = shouldInstall || name==="low-supply" || name==="alias";
    const held = factoryDir !== undefined || (hasCandidate && name!=="resume");
    const flash = Uint8Array.from(image);
    const bytes = Buffer.from(image.subarray(base));
    const spi = Buffer.alloc(16384,255);
    const journal = Buffer.alloc(256,255);
    const old = Buffer.from(bytes);
    // Single differing page near the beginning for this MCU/NVM path test.
    // Both full spaces have real executable vectors; the portable replay uses two complete builds.
    for(let i=192;i<256;i++) old[i]^=1;
    if(name==="real-update") {
        const baseline = fs.readFileSync(path.join(__dirname,"../target/validation/baseline-app.bin"));
        old.fill(255); baseline.copy(old); // Normal application from the -ValidationBaseline build.
    }
    if(hasCandidate) flash.set(old,base);
    if(name==="resume") flash.set(bytes.subarray(192,224),base+192); // Torn page, old journal, no button.
    const accepted = release(1,hasCandidate ? old : bytes);
    accepted.copy(journal,0); journal.writeUInt32LE(crc32(accepted),64); journal[68]=0xa5;
    Buffer.from("TMR7-308-P0-LE1!").copy(journal,0xe0);
    if(hasCandidate) { release(2,bytes).copy(spi,0x100); bytes.copy(spi,0x200); }
    witness.copy(spi,0x3000);
    Buffer.from(witness.map((v)=>v^255)).copy(spi,0x3080);
    let unitKey = fixtureKey;
    let factoryFlash;
    if (factoryDir !== undefined) {
        // Consume the factory packer's actual artifacts, including its unit-specific tag.
        const read = (file, size) => {
            const data = fs.readFileSync(path.join(factoryDir, file));
            assert.equal(data.length, size, file);
            return data;
        };
        factoryFlash = read("flash.bin", limit);
        assert.deepEqual(factoryFlash.subarray(0,base), image.subarray(0,base));
        flash.set(factoryFlash);
        read("internal-eeprom.bin", journal.length).copy(journal);
        read("switch-eeprom.bin", spi.length).copy(spi);
        unitKey = read("key", 32);
        flash.fill(255, base, base+4); // The stored application cannot even execute its reset vector.
        flash[base+192] ^= 1;
        if (name === "factory-damaged-copy") spi[0x200+192] ^= 1;
    }
    const startingFlash = Buffer.from(flash);
    const cpu=new CPU(new Uint16Array(flash.buffer),0xff00);
    cpu.data.set(flash,0x8000); cpu.data.set(journal,0x1400); cpu.data.set(unitKey,0x1300);
    cpu.data[0x1288]=base>>>8; cpu.data[0x1281]=0x44; cpu.data[0x1282]=2;
    if(name==="low-supply") cpu.data[0x8b]=1;
    if (name==="blank-key") cpu.data.fill(255,0x1300,0x1320);
    if (name==="bad-app") { cpu.data[0x8000+base+192]^=1; flash[base+192]^=1; }
    let address=0, control=0x30, activated=false, commands=0, pages=0, cc=-50, key=0;
    let readEntirePayload=false, retriedAfterPayload=false;
    const regs={
        get(p,a) {
            if (p===0 && a===0) return 0xc00812d8;
            if (p===0 && a===8) return 0x06040000;
            if (p===0 && a===0x308) return control;
            if (p===0 && a===0x30c) return address;
            if (p===1 && a===0x80) return 0;
            throw Error(`unexpected register read ${p}:${a}`);
        },
        put(p,a,v) {
            assert.equal(p,0);
            if(a===0x30c){ address=v; return; }
            assert.equal(a,0x308); assert.equal((v>>>16)&255,3); assert.equal(v&1,1);
            const index=address&65535;
            const physical = (2*index)&(name==="alias"?255:16383);
            if (physical===0x200+limit-base-2) readEntirePayload=true;
            if (physical===0x100 && readEntirePayload) retriedAfterPayload=true;
            address=((spi.readUInt16LE(physical)<<16)|index)>>>0; commands++;
        }
    };
    const bus=new SwitchBus(regs,0);
    cpu.readHooks[0x408]=()=>bus.input()|(held?0:64);
    cpu.readHooks[0x428]=()=>32;
    for(const [a,low] of [[0x401,true],[0x402,false]]) cpu.writeHooks[a]=(v)=>{bus.drive(v,low);return true;};
    cpu.writeHooks[0x425]=(v)=>{assert.equal(v&(8|16|1),0,"no uplink/SAFE/PGOOD during boot");return true;};
    let lastFeed=0, maxGap=0, minSP=0x3fff;
    cpu.onWatchdogReset=()=>{maxGap=Math.max(maxGap,cpu.cycles-lastFeed);lastFeed=cpu.cycles;};
    cpu.writeHooks[cpuRegister(0x34)]=(v)=>{cc=cpu.cycles;key=v;return true;};
    cpu.writeHooks[0x100]=(v)=>{assert.equal(v,6);assert.equal(key,0xd8);assert(cpu.cycles-cc<=4);activated=true;return true;};
    const pending=new Map();
    const nvWrite=(v,old,a)=>{pending.set(a,v);return true;};
    for(let i=0;i<limit;i++) cpu.writeHooks[0x8000+i]=nvWrite;
    for(let i=0;i<256;i++) cpu.writeHooks[0x1400+i]=nvWrite;
    cpu.writeHooks[0x1000]=(cmd)=>{
        assert.equal(key,0x9d); assert(cpu.cycles-cc<=4); key=0;
        if(cmd===4){pending.clear();return true;}
        assert.equal(cmd,3); assert.equal(cpu.data[0x8b]&1,0);
        const first=pending.keys().next().value;
        if(first>=0x8000) {
            assert(first>=0x8000+base && first%64===0); assert.equal(pending.size,64);
            for(const [a,v] of pending){assert.equal(a>>>6,first>>>6);flash[a-0x8000]=v;cpu.data[a]=v;}
            pages++;
        } else {
            assert.equal(pending.size,1); assert(first>=0x1400 && first<=0x14a4);
            cpu.data[first]=pending.get(first);
        }
        pending.clear();return true;
    };
    const negative=["bad-app","blank-key","factory-damaged-copy"].includes(name);
    let entered=false, instructions=0;
    const cyclesLimit=(hasCandidate || factoryDir!==undefined?300:negative?3:12)*hz;
    while(cpu.cycles<cyclesLimit){
        if(cpu.pc===base/2){entered=true;break;}
        if(name==="factory-damaged-copy" && retriedAfterPayload) break;
        assert(cpu.pc < base/2, "unexpected execution inside application before vector");
        if(activated && cpu.cycles-lastFeed>hz*0.25) throw Error(`watchdog expired at PC ${cpu.pc.toString(16)}`);
        avrInstruction(cpu);cpu.tick();instructions++;
        if((instructions&255)===0 && cpu.SP>0)minSP=Math.min(minSP,cpu.SP);
    }
    assert.equal(entered,!negative,`${name} PC=${cpu.pc.toString(16)} commands=${commands} cycles=${cpu.cycles}`);
    if(entered) {
        const target = flash[base+2] | (flash[base+3]<<8);
        avrInstruction(cpu);
        assert.equal(cpu.pc,target,"relocated application reset JMP word address");
    }
    assert(minSP>0x3800);
    if(name==="normal")assert.equal(commands,0);
    if (factoryDir !== undefined) {
        assert.deepEqual(Buffer.from(cpu.data.slice(0x1400,0x1500)),journal,"same-release repair preserves both journals");
        assert.deepEqual(Buffer.from(cpu.data.slice(0x1300,0x1320)),unitKey,"unit key preserved");
        if (negative) {
            assert(retriedAfterPayload,"corrupt staged copy must be fully checked before retry");
            assert.equal(pages,0);
            assert.deepEqual(Buffer.from(flash),startingFlash);
        } else {
            assert.equal(pages,2);
            assert.deepEqual(Buffer.from(flash),factoryFlash);
        }
    }
    if(shouldInstall){
        if(name==="real-update") assert(pages>1); else assert.equal(pages,1);
        assert.deepEqual(Buffer.from(flash.slice(base)),bytes);
        assert.equal(cpu.data[0x1400+96+68],0xa5);
        assert.deepEqual(Buffer.from(cpu.data.slice(0x1400+96,0x1400+96+64)),release(2,bytes));
    } else if(hasCandidate) {
        assert.equal(pages,0);assert.deepEqual(Buffer.from(flash.slice(base)),old);
        assert.equal(cpu.data[0x1400+96+68],0xff);
    }
    console.log(JSON.stringify({name,entered,cycles:cpu.cycles,
        milliseconds:+(1000*cpu.cycles/hz).toFixed(2),spiWordReads:commands,
        flashPages:pages,minimumSampledSP:minSP,maximumWdtGapMs:+(1000*maxGap/hz).toFixed(2)}));
}
const args = process.argv.slice(2);
if (args[0] === "--factory-recovery" && args.length === 2) {
    scenario("factory-restore", args[1]);
    scenario("factory-damaged-copy", args[1]);
} else {
    for (const name of (args.length ? args : ["normal","bad-app","blank-key","alias","low-supply","update","resume"])) scenario(name);
}
