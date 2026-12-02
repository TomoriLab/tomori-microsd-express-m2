// Replay with Node.js and avr8js 0.21.0. Pass the HEX and the bench EEPROM as arguments.
// AVR8js uses its AVR core cycle model. GPIO and the I2C switch are modeled here.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { CPU, avrInstruction } = require(process.env.A7_AVR8JS || "avr8js");

// avr8js maps OUT/IN indexes to its classic AVR data-space aliases (+0x20).
const cpuRegister = (io) => 0x20 + io;

function checkVectorsAndDelays(flash) {
    const words = new Uint16Array(flash.buffer);
    for (let vector = 0; vector < 31; vector++) {
        assert.equal(words[vector * 2], 0x940c, "absolute JMP at each vector");
        const cpu = new CPU(words,0xff00);
        cpu.pc = vector * 2;
        cpu.SP = 0x1234;
        cpu.data[1] = 0xa5;
        cpu.data[cpuRegister(0x3f)] = 0xff;
        let step = 0, unlocked = -100, resetRequested = false;
        cpu.writeHooks[cpuRegister(0x34)] = (v) => {
            assert.equal(v,0xd8);
            unlocked = step;
            return true;
        };
        cpu.writeHooks[0x41] = (v) => {
            assert.equal(v,1);
            assert(step - unlocked > 0 && step - unlocked <= 4);
            resetRequested = true;
            return true;
        };
        const resetAbiReady = () => cpu.SP === 0x3fff && cpu.data[1] === 0 && !cpu.data[cpuRegister(0x3f)];
        for (; step < 18 && !(vector === 0 ? resetAbiReady() : resetRequested); step++) avrInstruction(cpu);
        assert(vector === 0 ? resetAbiReady() : resetRequested, "vector " + vector);
    }

    const countCycles = (prefix,expected) => {
        const matches = [];
        for (let p = 0; p <= words.length - prefix.length; p++) {
            if (prefix.every((w,i) => words[p+i] === w)) matches.push(p);
        }
        assert.equal(matches.length,1,"pinned delay loop with " + expected + " cycles");
        const cpu = new CPU(words,0xff00);
        cpu.pc = matches[0];
        cpu.data[1] = 0;
        while (words[cpu.pc] !== 0x9508 && cpu.cycles <= expected) avrInstruction(cpu);
        assert.equal(words[cpu.pc],0x9508,"delay must end in RET");
        assert.equal(cpu.cycles,expected);
    };
    // Locate the loop by its start, then run the emitted instructions to RET.
    // Returning from the function is excluded from the nominal delay budget.
    const ldi = (reg,value) => 0xe000 | ((value & 0xf0) << 4) | ((reg-16) << 4) | (value & 15);
    for (const [n,cycles] of [[3,17],[66,334]]) countCycles([ldi(24,n),0xb79f,0x958a],cycles);
    for (const [n,cycles] of [[476,3334],[1904,13334]]) {
        countCycles([ldi(24,n & 255),ldi(25,n >> 8),0xb72f,0x9701],cycles);
    }
    console.log(JSON.stringify({vectors:31, resetStack:"0x3fff", resetR1:0, resetSreg:0,
        unexpectedVectorsReset:30, delayCycles:[17,334,3334,13334]}));
}

function loadFlash(filename) {
    const flash = new Uint8Array(16384).fill(0xff);
    for (const line of fs.readFileSync(filename, "utf8").trim().split(/\s+/)) {
        assert.equal(line[0], ":");
        const record = Buffer.from(line.slice(1), "hex");
        assert.equal(record.reduce((sum, b) => sum + b, 0) & 255, 0);
        if (record[3] === 0) {
            flash.set(record.subarray(4, 4 + record[0]), record.readUInt16BE(1));
        } else {
            assert.equal(record[3], 1, "Expected a 16 KiB MCU image without an extended address");
        }
    }
    return flash;
}

function loadSwitch(filename) {
    const memory = new Map();
    const put = (port, address, value) => memory.set(port * 0x10000 + address, value);
    const get = (port, address) => memory.get(port * 0x10000 + address) ?? 0;
    for (const [port, address, value] of [
        [0, 0, 0xc00812d8], [0, 0x308, 16], [0, 0x508, 20],
        // DS43484 9.3.188 resets the expander to 40-bit mode. The PCB straps enable hotplug.
        [0, 0x50c, 0x80e2], [0, 0x68, 0x0052a410], [1, 0x68, 0x0162a410],
    ]) put(port, address, value);
    const image = fs.readFileSync(filename);
    assert.equal(image.length, 16384);
    assert.equal(image.readUInt16LE(0), 0x1516);
    for (let i = 4; i < image.readUInt16LE(2); i += 8) {
        put(image.readUInt16LE(i), image.readUInt16LE(i + 2) * 4, image.readUInt32LE(i + 4));
    }
    return { get, put };
}

