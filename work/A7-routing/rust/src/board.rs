//! ATtiny1616 MMIO addresses from iotn1616.h. The main loop owns all peripherals.
use core::ptr::{read_volatile, write_volatile};
use tomori_a7::logic::{configure, Bus, LedIo};

extern "C" {
    pub fn watchdog_start();
    pub fn feed_watchdog();
    fn delay_5us();
    pub fn delay_100us();
    pub fn delay_1ms();
    pub fn delay_4ms();
}

const PORTA: usize = 0x400;
const PORTB: usize = 0x420;
const PORTC: usize = 0x440;
const DIRSET: usize = 1;
const DIRCLR: usize = 2;
const OUT: usize = 4;
const OUTSET: usize = 5;
const OUTCLR: usize = 6;
const INPUT: usize = 8;
const SDA: u8 = 1 << 1;
const SCL: u8 = 1 << 2;
const LINK: u8 = 1 << 3;
const LED: u8 = 1 << 4;
const POWER_GOOD: u8 = 1;
const ATTENTION: u8 = 1 << 2;
const FAULT: u8 = 1 << 3;
const ADC: usize = 0x600;

fn read_reg(address: usize) -> u8 {
    unsafe { read_volatile(address as *const u8) }
}
fn write_reg(address: usize, bits: u8) {
    unsafe { write_volatile(address as *mut u8, bits) }
}
fn set_output(port: usize, bits: u8, high: bool) {
    write_reg(port + if high { OUTSET } else { OUTCLR }, bits);
}
// All open-drain pins have their output latch cleared before use.
fn pull_low(port: usize, bits: u8, low: bool) {
    write_reg(port + if low { DIRSET } else { DIRCLR }, bits);
}

pub struct Board;

// A single switch transaction has bounded SCL waits. Feed only after its final
// STOP has completed, so a stalled GPIO or unfinished transaction cannot feed.
struct ConfigurationBus<'a>(&'a mut Board);

impl Bus for ConfigurationBus<'_> {
    fn read(&mut self, port: u8, addr: u16) -> Option<u32> {
        let value = self.0.read(port, addr)?;
        unsafe { feed_watchdog() };
        Some(value)
    }

    fn write(&mut self, port: u8, addr: u16, value: u32) -> bool {
        let complete = self.0.write(port, addr, value);
        if complete {
            unsafe { feed_watchdog() };
        }
        complete
    }
}

impl Board {
    pub fn configure_switch(&mut self) -> bool {
        configure(&mut ConfigurationBus(self))
    }

    pub fn init() -> Self {
        write_reg(PORTA + OUTCLR, SDA | SCL);
        write_reg(PORTB + OUTCLR, LINK | LED | POWER_GOOD);
        write_reg(PORTB + DIRSET, LINK | LED | POWER_GOOD);
        write_reg(PORTC + OUTCLR, ATTENTION | FAULT);
        unsafe { watchdog_start() };
        // Disable digital input buffers on the two analog channels.
        write_reg(PORTA + 0x14, 4);
        write_reg(PORTA + 0x15, 4);
        write_reg(0xa0, 0x20); // Internal 2.5 V reference
        write_reg(0xa1, read_reg(0xa1) | 2);
        unsafe { delay_1ms() };
        write_reg(ADC + 2, 3); // internal reference, CLK_PER / 16
        write_reg(ADC + 5, 16);
        write_reg(ADC, 1);
        Self
    }
    pub fn link(&self, open: bool) {
        set_output(PORTB, LINK, open);
    }
    pub fn led(&self, on: bool) {
        set_output(PORTB, LED, on);
    }
    pub fn good(&self, good: bool) {
        set_output(PORTB, POWER_GOOD, good);
    }
    pub fn fault(&self, active: bool) {
        pull_low(PORTC, FAULT, active);
    }
    pub fn attention(&self, active: bool) {
        pull_low(PORTC, ATTENTION, active);
    }
    pub fn host_ready(&self) -> bool {
        read_reg(PORTB + INPUT) & (1 << 5) != 0
    }
    pub fn button(&self) -> bool {
        read_reg(PORTA + INPUT) & (1 << 6) == 0
    }
    pub fn monitors(&self) -> u8 {
        read_reg(PORTC + INPUT) & 3
    }

