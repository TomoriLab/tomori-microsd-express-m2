// Replay with Node.js and avr8js 0.21.0. Pass the HEX and the bench EEPROM as arguments.
// AVR8js uses its AVR core cycle model. GPIO and the I2C switch are modeled here.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { CPU, avrInstruction } = require(process.env.A7_AVR8JS || "avr8js");

function loadFlash(filename) {
    const flash = new Uint8Array(16384);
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
        [0, 0x50c, 10], [0, 0x68, 0x0052a410], [1, 0x68, 0x0162a410],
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
            return;
        }
        assert.equal(this.bytes[0], 0xde);
        this.port = this.bytes[2] * 2 + (this.bytes[3] >> 7);
        this.addr = (this.bytes[3] & 3) * 1024 + this.bytes[4] * 4;
        if (this.bytes[1] === 3) {
            assert.equal(this.bytes.length, 9);
            this.regs.put(this.port, this.addr, Buffer.from(this.bytes.slice(5)).readUInt32BE());
            this.writes++;
        } else {
            assert.equal(this.bytes[1], 4);
            assert.equal(this.bytes.length, 5);
        }
    }
}

function run(flash, eeprom, extraLowPolls, failure = null) {
    const hz = 3333333;
    const cpu = new CPU(new Uint16Array(flash.buffer), 0xff00);
    cpu.data.set(flash, 0x8000); // tinyAVR 1-series memory-mapped flash window
    const bus = new SwitchBus(loadSwitch(eeprom), extraLowPolls, failure);
    let armed = false, linked = false, lastFeed = 0, firstFeed, maxGap = 0;
    const checkpoints = [];
    cpu.readHooks[0x428] = () => 32; // PB5 high, upstream reset deasserted
    cpu.readHooks[0x408] = () => bus.input();
    for (const [address, low] of [[0x401, true], [0x402, false]]) {
        cpu.writeHooks[address] = (v) => { bus.drive(v, low); return true; };
    }
    cpu.writeHooks[0x100] = (v) => {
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
    for (let count = 0; !linked && !retried && count < 2_000_000; count++) {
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
    assert.equal(bus.reads, 20);
    assert.equal(bus.writes, 4);
    assert.deepEqual(checkpoints, Array.from({length: 25}, (_, i) => i));
    return {extraLowPolls, reads: bus.reads, writes: bus.writes, sclEdges: bus.clocks, feeds: checkpoints.length,
        configureMs: (1000 * (cpu.cycles - firstFeed) / hz).toFixed(3),
        maxWatchdogGapMs: (1000 * Math.max(maxGap, cpu.cycles - lastFeed) / hz).toFixed(3), linked};
}

const [hex, eeprom] = process.argv.slice(2);
const flash = loadFlash(hex);
for (const stretch of [0, 8]) console.log(JSON.stringify(run(flash, eeprom, stretch)));
for (const failure of ["address NACK", "stuck SCL"]) console.log(JSON.stringify(run(flash, eeprom, 0, failure)));