// Open-drain PA1 SDA and PA2 SCL. Decode bits completed on the bus so no
// program-counter addresses or Rust symbol names are needed in this harness.
class SwitchBus {
    constructor(registers, extraLowPolls, failure) {
        this.regs = registers;
        this.extraLowPolls = extraLowPolls;
        this.master = 0;
        this.actualClock = true;
        this.slaveLow = false;
        this.stretch = 0;
        this.active = false;
        this.clocks = 0;
        this.reads = 0;
        this.writes = 0;
        this.failure = failure;
        this.injected = false;
    }
    drive(mask, low) {
        const previous = this.master;
        this.master = low ? previous | mask : previous & ~mask;
        if ((previous ^ this.master) & 4) {
            if (this.master & 4) {
                if (this.actualClock) this.falling();
                this.actualClock = false;
            } else {
                this.stretch = this.extraLowPolls;
                this.clocks++;
                if (!this.stretch) this.rising();
            }
        }
        if (((previous ^ this.master) & 2) && this.actualClock && !this.slaveLow) {
            if (this.master & 2) {
                this.active = true;
                this.clocked = false;
                this.count = 0;
                this.bytes = [];
                this.accumulator = 0;
                this.readData = null;
                this.nacked = false;
            } else if (this.active) {
                this.stop();
                this.active = false;
            }
        }
    }
    input() {
        if (this.failure === "stuck SCL" && this.reads + this.writes >= 3) {
            this.injected = true;
            this.actualClock = false;
            return 2;
        }
        if (!(this.master & 4) && !this.actualClock) {
            if (this.stretch) this.stretch--;
            else this.rising();
        }
        return (this.actualClock ? 4 : 0) | (!(this.master & 2) && !this.slaveLow ? 2 : 0);
    }
    rising() {
        if (this.failure === "stuck SCL" && this.injected) return;
        this.actualClock = true;
        if (!this.active) return;
        this.clocked = true;
        const phase = this.count % 9;
        if (this.readData !== null) {
            const i = Math.floor(this.count / 9) - 1;
            this.slaveLow = i < 4 && phase < 8 && !(this.readData[i] & (1 << (7 - phase)));
        } else if (phase < 8) {
            this.accumulator = (this.accumulator << 1) | (this.master & 2 ? 0 : 1);
        } else {
            this.nacked = this.failure === "address NACK" && this.reads + this.writes >= 3;
            this.injected ||= this.nacked;
            this.slaveLow = !this.nacked;
        }
    }
    falling() {
        this.slaveLow = false;
        if (!this.active) return;
        // The edge immediately after START precedes the first data clock.
        if (!this.clocked) return;
        this.clocked = false;
        if (this.count % 9 === 8 && this.readData === null) {
            this.bytes.push(this.accumulator);
            this.accumulator = 0;
            if (this.bytes.length === 1 && this.bytes[0] === 0xdf) {
                this.readData = Buffer.alloc(4);
                this.beforeRead?.(this.port, this.addr);
                this.readData.writeUInt32BE(this.regs.get(this.port, this.addr));
            }
        }
        this.count++;
    }
    stop() {
        if (this.nacked) return;
        if (this.bytes[0] === 0xdf) {
            assert.equal(this.count, 45);
            this.reads++;
            this.afterRead?.(this.port, this.addr);
            return;
        }
        assert.equal(this.bytes[0], 0xde);
        this.port = this.bytes[2] * 2 + (this.bytes[3] >> 7);
        this.addr = (this.bytes[3] & 3) * 1024 + this.bytes[4] * 4;
        if (this.bytes[1] === 3) {
            assert.equal(this.bytes.length, 9);
            const value = Buffer.from(this.bytes.slice(5)).readUInt32BE();
            this.regs.put(this.port, this.addr, value);
            this.writes++;
            this.afterWrite?.(this.port, this.addr, value);
        } else {
            assert.equal(this.bytes[1], 4);
            assert.equal(this.bytes.length, 5);
        }
    }
}

