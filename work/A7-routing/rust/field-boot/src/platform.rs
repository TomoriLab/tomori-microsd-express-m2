use crate::board::{delay_1ms, feed_watchdog, Board};
use crate::engine::{Platform, APP_MAX, APP_START, PAGE};
use core::ptr::{read_volatile, write_volatile};
use tomori_a7::logic::Bus;

const JOURNAL: usize = 0x1400;
const FLASH: usize = 0x8000 + APP_START as usize;
const PROFILE: &[u8; 16] = b"TMR7-308-P0-LE1!";
const WITNESS: [u8; 16] = *b"TOMORI7U\x51\xa6\x13\x78\xc2\x4d\x90\xef";

fn read(address: usize) -> u8 { unsafe { read_volatile(address as *const u8) } }
fn write(address: usize, value: u8) { unsafe { write_volatile(address as *mut u8, value) } }

fn read_region(base: usize, length: usize, offset: usize, out: &mut [u8]) -> bool {
    if offset > length || out.len() > length - offset { return false; }
    for (index, byte) in out.iter_mut().enumerate() { *byte = read(base + offset + index); }
    feed_watchdog();
    true
}

fn nvm_ready() -> bool {
    // A wedged NVM controller must expire the watchdog; no feed in this loop.
    while read(0x1002) & 3 != 0 {}
    read(0x1002) & 4 == 0
}

fn nvm_command(command: u8) -> bool {
    unsafe {
        core::arch::asm!("out 0x34, {key}", "sts 0x1000, {cmd}",
            key = in(reg) 0x9du8, cmd = in(reg) command, options(nostack, preserves_flags));
    }
    nvm_ready()
}

pub struct Hardware {
    board: Board,
    stage: bool,
}

impl Hardware {
    pub fn new(board: Board) -> Self {
        // All target interrupts remain globally masked, including the VLM interrupt.
        write(0x88, 1); // Nominal +15% above continuous 2.6V BOD
        write(0x89, 1); // Enable voltage-level monitor
        delay_1ms();
        Self { board, stage: false }
    }

    pub fn key(&self) -> Option<[u8; 32]> {
        if u16::from(read(0x1288)) << 8 != APP_START || read(0x1287) != 0 || read(0x1281) != 0x44
            || read(0x1282) & 3 != 2 || read(0x1280) != 0 { return None; }
        let mut key = [0; 32];
        read_region(0x1300, 32, 0, &mut key);
        if key.iter().all(|&v| v == 0) || key.iter().all(|&v| v == 255) { None } else { Some(key) }
    }

    pub fn button_held(&self) -> bool {
        for _ in 0..15 {
            if !self.board.button() { return false; }
            delay_1ms();
        }
        true
    }

    pub fn start_application(&mut self) -> ! {
        write(0x89, 0); // Drop boot-only VLM interrupt enable
        write(0x8a, 1); // Clear pending VLM flag before the application owns the MCU.
        feed_watchdog();
        // With nonzero BOOTEND IVSEL=0 already selects application vectors.
        // CPU starts over at its relocated vector 0 with SP and ABI reset by startup.
        unsafe { core::arch::asm!("jmp {app}", app = const APP_START, options(noreturn)) }
    }

    fn controller_idle(&mut self) -> Option<u32> {
        for _ in 0..8 {
            let ctrl = self.board.read(0, 0x308)?;
            if ctrl & 0x8000_0030 != 0x30 { return None; }
            if ctrl & 1 == 0 { return Some(ctrl); }
        }
        None
    }

    // This exact address-unit and byte order is factory-enrolled per board.
    fn word(&mut self, byte_address: u16) -> Option<[u8; 2]> {
        let word = u32::from(byte_address >> 1);
        let ctrl = self.controller_idle()?;
        if !self.board.write(0, 0x30c, word)
            || !self.board.write(0, 0x308, (ctrl & !0x00ff_0001) | 0x0003_0001) { return None; }
        self.controller_idle()?;
        let result = self.board.read(0, 0x30c)?;
        if result as u16 != word as u16 { return None; }
        Some(((result >> 16) as u16).to_le_bytes())
    }

    fn read_stage(&mut self, mut address: u16, out: &mut [u8]) -> bool {
        if address & 1 != 0 || out.len() & 1 != 0 || address as usize > 16384
            || out.len() > 16384 - address as usize { return false; }
        for bytes in out.as_chunks_mut::<2>().0 {
            let Some(word) = self.word(address) else { return false };
            *bytes = word;
            address += 2;
        }
        true
    }

    fn witness(&mut self, mut address: u16, mask: u8) -> Option<bool> {
        for expected in WITNESS.as_chunks::<2>().0 {
            let pair = self.word(address)?;
            if (pair[0] ^ mask) != expected[0] || (pair[1] ^ mask) != expected[1] {
                return Some(false);
            }
            address += 2;
        }
        Some(true)
    }

    pub fn enable_stage(&mut self) {
        self.stage = false;
        let mut profile = [0; 16];
        read_region(JOURNAL, 256, 0xe0, &mut profile);
        if &profile != PROFILE || !self.board.host_ready()
            || self.board.read(0, 0) != Some(0xc008_12d8)
            || !matches!(self.board.read(0, 8), Some(v) if v >> 16 == 0x0604)
            || !self.slot_empty() { return; }
        if self.witness(0x3000, 0) != Some(true) || self.witness(0x3080, 255) != Some(true)
            || self.witness(0, 0) != Some(false) || self.witness(0x80, 255) != Some(false) { return; }
        for bit in 1..=13 {
            if self.witness(0x3000 ^ (1u16 << bit), 0) != Some(false) { return; }
        }
        self.stage = true;
    }

    fn slot_empty(&mut self) -> bool {
        matches!(self.board.read(1, 0x80), Some(v) if v != u32::MAX && v & (1 << 22) == 0)
    }

    fn can_program(&mut self) -> bool {
        // A collapse during the NVM operation is recovered by boot authentication.
        self.stage && self.board.host_ready() && self.slot_empty()
            && read(0x8b) & 1 == 0 && nvm_ready()
    }
}

impl Platform for Hardware {
    fn stage_read(&mut self, address: u16, out: &mut [u8]) -> bool {
        self.stage && self.read_stage(address, out)
    }
    fn app_read(&mut self, offset: u16, out: &mut [u8]) -> bool {
        read_region(FLASH, APP_MAX as usize, offset as usize, out)
    }
    fn app_page(&mut self, offset: u16, data: &[u8; PAGE]) -> bool {
        if offset & 63 != 0 || offset > APP_MAX - PAGE as u16 || !self.can_program()
            || !nvm_command(4) { return false; }
        let base = FLASH + offset as usize;
        for (i, &byte) in data.iter().enumerate() { write(base + i, byte); }
        if read(0x8b) & 1 != 0 || !nvm_command(3) { return false; }
        data.iter().enumerate().all(|(i, &byte)| read(base+i) == byte)
    }
    fn journal_read(&mut self, address: u8, out: &mut [u8]) -> bool {
        read_region(JOURNAL, 165, address as usize, out)
    }
    fn journal_write(&mut self, address: u8, byte: u8) -> bool {
        // Record bytes plus CRC and commit marker. The provisioning tag is outside.
        if !(address <= 68 || (96..=164).contains(&address)) || !self.can_program() { return false; }
        let addr = JOURNAL + address as usize;
        if read(addr) == byte { return true; }
        if !nvm_command(4) { return false; }
        write(addr, byte); // EEPROM erases/writes only tagged bytes in this 32-byte page.
        read(0x8b) & 1 == 0 && nvm_command(3) && read(addr) == byte
    }
}
