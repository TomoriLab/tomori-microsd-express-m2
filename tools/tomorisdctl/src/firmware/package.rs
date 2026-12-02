use super::APP_SIZE;
use std::fs;

const MAGIC: &[u8; 8] = b"TOMORI7U";

pub(crate) struct Package {
    pub(crate) bytes: Vec<u8>,
}
impl Package {
    pub(super) fn parse(bytes: Vec<u8>) -> Result<Self, String> {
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
