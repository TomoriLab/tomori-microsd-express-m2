mod image;
mod package;

pub(crate) use image::simulate;
pub(crate) use package::Package;

use sha2::{Digest, Sha256};
use std::time::{Duration, Instant};

pub(crate) const APP_SIZE: usize = 0x2200;
const SIZE: usize = 0x4000;
const MANIFEST: usize = 0x100;
const PAYLOAD: usize = 0x200;
pub(crate) const CONTROL: u64 = 0x308;
pub(crate) const ADDRESS_DATA: u64 = 0x30c;
const WITNESS: [u8; 16] = [
    0x54, 0x4f, 0x4d, 0x4f, 0x52, 0x49, 0x37, 0x55, 0x51, 0xa6, 0x13, 0x78, 0xc2, 0x4d, 0x90, 0xef,
];

pub(crate) fn staging_range(start: usize, length: usize) -> bool {
    let Some(end) = start.checked_add(length) else {
        return false;
    };
    (start | length) & 1 == 0
        && ((start >= MANIFEST && end <= MANIFEST + 64)
            || (start >= PAYLOAD && end <= PAYLOAD + APP_SIZE))
}

pub(crate) fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

pub(crate) trait Registers {
    fn read(&mut self, reg: u64) -> Result<u32, String>;
    fn write(&mut self, reg: u64, val: u32) -> Result<(), String>;
    fn barrier(&mut self) -> Result<(), String>;
}

fn poll(mut read: impl FnMut() -> Result<u32, String>, mask: u32) -> Result<u32, String> {
    let start = Instant::now();
    loop {
        let value = read()?;
        if value & mask == 0 {
            return Ok(value);
        }
        if start.elapsed() >= Duration::from_millis(100) {
            return Err("EEPROM or bridge timed out".into());
        }
        std::thread::sleep(Duration::from_micros(500));
    }
}
struct Eeprom<'a, R>(&'a mut R);
impl<R: Registers> Eeprom<'_, R> {
    fn command(&mut self, opcode: u32) -> Result<u32, String> {
        let ctl = poll(|| self.0.read(CONTROL), 1)?;
        if ctl & 0x80000030 != 0x30 {
            return Err("EEPROM size, autoload or programming mode mismatch".into());
        }
        self.0.write(CONTROL, (ctl & 0xc0) | opcode << 16 | 1)?;
        poll(|| self.0.read(CONTROL), 1)
    }
    fn status(&mut self) -> Result<u32, String> {
        Ok((self.command(5)? >> 8) & 255)
    }
    fn ready(&mut self) -> Result<u32, String> {
        poll(|| self.status(), 1)
    }
    fn read(&mut self, at: usize, len: usize) -> Result<Vec<u8>, String> {
        if (at | len) & 1 != 0 || at.checked_add(len).is_none_or(|end| end > SIZE) {
            return Err("invalid EEPROM word read".into());
        }
        let mut out = Vec::with_capacity(len);
        for off in (at..at + len).step_by(2) {
            self.0.write(ADDRESS_DATA, (off / 2) as u32)?;
            self.command(3)?;
            out.extend_from_slice(&((self.0.read(ADDRESS_DATA)? >> 16) as u16).to_le_bytes());
        }
        Ok(out)
    }
    fn write(&mut self, at: usize, data: &[u8]) -> Result<(), String> {
        if !staging_range(at, data.len()) {
            return Err("protected EEPROM address".into());
        }
        if self.ready()? & 0x0c != 0 {
            return Err("EEPROM block protection enabled".into());
        }
        for (i, pair) in data.as_chunks::<2>().0.iter().enumerate() {
            let offset = at + 2 * i;
            if self.read(offset, 2)?.as_slice() == pair {
                continue;
            }
            let result = (|| {
                self.command(6)?;
                if self.status()? & 15 != 2 {
                    return Err("EEPROM write enable rejected".into());
                }
                let word = u32::from(u16::from_le_bytes([pair[0], pair[1]]));
                self.0
                    .write(ADDRESS_DATA, word << 16 | (offset / 2) as u32)?;
                self.command(2)?;
                self.ready()?;
                Ok(())
            })();
            let disabled = self.command(4);
            result.and(disabled)?;
            if self.read(offset, 2)?.as_slice() != pair {
                return Err(format!("EEPROM readback mismatch at {offset:#x}"));
            }
        }
        self.0.barrier()
    }
}
pub(crate) fn stage(
    regs: &mut impl Registers,
    pkg: &Package,
    expected_autoload_sha256: &str,
) -> Result<(), String> {
    let mut e = Eeprom(regs);
    e.ready()?;
    for (offset, pattern) in [(0x3000, WITNESS), (0x3080, WITNESS.map(|b| !b))] {
        if e.read(offset, 16)? != pattern {
            return Err("factory EEPROM witness mismatch".into());
        }
        for addr in std::iter::once(offset & 0x1ff).chain((0..13).map(|bit| offset ^ (2 << bit))) {
            if e.read(addr, 16)? == pattern {
                return Err("aliased EEPROM word address".into());
            }
        }
    }
    let prefix = e.read(0, MANIFEST)?;
    let used = u16::from_le_bytes([prefix[2], prefix[3]]) as usize;
    if digest(&prefix) != expected_autoload_sha256
        || prefix[..2] != [0x16, 0x15]
        || !(4..=MANIFEST).contains(&used)
        || !(used - 4).is_multiple_of(8)
    {
        return Err("switch autoload format or enrolled hash mismatch".into());
    }
    let header = &pkg.bytes[..64];
    e.write(MANIFEST, &[0; 2])?;
    if e.read(MANIFEST, 2)? != [0; 2] {
        return Err("previous manifest still valid".into());
    }
    e.write(PAYLOAD, pkg.payload())?;
    e.write(MANIFEST + 2, &header[2..])?;
    if e.read(PAYLOAD, APP_SIZE)? != pkg.payload()
        || e.read(MANIFEST + 2, 62)? != header[2..]
        || e.read(0, MANIFEST)? != prefix
    {
        return Err("data changed before manifest commit".into());
    }
    e.write(MANIFEST, &header[..2])?;
    if e.read(MANIFEST, 64)? != header {
        return Err("manifest commit readback mismatch".into());
    }
    Ok(())
}