    fn clock_high(&self) -> Option<()> {
        pull_low(PORTA, SCL, false);
        for _ in 0..200u8 {
            let high = read_reg(PORTA + INPUT) & SCL != 0;
            unsafe { delay_5us() };
            if high {
                return Some(());
            }
        }
        None
    }
    fn start(&self) -> Option<()> {
        pull_low(PORTA, SDA, false);
        self.clock_high()?;
        if read_reg(PORTA + INPUT) & SDA == 0 {
            return None;
        }
        pull_low(PORTA, SDA, true);
        unsafe { delay_5us() };
        pull_low(PORTA, SCL, true);
        Some(())
    }
    fn stop(&self) -> Option<()> {
        pull_low(PORTA, SDA, true);
        unsafe { delay_5us() };
        let clock = self.clock_high();
        pull_low(PORTA, SDA, false);
        unsafe { delay_5us() };
        clock?;
        (read_reg(PORTA + INPUT) & SDA != 0).then_some(())
    }
    fn bit(&self, high: bool) -> Option<bool> {
        pull_low(PORTA, SDA, !high);
        unsafe { delay_5us() };
        self.clock_high()?;
        let sample = read_reg(PORTA + INPUT) & SDA != 0;
        pull_low(PORTA, SCL, true);
        Some(sample)
    }
    fn put(&self, data: u8) -> Option<()> {
        for i in (0..8).rev() {
            self.bit(data & (1 << i) != 0)?;
        }
        (!self.bit(true)?).then_some(())
    }
    fn get(&self, final_byte: bool) -> Option<u8> {
        let mut value = 0;
        for _ in 0..8 {
            value = (value << 1) | self.bit(true)? as u8;
        }
        self.bit(final_byte)?;
        Some(value)
    }
    fn header(&self, command: u8, port: u8, addr: u16) -> Option<()> {
        self.start()?;
        for byte in [
            0xde,
            command,
            port >> 1,
            ((port & 1) << 7) | 0x3c | (addr >> 10) as u8,
            (addr >> 2) as u8,
        ] {
            self.put(byte)?;
        }
        Some(())
    }
}
impl Bus for Board {
    fn read(&mut self, port: u8, addr: u16) -> Option<u32> {
        let header = self.header(4, port, addr);
        self.stop()?;
        header?;
        let data = (|| {
            self.start()?;
            self.put(0xdf)?;
            Some(u32::from_be_bytes([
                self.get(false)?,
                self.get(false)?,
                self.get(false)?,
                self.get(true)?,
            ]))
        })();
        self.stop()?;
        data
    }
    fn write(&mut self, port: u8, addr: u16, value: u32) -> bool {
        let data = self.header(3, port, addr).and_then(|_| {
            for byte in value.to_be_bytes() {
                self.put(byte)?;
            }
            Some(())
        });
        self.stop().is_some() && data.is_some()
    }
}
impl LedIo for Board {
    fn adc(&mut self, channel: u8) -> u16 {
        write_reg(ADC + 6, channel);
        write_reg(ADC + 8, 1);
        while read_reg(ADC + 0x0b) & 1 == 0 {}
        write_reg(ADC + 0x0b, 1);
        // Reading the low byte latches the high byte on this AVR.
        u16::from_le_bytes([read_reg(ADC + 0x10), read_reg(ADC + 0x11)])
    }
    fn led_on(&self) -> bool {
        read_reg(PORTB + OUT) & LED != 0
    }
    fn guards_low_and_host_ready(&self) -> bool {
        self.host_ready() && self.monitors() == 0
    }
}
