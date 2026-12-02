use super::*;
use crate::firmware::{APP_SIZE, WITNESS};

fn package() -> Package {
    let mut bytes = vec![0; 64 + APP_SIZE];
    bytes[..8].copy_from_slice(b"TOMORI7U");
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
    device.0.bytes[MANIFEST..MANIFEST + 8].copy_from_slice(b"TOMORI7U");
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
