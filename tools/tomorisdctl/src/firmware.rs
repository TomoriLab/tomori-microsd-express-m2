use sha2::{Digest, Sha256};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::time::{Duration, Instant};

pub(crate) const APP_SIZE: usize = 0x2200;
const SIZE: usize = 0x4000;
const MANIFEST: usize = 0x100;
const PAYLOAD: usize = 0x200;
pub(crate) const CONTROL: u64 = 0x308;
pub(crate) const ADDRESS_DATA: u64 = 0x30c;
const MAGIC: &[u8; 8] = b"TOMORI7U";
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

pub(crate) struct Package {
    pub(crate) bytes: Vec<u8>,
}
impl Package {
    fn parse(bytes: Vec<u8>) -> Result<Self, String> {
        if bytes.len() != 64 + APP_SIZE {
            return Err("invalid .t7u length".into());
        }
        let word = |i| u32::from_le_bytes(bytes[i..i + 4].try_into().unwrap());
        if &bytes[..8] != MAGIC
            || bytes[8..12] != [1, 0, 9, 7]
            || word(12) == 0
            || word(16) != APP_SIZE as u32
            || word(20) != 0x1e00
            || bytes[24..32] != [0; 8]
            || bytes[32..64] == [0; 32]
            || bytes[32..64] == [255; 32]
        {
            return Err("invalid A7 R9 package header or missing authentication tag".into());
        }
        Ok(Self { bytes })
    }
    pub(crate) fn load(path: &str) -> Result<Self, String> {
        Self::parse(fs::read(path).map_err(|e| format!("{path}: {e}"))?)
    }
    pub(crate) fn release(&self) -> u32 {
        u32::from_le_bytes(self.bytes[12..16].try_into().unwrap())
    }
    pub(crate) fn payload(&self) -> &[u8] {
        &self.bytes[64..]
    }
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

// The file simulation presents the same word-indexed SPI registers as the qualified bridge.
struct Image {
    bytes: Vec<u8>,
    address: u32,
    control: u32,
    enabled: bool,
}
impl Registers for Image {
    fn read(&mut self, reg: u64) -> Result<u32, String> {
        match reg {
            CONTROL => Ok(self.control),
            ADDRESS_DATA => Ok(self.address),
            _ => Err("unknown register".into()),
        }
    }
    fn write(&mut self, reg: u64, val: u32) -> Result<(), String> {
        if reg == ADDRESS_DATA {
            self.address = val;
            return Ok(());
        }
        if reg != CONTROL || val & 1 == 0 {
            return Err("unknown register write".into());
        }
        let offset = 2 * (self.address as u16 as usize);
        self.control = 0x30;
        match (val >> 16) & 255 {
            3 if offset < SIZE => {
                self.address = (u32::from(u16::from_le_bytes([
                    self.bytes[offset],
                    self.bytes[offset + 1],
                ])) << 16)
                    | (offset / 2) as u32
            }
            6 => self.enabled = true,
            4 => self.enabled = false,
            5 => self.control |= u32::from(self.enabled) << 9,
            2 if self.enabled && offset < SIZE => {
                self.bytes[offset..offset + 2]
                    .copy_from_slice(&((self.address >> 16) as u16).to_le_bytes());
                self.enabled = false;
            }
            _ => return Err("invalid SPI command".into()),
        };
        Ok(())
    }
    fn barrier(&mut self) -> Result<(), String> {
        Ok(())
    }
}
pub(crate) fn simulate(pkg: &Package, input: &str, output: &str) -> Result<(), String> {
    let bytes = fs::read(input).map_err(|e| format!("{input}: {e}"))?;
    if bytes.len() != SIZE {
        return Err("expected 16 KiB EEPROM fixture".into());
    }
    let hash = digest(&bytes[..MANIFEST]);
    let mut image = Image {
        bytes,
        address: 0,
        control: 0x30,
        enabled: false,
    };
    stage(&mut image, pkg, &hash)?;
    let mut file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(output)
        .map_err(|e| format!("{output}: {e}"))?;
    file.write_all(&image.bytes)
        .and_then(|()| file.sync_all())
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn package() -> Package {
        let mut bytes = vec![0; 64 + APP_SIZE];
        bytes[..8].copy_from_slice(MAGIC);
        bytes[8..12].copy_from_slice(&[1, 0, 9, 7]);
        bytes[12] = 2;
        bytes[16..20].copy_from_slice(&(APP_SIZE as u32).to_le_bytes());
        bytes[20..24].copy_from_slice(&0x1e00u32.to_le_bytes());
        bytes[32..64].fill(17);
        Package::parse(bytes).unwrap()
    }

    fn fixture() -> Image {
        let mut bytes = vec![255; SIZE];
        bytes[..4].copy_from_slice(&[0x16, 0x15, 4, 0]);
        bytes[0x3000..0x3010].copy_from_slice(&WITNESS);
        bytes[0x3080..0x3090].copy_from_slice(&WITNESS.map(|b| !b));
        Image {
            bytes,
            address: 0,
            control: 0x30,
            enabled: false,
        }
    }

    #[test]
    fn ambiguous_addresses_and_wrong_autoload_digest_withhold_writes() {
        let pkg = package();
        let mut image = fixture();
        let before = image.bytes.clone();
        assert!(stage(&mut image, &pkg, "unqualified")
            .unwrap_err()
            .contains("autoload"));
        assert_eq!(image.bytes, before);
        image.bytes[0x2000..0x2010].copy_from_slice(&WITNESS);
        let hash = digest(&image.bytes[..MANIFEST]);
        let before = image.bytes.clone();
        assert!(stage(&mut image, &pkg, &hash)
            .unwrap_err()
            .contains("aliased"));
        assert_eq!(image.bytes, before);
    }

    struct CutBeforeCommit(Image);
    impl Registers for CutBeforeCommit {
        fn read(&mut self, reg: u64) -> Result<u32, String> {
            self.0.read(reg)
        }
        fn write(&mut self, reg: u64, val: u32) -> Result<(), String> {
            if reg == CONTROL && (val >> 16) & 255 == 2 && self.0.address == 0x4f54_0080 {
                return Err("injected interruption before manifest commit".into());
            }
            self.0.write(reg, val)
        }
        fn barrier(&mut self) -> Result<(), String> {
            self.0.barrier()
        }
    }
    #[test]
    fn interrupted_stage_invalidates_old_magic_and_retries() {
        let mut device = CutBeforeCommit(fixture());
        device.0.bytes[MANIFEST..MANIFEST + 8].copy_from_slice(MAGIC);
        let hash = digest(&device.0.bytes[..MANIFEST]);
        let pkg = package();
        assert!(stage(&mut device, &pkg, &hash)
            .unwrap_err()
            .contains("interruption"));
        assert_eq!(&device.0.bytes[MANIFEST..MANIFEST + 2], &[0, 0]);
        assert!(!device.0.enabled);
        stage(&mut device.0, &pkg, &hash).unwrap();
        assert_eq!(&device.0.bytes[MANIFEST..MANIFEST + 64], &pkg.bytes[..64]);
    }
}