function run(flash, eeprom, extraLowPolls, failure = null, service = null, baseline = false) {
    const hz = 3333333;
    const cpu = new CPU(new Uint16Array(flash.buffer), 0xff00);
    cpu.data.set(flash, 0x8000); // tinyAVR 1-series memory-mapped flash window
    const bus = new SwitchBus(loadSwitch(eeprom), extraLowPolls, failure);
    // The historical timing binary was captured after the expander was configured.
    if (baseline) bus.regs.put(0, 0x50c, 0x80ea);
    let armed = false, linked = false, lastFeed = 0, firstFeed, maxGap = 0, step = 0, unlockStep = -100;
    const checkpoints = [];
    cpu.readHooks[0x428] = () => 32; // PB5 high, upstream reset deasserted
    cpu.readHooks[0x408] = () => bus.input();
    for (const [address, low] of [[0x401, true], [0x402, false]]) {
        cpu.writeHooks[address] = (v) => { bus.drive(v, low); return true; };
    }
    cpu.writeHooks[cpuRegister(0x34)] = (v) => {
        assert.equal(v,0xd8);
        unlockStep = step;
        return true;
    };
    cpu.writeHooks[0x100] = (v) => {
        assert(step - unlockStep > 0 && step - unlockStep <= 4, "watchdog CCP write window");
        assert.equal(v, 6); // protected WDT.CTRLA 256-cycle selection
        armed = true; lastFeed = cpu.cycles; return true;
    };
    cpu.onWatchdogReset = () => {
        assert(armed);
        maxGap = Math.max(maxGap, cpu.cycles - lastFeed);
        firstFeed ??= cpu.cycles;
        lastFeed = cpu.cycles;
        checkpoints.push(bus.reads + bus.writes);
    };
    cpu.writeHooks[0x425] = (v) => {
        if (v & 8) linked = true;
        return true;
    };
    let retried = false;
    cpu.writeHooks[0x426] = (v) => {
        if (bus.injected && v & 8) retried = true; // outer retry explicitly inhibits the link
        return true;
    };
    for (; !linked && !retried && step < 2_000_000; step++) {
        avrInstruction(cpu);
        assert(!armed || cpu.cycles - lastFeed < hz / 4, "nominal 250 ms watchdog expired");
    }
    if (failure) {
        assert(retried);
        assert(!linked);
        // Outer entry, three completed transactions, next outer retry.
        assert.deepEqual(checkpoints, [0,1,2,3,3]);
        return {failure, retried, linked, completed: bus.reads + bus.writes, feeds: checkpoints.length};
    }
    assert(linked);
    assert.equal(bus.regs.get(0, 0x50c), 0x80ea);
    assert.equal(bus.reads, baseline ? 20 : 21);
    assert.equal(bus.writes, baseline ? 4 : 5);
    assert.deepEqual(checkpoints, Array.from({length: bus.reads + bus.writes + 1}, (_, i) => i));
    if (service) return exerciseService(cpu, bus, hz, lastFeed, service, baseline);
    return {extraLowPolls, reads: bus.reads, writes: bus.writes, sclEdges: bus.clocks, feeds: checkpoints.length,
        configureMs: (1000 * (cpu.cycles - firstFeed) / hz).toFixed(3),
        maxWatchdogGapMs: (1000 * Math.max(maxGap, cpu.cycles - lastFeed) / hz).toFixed(3), linked};
}

