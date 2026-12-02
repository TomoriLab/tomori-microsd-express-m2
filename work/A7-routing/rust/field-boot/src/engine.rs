//! A7's ATtiny1616 boot decision. Board I/O stays exclusive while this runs.
use super::auth::{equal, Mac};

pub const APP_START: u16 = 0x1e00;
pub const APP_MAX: u16 = 0x2200;
pub const STAGE_MANIFEST: u16 = 0x0100;
pub const STAGE_DATA: u16 = 0x0200;
pub const PAGE: usize = 64;
const JOURNAL_STRIDE: u8 = 96;
const MARK: u8 = 0xa5;
type Manifest = [u8; 64];

pub trait Platform {
    /// Absolute byte address in the external SPI EEPROM.
    fn stage_read(&mut self, address: u16, out: &mut [u8]) -> bool;
    /// Relative to APP_START, including the application vectors.
    fn app_read(&mut self, offset: u16, out: &mut [u8]) -> bool;
    /// Erase/program exactly one aligned application page and await NVM completion.
    fn app_page(&mut self, offset: u16, page: &[u8; PAGE]) -> bool;
    /// Absolute addresses in the internal 256-byte EEPROM.
    fn journal_read(&mut self, address: u8, out: &mut [u8]) -> bool;
    /// Change only this byte; wait for NVM completion before returning.
    fn journal_write(&mut self, address: u8, byte: u8) -> bool;
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    Boot,
    Recovery,
}

fn release(m: &Manifest) -> u32 {
    u32::from_le_bytes([m[12], m[13], m[14], m[15]])
}

fn header_ok(m: &Manifest) -> bool {
    m[..12] == *b"TOMORI7U\x01\x00\x09\x07"
        && release(m) != 0
        && m[16..20] == u32::from(APP_MAX).to_le_bytes()
        && m[20..24] == u32::from(APP_START).to_le_bytes()
        && m[24..32] == [0; 8]
}

fn crc32(bytes: &[u8]) -> u32 {
    let mut sum = !0u32;
    for b in bytes {
        sum ^= u32::from(*b);
        for _ in 0..8 {
            sum = if sum & 1 == 0 {
                sum >> 1
            } else {
                (sum >> 1) ^ 0xedb8_8320
            };
        }
    }
    !sum
}

fn read_record(p: &mut impl Platform, base: u8, m: &mut Manifest) -> Result<bool, ()> {
    let mut info = [0; 5];
    if !p.journal_read(base + 64, &mut info) {
        return Err(());
    }
    if info[4] != MARK {
        return Ok(false);
    }
    if !p.journal_read(base, m) {
        return Err(());
    }
    // A marker was committed only after complete verified body writes. A bad
    // CRC with a valid marker is corruption of a trusted slot. Do not silently
    // roll back its anti-downgrade floor. Only an uncommitted slot is ignored.
    if !header_ok(m) || info[..4] != crc32(m).to_le_bytes() {
        return Err(());
    }
    Ok(true)
}

fn current(p: &mut impl Platform, a: &mut Manifest, b: &mut Manifest) -> Option<u8> {
    let left = read_record(p, 0, a).ok()?;
    let right = read_record(p, JOURNAL_STRIDE, b).ok()?;
    match (left, right) {
        (true, true) if release(a) == release(b) && a != b => None,
        (true, true) if release(b) > release(a) => {
            *a = *b;
            Some(JOURNAL_STRIDE)
        }
        (true, _) => Some(0),
        (_, true) => {
            *a = *b;
            Some(JOURNAL_STRIDE)
        }
        _ => None,
    }
}

fn commit(p: &mut impl Platform, base: u8, m: &Manifest) -> bool {
    let mut marker = [0];
    if !p.journal_write(base + 68, 0) || !p.journal_read(base + 68, &mut marker) || marker[0] != 0 {
        return false;
    }
    let crc = crc32(m).to_le_bytes();
    for (i, &b) in m.iter().chain(&crc).enumerate() {
        if !p.journal_write(base + i as u8, b) {
            return false;
        }
    }
    let mut check = [0; 64];
    let mut checksum = [0; 4];
    if !p.journal_read(base, &mut check)
        || check != *m
        || !p.journal_read(base + 64, &mut checksum)
        || checksum != crc
    {
        return false;
    }
    p.journal_write(base + 68, MARK) && read_record(p, base, &mut check) == Ok(true) && check == *m
}

fn vectors_ok(page: &[u8; PAGE], offset: u16) -> bool {
    // 31 four-byte absolute JMP vectors as emitted by the application. Check
    // range in AVR WORD addresses before any conversion could wrap on AVR.
    for (i, v) in page.chunks_exact(4).enumerate() {
        if offset + (4 * i) as u16 >= 31 * 4 {
            break;
        }
        let dest = u16::from_le_bytes([v[2], v[3]]);
        if v[..2] != [0x0c, 0x94]
            || dest < (APP_START + 31 * 4) / 2
            || dest >= (APP_START + APP_MAX) / 2
        {
            return false;
        }
    }
    true
}

fn matches(p: &mut impl Platform, key: &[u8; 32], m: &Manifest, stage: bool) -> bool {
    let mut mac = Mac::new(key);
    mac.update(&m[..32]);
    let mut data = [0; PAGE];
    let mut offset = 0;
    while offset < APP_MAX {
        let ok = if stage {
            p.stage_read(STAGE_DATA + offset, &mut data)
        } else {
            p.app_read(offset, &mut data)
        };
        if !ok || (offset < 31 * 4 && !vectors_ok(&data, offset)) {
            return false;
        }
        mac.update(&data);
        offset += PAGE as u16;
    }
    equal(&mac.finish(), &m[32..])
}

fn copy_pages(p: &mut impl Platform) -> bool {
    let mut src = [0; PAGE];
    let mut dst = [0; PAGE];
    let mut offset = 0;
    while offset < APP_MAX {
        if !p.stage_read(STAGE_DATA + offset, &mut src) || !p.app_read(offset, &mut dst) {
            return false;
        }
        if src != dst && (!p.app_page(offset, &src) || !p.app_read(offset, &mut dst) || dst != src)
        {
            return false;
        }
        offset += PAGE as u16;
    }
    true
}

pub fn run(p: &mut impl Platform, key: &[u8; 32]) -> Outcome {
    if key.iter().all(|&b| b == 0) || key.iter().all(|&b| b == 0xff) {
        return Outcome::Recovery;
    }
    let mut accepted = [0; 64];
    let mut stage = [0; 64];
    let Some(base) = current(p, &mut accepted, &mut stage) else {
        return Outcome::Recovery;
    };
    if p.stage_read(STAGE_MANIFEST, &mut stage) && header_ok(&stage) {
        let same = stage == accepted;
        if same && matches(p, key, &accepted, false) {
            return Outcome::Boot;
        }
        if (same || release(&stage) > release(&accepted))
            && matches(p, key, &stage, true)
            && copy_pages(p)
            && matches(p, key, &stage, false)
            && (same || commit(p, JOURNAL_STRIDE - base, &stage))
        {
            return Outcome::Boot;
        }
        if same {
            return Outcome::Recovery;
        }
    }
    // After a failed update, the old trusted descriptor is the only fallback.
    // This preserves a still-intact app and rejects a partially reprogrammed one.
    if matches(p, key, &accepted, false) {
        Outcome::Boot
    } else {
        Outcome::Recovery
    }
}
