use super::{digest, stage, Package, Registers, ADDRESS_DATA, CONTROL, MANIFEST, SIZE};
use std::fs::{self, OpenOptions};
use std::io::Write;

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
mod tests;