function exerciseService(cpu, bus, hz, lastFeed, scenario, baseline) {
    const thermal = scenario === "thermal";
    const injectNack = scenario === "late NACK";
    const slotPresent = 1 << 22;
    const powerOff = 1 << 10;
    let slotReads = 0, pressed = false, guards = 3, rail18 = 369, rail33 = 676;
    let adcChannel = 0, portB = 8, attention = false, fault = false, led = false;
    let retrained = false, gen2Observed = false, targetSet = false;
    let watchdogGap = 0, expired = false, previousCount = bus.reads + bus.writes;
    let unservicedTransfers = 0;
    cpu.onWatchdogReset = () => {
        watchdogGap = Math.max(watchdogGap, cpu.cycles - lastFeed);
        lastFeed = cpu.cycles;
        // During service there can also be a feed at a poll boundary.
        const transfers = bus.reads + bus.writes;
        unservicedTransfers = Math.max(unservicedTransfers,transfers - previousCount);
        previousCount = transfers;
    };
    cpu.readHooks[0x408] = () => bus.input() | (pressed ? 0 : 64);
    cpu.readHooks[0x448] = () => guards;
    cpu.readHooks[0x424] = () => portB;
    cpu.writeHooks[0x425] = (v) => {
        portB |= v;
        if (v & 16) {
            assert(!thermal && !injectNack && attention && slotReads === 19 && !guards && !rail18 && !rail33);
            led = true;
        }
        return true;
    };
    cpu.writeHooks[0x426] = (v) => { portB &= ~v; return true; };
    cpu.writeHooks[0x441] = (v) => { attention ||= !!(v & 4); fault ||= !!(v & 8); return true; };
    cpu.writeHooks[0x606] = (v) => { adcChannel = v; return true; };
    cpu.readHooks[0x60b] = () => 1;
    const adc = () => {
        assert(adcChannel === 4 || adcChannel === 5);
        return adcChannel === 4 ? rail18 : rail33;
    };
    cpu.readHooks[0x610] = () => adc() & 255;
    cpu.readHooks[0x611] = () => adc() >>> 8;
    bus.regs.put(0, 0x53c, 1);
    bus.regs.put(1, 0x78, (1 << 29) | (3 << 16));
    bus.regs.put(1, 0x98, 3);
    bus.beforeRead = (p,a) => {
        if (p !== 1 || a !== 0x80) return;
        slotReads++;
        if (!thermal) {
            pressed = slotReads >= 5 && slotReads <= 8;
            guards = slotReads >= 10 ? 0 : slotReads === 9 ? 2 : 3;
            if (slotReads >= 10) rail18 = 0;
            if (slotReads >= 11) rail33 = 0;
        }
        bus.regs.put(p,a,slotPresent | (!thermal && slotReads >= 9 ? powerOff : 0));
    };
    bus.afterRead = (p,a) => {
        if (p === 1 && a === 0x80) {
            // Begin stretching before the next multi-transaction service iteration.
            if (thermal && slotReads === 127) bus.extraLowPolls = 60;
            if (!thermal && slotReads === 17) bus.extraLowPolls = 155;
            if (injectNack && slotReads === 18) bus.failure = "address NACK";
        }
        if (retrained && p === 1 && a === 0x78) gen2Observed = true;
    };
    bus.afterWrite = (p,a,value) => {
        assert(thermal && p === 1);
        if (a === 0x98 && value === 2) targetSet = true;
        else {
            assert(targetSet && a === 0x78 && value === 32);
            retrained = true;
            bus.regs.put(1,0x78,(1 << 29) | (2 << 16));
            bus.extraLowPolls = 0;
        }
    };
    const done = () => thermal ? gen2Observed : injectNack ? fault : led;
    for (let count = 0; !done() && count < 12_000_000; count++) {
        avrInstruction(cpu);
        const gap = cpu.cycles - lastFeed;
        if (gap >= hz / 4) {
            watchdogGap = Math.max(watchdogGap,gap);
            expired = true;
            break;
        }
    }
    assert.equal(expired, baseline, scenario);
    if (!baseline) {
        assert(done(), scenario);
        assert.equal(unservicedTransfers,1,scenario);
        assert(portB & 8, "upstream gate must stay open during slot service");
        if (injectNack) assert(bus.injected && !led);
    }
    return {service:scenario, stretchedLowPolls:thermal ? 60 : 155, expired,
        maxWatchdogGapMs:(1000 * watchdogGap / hz).toFixed(3), slotReads, gen2Observed, led, fault};
}

module.exports = { CPU, avrInstruction, SwitchBus, loadFlash, loadSwitch, cpuRegister };

if (require.main === module) {
    const [hex, eeprom, baselineHex] = process.argv.slice(2);
    const flash = loadFlash(hex);
    checkVectorsAndDelays(flash);
    for (const stretch of [0, 8]) console.log(JSON.stringify(run(flash, eeprom, stretch)));
    for (const failure of ["address NACK", "stuck SCL"]) console.log(JSON.stringify(run(flash, eeprom, 0, failure)));
    for (const scenario of ["thermal", "late LED", "late NACK"]) {
        console.log(JSON.stringify(run(flash,eeprom,0,null,scenario)));
    }
    if (baselineHex) {
        for (const scenario of ["thermal", "late LED"]) {
            console.log(JSON.stringify(run(loadFlash(baselineHex),eeprom,0,null,scenario,true)));
        }
    }
}
