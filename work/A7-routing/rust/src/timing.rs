//! ATtiny1616 at 20 MHz / 6. Delays use the AVRxt instruction timing of the
//! pinned toolchain. Counts exclude call/return, as in the original firmware.
use core::ptr::{read_volatile, write_volatile};

const CPU_CCP: *mut u8 = 0x34 as *mut u8;
const CPU_SREG: *const u8 = 0x3f as *const u8;
const WDT_CTRLA: *mut u8 = 0x0100 as *mut u8;
const WDT_STATUS: *const u8 = 0x0101 as *const u8;

#[inline(never)]
pub fn watchdog_start() {
    // The target build must place the protected write within four instructions
    // of writing the I/O-register unlock key. Global interrupts are disabled.
    unsafe {
        while read_volatile(WDT_STATUS) & 1 != 0 {}
        write_volatile(CPU_CCP, 0xd8);
        write_volatile(WDT_CTRLA, 0x06); // 256 watchdog ticks, normal mode
    }
}

#[inline(never)]
pub fn feed_watchdog() {
    // WDR has no memory-mapped equivalent and no intrinsic on LLVM 22 AVR.
    unsafe { core::arch::asm!("wdr", options(nostack, preserves_flags)) };
}

#[inline(always)]
fn one_cycle() {
    // SREG is always readable; reading it leaves every status bit untouched.
    unsafe { read_volatile(CPU_SREG) };
}

#[inline(always)]
fn two_cycles() {
    one_cycle();
    one_cycle();
}

#[inline(always)]
fn wait8(count: u8) {
    // LDI followed by IN/DEC/CPI/BRNE. The final branch takes one cycle.
    for _ in 0..count {
        one_cycle();
    }
}

#[inline(always)]
fn wait16(count: u16) {
    // Two LDIs followed by IN/SBIW/CP/CPC/BRNE: 7 * count + 1 cycles.
    for _ in 0..count {
        one_cycle();
    }
}

#[inline(never)]
pub fn delay_5us() {
    wait8(3);
    two_cycles();
}

#[inline(never)]
pub fn delay_100us() {
    wait8(66);
    two_cycles();
    two_cycles();
}

#[inline(never)]
pub fn delay_1ms() {
    wait16(476);
    one_cycle();
}

#[inline(never)]
pub fn delay_4ms() {
    wait16(1904);
    two_cycles();
    two_cycles();
    one_cycle();
}
