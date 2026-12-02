//! Replay a staged update against real factory image files using memory-backed I/O.
#[path = "../../work/A7-routing/rust/field-boot/src/auth.rs"]
mod auth;
#[path = "../../work/A7-routing/rust/field-boot/src/engine.rs"]
mod engine;
use engine::{Outcome, Platform, APP_MAX, APP_START, PAGE, STAGE_DATA, STAGE_MANIFEST};
use std::{env, fs};

struct Board {
    flash: Vec<u8>,
    ee: Vec<u8>,
    spi: Vec<u8>,
    alive: bool,
    online: bool,
    cut: Option<usize>,
    pages_written: usize,
    bytes_written: usize,
}
impl Platform for Board {
    fn app_read(&mut self, off: u16, data: &mut [u8]) -> bool {
        if !self.alive {
            return false;
        }
        let start = usize::from(APP_START) + usize::from(off);
        data.copy_from_slice(&self.flash[start..start + data.len()]);
        true
    }
    fn app_page(&mut self, off: u16, src: &[u8; PAGE]) -> bool {
        assert!(self.alive && usize::from(off) % PAGE == 0 && off < APP_MAX);
        let start = usize::from(APP_START) + usize::from(off);
        self.pages_written += 1;
        if self.cut == Some(self.pages_written) {
            self.flash[start..start + PAGE].fill(0xff);
            self.flash[start..start + PAGE / 2].copy_from_slice(&src[..PAGE / 2]);
            self.alive = false;
            return false;
        }
        self.flash[start..start + PAGE].copy_from_slice(src);
        true
    }
    fn stage_read(&mut self, address: u16, out: &mut [u8]) -> bool {
        if !self.alive || !self.online {
            return false;
        }
        let n = usize::from(address);
        out.copy_from_slice(&self.spi[n..n + out.len()]);
        true
    }
    fn journal_read(&mut self, address: u8, out: &mut [u8]) -> bool {
        if !self.alive {
            return false;
        }
        let n = usize::from(address);
        out.copy_from_slice(&self.ee[n..n + out.len()]);
        true
    }
    fn journal_write(&mut self, address: u8, byte: u8) -> bool {
        assert!(self.alive && (96..=164).contains(&address));
        self.ee[usize::from(address)] = byte;
        self.bytes_written += 1;
        true
    }
}
fn crc32(data: &[u8]) -> u32 {
    let mut sum = !0u32;
    for b in data {
        sum ^= u32::from(*b);
        for _ in 0..8 {
            sum = if sum & 1 == 0 {
                sum >> 1
            } else {
                (sum >> 1) ^ 0xedb88320
            };
        }
    }
    !sum
}
fn main() {
    let argv: Vec<_> = env::args_os().collect();
    assert!(argv.len()==6 || (argv.len()==7 && argv[6]=="--cut"),
        "usage: engine_replay <key.bin> <factory-flash.bin> <factory-ee.bin> <staged-spi.bin> <update.bin> [--cut]");
    let key: [u8; 32] = fs::read(&argv[1])
        .expect("key file")
        .try_into()
        .ok()
        .expect("32-byte key");
    let flash = fs::read(&argv[2]).expect("factory flash");
    let ee = fs::read(&argv[3]).expect("factory internal EEPROM");
    let spi = fs::read(&argv[4]).expect("staged SPI image");
    let target = fs::read(&argv[5]).expect("target package");
    let app = usize::from(APP_START);
    assert_eq!(
        (flash.len(), ee.len(), spi.len(), target.len()),
        (16384, 256, 16384, 64 + usize::from(APP_MAX))
    );
    assert_eq!(
        &spi[usize::from(STAGE_MANIFEST)..usize::from(STAGE_MANIFEST) + 64],
        &target[..64]
    );
    assert_eq!(
        &spi[usize::from(STAGE_DATA)..usize::from(STAGE_DATA) + usize::from(APP_MAX)],
        &target[64..]
    );
    assert_eq!(ee[68], 0xa5);
    assert_ne!(ee[164], 0xa5);
    let differences = target[64..]
        .chunks_exact(PAGE)
        .zip(flash[app..].chunks_exact(PAGE))
        .filter(|(a, b)| a != b)
        .count();
    let cut = if argv.len() == 7 {
        assert!(differences > 0, "power cut requires differing flash pages");
        Some((differences + 1) / 2)
    } else {
        None
    };
    let mut b = Board {
        flash: flash.clone(),
        ee: ee.clone(),
        spi,
        alive: true,
        online: false,
        cut,
        pages_written: 0,
        bytes_written: 0,
    };
    assert_eq!(
        engine::run(&mut b, &key),
        Outcome::Boot,
        "factory installation authenticates with no stage"
    );
    assert_eq!((b.pages_written, b.bytes_written), (0, 0));
    b.online = true;
    if cut.is_some() {
        assert_eq!(engine::run(&mut b, &key), Outcome::Recovery);
        assert!(!b.alive, "selected write cut must occur");
        assert_eq!(&b.flash[..app], &flash[..app]);
        assert_eq!(b.ee, ee);
        b.alive = true;
        b.cut = None;
        b.online = false;
        let fallback = engine::run(&mut b, &key);
        if b.flash[app..] != flash[app..] {
            assert_eq!(fallback, Outcome::Recovery);
        }
        b.online = true;
    }
    assert_eq!(
        engine::run(&mut b, &key),
        Outcome::Boot,
        "stage is installed and final flash authenticates"
    );
    assert_eq!(&b.flash[app..], &target[64..]);
    assert_eq!(&b.flash[..app], &flash[..app]);
    let mut expected = ee.clone();
    expected[96..160].copy_from_slice(&target[..64]);
    expected[160..164].copy_from_slice(&crc32(&target[..64]).to_le_bytes());
    expected[164] = 0xa5;
    assert_eq!(
        b.ee, expected,
        "only the expected inactive journal range may change"
    );
    assert_eq!(
        &b.ee[0xe0..],
        &ee[0xe0..],
        "factory marker and provisioning tail"
    );
    let counts = (b.pages_written, b.bytes_written);
    for online in [true, false] {
        b.online = online;
        assert_eq!(engine::run(&mut b, &key), Outcome::Boot);
        assert_eq!(
            (b.pages_written, b.bytes_written),
            counts,
            "stable boots must not write NVM"
        );
    }
    println!("{{\"application_verified\":true,\"boot_preserved\":true,\"factory_marker_preserved\":true,\"journal_verified\":true,\"power_cut\":{},\"differing_pages\":{},\"page_writes\":{},\"journal_byte_writes\":{}}}",cut.is_some(),differences,counts.0,counts.1);
}
