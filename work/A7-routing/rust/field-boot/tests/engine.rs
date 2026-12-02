//! rustc --edition=2021 -O --test tests/engine.rs -o <test-executable>
#[path = "../src/auth.rs"]
mod auth;
#[path = "../src/engine.rs"]
mod engine;
use engine::{run, Outcome, Platform, APP_MAX, APP_START, PAGE, STAGE_DATA, STAGE_MANIFEST};
const KEY: [u8; 32] = [0x71; 32];

#[test]
fn python_hashlib_vectors_and_stream_boundaries() {
    // Python hashlib.blake2s(bytes(i%251 for i in range(n)),key=bytes(range(32))).
    let key = core::array::from_fn(|i| i as u8);
    let cases = [
        (
            0,
            "48a8997da407876b3d79c0d92325ad3b89cbb754d86ab71aee047ad345fd2c49",
        ),
        (
            1,
            "40d15fee7c328830166ac3f918650f807e7e01e177258cdc0a39b11f598066f1",
        ),
        (
            63,
            "c65382513f07460da39833cb666c5ed82e61b9e998f4b0c4287cee56c3cc9bcd",
        ),
        (
            64,
            "8975b0577fd35566d750b362b0897a26c399136df07bababbde6203ff2954ed4",
        ),
        (
            65,
            "21fe0ceb0052be7fb0f004187cacd7de67fa6eb0938d927677f2398c132317a8",
        ),
        (
            127,
            "ddbfea75cc467882eb3483ce5e2e756a4f4701b76b445519e89f22d60fa86e06",
        ),
        (
            128,
            "0c311f38c35a4fb90d651c289d486856cd1413df9b0677f53ece2cd9e477c60a",
        ),
        (
            307,
            "bfc00551bd31412c34633b7e3f76bfbab54db4a2d394726fcbc3a63afc86f653",
        ),
    ];
    for (len, expected) in cases {
        let msg: Vec<_> = (0..len).map(|i| (i % 251) as u8).collect();
        for chunk in [1, 3, 32, 63, 64, 65, 128] {
            let mut m = auth::Mac::new(&key);
            for part in msg.chunks(chunk) {
                m.update(part);
            }
            let actual: String = m.finish().iter().map(|b| format!("{b:02x}")).collect();
            assert_eq!(actual, expected, "length {len}, chunk {chunk}");
        }
    }
}

fn data(seed: u8) -> Vec<u8> {
    let mut data: Vec<_> = (0..APP_MAX)
        .map(|n| (n as u8).wrapping_mul(19) ^ seed)
        .collect();
    for slot in data[..31 * 4].chunks_exact_mut(4) {
        slot[..2].copy_from_slice(&0x940cu16.to_le_bytes());
        slot[2..].copy_from_slice(&((APP_START + 128 + 2 * u16::from(seed)) / 2).to_le_bytes());
    }
    data
}
fn manifest(img: &[u8], version: u32, key: &[u8; 32]) -> [u8; 64] {
    let mut m = [0u8; 64];
    m[..12].copy_from_slice(b"TOMORI7U\x01\x00\x09\x07");
    m[12..16].copy_from_slice(&version.to_le_bytes());
    m[16..20].copy_from_slice(&u32::from(APP_MAX).to_le_bytes());
    m[20..24].copy_from_slice(&u32::from(APP_START).to_le_bytes());
    tag(&mut m, img, key);
    m
}
fn tag(m: &mut [u8; 64], img: &[u8], key: &[u8; 32]) {
    let mut mac = auth::Mac::new(key);
    mac.update(&m[..32]);
    mac.update(img);
    m[32..64].copy_from_slice(&mac.finish());
}
fn record(m: &[u8; 64]) -> [u8; 69] {
    let mut r = [0; 69];
    r[..64].copy_from_slice(m);
    let mut crc = 0xffff_ffffu32;
    for b in m {
        for bit in 0..8 {
            let p = (crc ^ u32::from(b >> bit)) & 1;
            crc >>= 1;
            if p != 0 {
                crc ^= 0xedb8_8320;
            }
        }
    }
    r[64..68].copy_from_slice(&(!crc).to_le_bytes());
    r[68] = 0xa5;
    r
}
#[derive(Clone)]
struct Memory {
    flash: Vec<u8>,
    stage: Vec<u8>,
    ee: [u8; 256],
    awake: bool,
    online: bool,
    written: usize,
    eewritten: usize,
    cut_page: Option<(usize, usize)>,
    cut_eebyte: Option<(usize, bool)>,
    corrupt_readback: bool,
    mutate_after_auth: bool,
}
impl Memory {
    fn factory() -> Self {
        let flash = data(1);
        let mut ee = [0xff; 256];
        ee[..69].copy_from_slice(&record(&manifest(&flash, 10, &KEY)));
        Self {
            flash,
            stage: vec![0xff; 16384],
            ee,
            awake: true,
            online: true,
            written: 0,
            eewritten: 0,
            cut_page: None,
            cut_eebyte: None,
            corrupt_readback: false,
            mutate_after_auth: false,
        }
    }
    fn staged(&mut self, img: &[u8], m: &[u8; 64]) {
        self.stage[usize::from(STAGE_MANIFEST)..usize::from(STAGE_MANIFEST) + 64]
            .copy_from_slice(m);
        self.stage[usize::from(STAGE_DATA)..usize::from(STAGE_DATA) + img.len()]
            .copy_from_slice(img);
    }
    fn next(&mut self, seed: u8, version: u32) {
        let image = data(seed);
        self.staged(&image, &manifest(&image, version, &KEY));
    }
}
impl Platform for Memory {
    fn stage_read(&mut self, a: u16, b: &mut [u8]) -> bool {
        if !self.awake || !self.online {
            return false;
        }
        let n = usize::from(a);
        b.copy_from_slice(&self.stage[n..n + b.len()]);
        if self.mutate_after_auth && n + b.len() == usize::from(STAGE_DATA + APP_MAX) {
            self.mutate_after_auth = false;
            self.stage[usize::from(STAGE_DATA) + 151] ^= 1;
        }
        true
    }
    fn app_read(&mut self, a: u16, b: &mut [u8]) -> bool {
        if !self.awake {
            return false;
        }
        let n = usize::from(a);
        b.copy_from_slice(&self.flash[n..n + b.len()]);
        true
    }
    fn app_page(&mut self, a: u16, b: &[u8; 64]) -> bool {
        assert!(self.awake);
        let n = usize::from(a);
        assert_eq!(n % PAGE, 0);
        self.written += 1;
        let mem = &mut self.flash[n..n + PAGE];
        if let Some((step, bytes)) = self.cut_page {
            if step == self.written {
                mem.fill(0xff);
                mem[..bytes].copy_from_slice(&b[..bytes]);
                self.awake = false;
                return false;
            }
        }
        mem.copy_from_slice(b);
        if self.corrupt_readback {
            mem[4] ^= 1;
        }
        true
    }
    fn journal_read(&mut self, a: u8, b: &mut [u8]) -> bool {
        if !self.awake {
            return false;
        }
        let n = usize::from(a);
        b.copy_from_slice(&self.ee[n..n + b.len()]);
        true
    }
    fn journal_write(&mut self, a: u8, b: u8) -> bool {
        assert!(self.awake);
        self.eewritten += 1;
        if let Some((step, complete)) = self.cut_eebyte {
            if self.eewritten == step {
                if complete {
                    self.ee[usize::from(a)] = b;
                } else {
                    self.ee[usize::from(a)] &= b | 0x55;
                } // possible partial transition
                self.awake = false;
                return false;
            }
        }
        self.ee[usize::from(a)] = b;
        true
    }
}

#[test]
fn missing_or_invalid_stage_keeps_known_good_without_write() {
    for case in 0..14 {
        let mut p = Memory::factory();
        let mut img = data(2);
        let mut m = manifest(&img, 11, &KEY);
        match case {
            0 => p.online = false,
            1 => img[300] ^= 1,
            2 => m[44] ^= 1,
            3 => m = manifest(&img, 11, &[3; 32]),
            4 => m = manifest(&img, 10, &KEY),
            5 => m = manifest(&img, 9, &KEY),
            6 => {
                m[10] ^= 1;
                tag(&mut m, &img, &KEY);
            }
            7 => {
                m[16] = 1;
                tag(&mut m, &img, &KEY);
            }
            8 => {
                m[20] = 0;
                m[21] = 0;
                tag(&mut m, &img, &KEY);
            }
            9 => {
                m[31] = 1;
                tag(&mut m, &img, &KEY);
            }
            10 => {
                img[0] = 0xff;
                m = manifest(&img, 11, &KEY);
            }
            11 => {
                img[4 * 30 + 2..4 * 31].copy_from_slice(&0xf001u16.to_le_bytes());
                m = manifest(&img, 11, &KEY);
            }
            12 => {
                img[2..4].copy_from_slice(&(APP_START / 2).to_le_bytes());
                m = manifest(&img, 11, &KEY);
            }
            _ => m = manifest(&img, 0, &KEY),
        }
        p.staged(&img, &m);
        assert_eq!(run(&mut p, &KEY), Outcome::Boot, "case {case}");
        assert_eq!((p.written, p.eewritten), (0, 0));
        assert_eq!(p.flash, data(1));
    }
    let mut p = Memory::factory();
    p.next(2, 11);
    p.flash[300] ^= 1;
    p.online = false;
    assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
    let mut p = Memory::factory();
    p.ee.fill(0xff);
    p.next(2, 11);
    assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
    assert_eq!(p.written, 0);
}

#[test]
fn persist_floor_across_reset_downgrade_and_skip_identical_pages() {
    let mut p = Memory::factory();
    p.next(2, 11);
    assert_eq!(run(&mut p, &KEY), Outcome::Boot);
    assert_eq!(p.flash, data(2));
    assert_eq!(&p.ee[96..165], record(&manifest(&data(2), 11, &KEY)));
    assert_eq!(p.written, usize::from(APP_MAX) / PAGE);
    let n = p.eewritten;
    p.written = 0;
    for v in [11, 10, 9] {
        p.next(4, v);
        assert_eq!(run(&mut p, &KEY), Outcome::Boot);
    }
    assert_eq!((p.written, p.eewritten), (0, n));
    assert_eq!(p.flash, data(2));
    p.next(2, 12);
    assert_eq!(run(&mut p, &KEY), Outcome::Boot);
    assert_eq!(p.written, 0);
    assert_eq!(&p.ee[..69], record(&manifest(&data(2), 12, &KEY)));
}

#[test]
fn each_flash_page_can_lose_power_after_erase_midwrite_or_after_program() {
    let fresh = Memory::factory();
    for index in 1..=usize::from(APP_MAX) / PAGE {
        for bytes in [0, PAGE / 2, PAGE] {
            let mut p = fresh.clone();
            p.next(2, 11);
            p.cut_page = Some((index, bytes));
            assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
            let pages = p.written;
            p.awake = true;
            p.cut_page = None;
            p.online = false;
            assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
            assert_eq!((p.written, p.eewritten), (pages, 0));
            p.online = true;
            assert_eq!(run(&mut p, &KEY), Outcome::Boot);
            assert_eq!(p.flash, data(2));
            assert_eq!(&p.ee[96..165], record(&manifest(&data(2), 11, &KEY)));
        }
    }
}

#[test]
fn every_journal_byte_cut_preserves_the_floor_and_allows_resume() {
    // Rewrite a previously committed slot, which is more demanding than writing
    // into erased EEPROM; neither its stale marker nor a torn marker may win.
    let mut initial = Memory::factory();
    initial.next(2, 11);
    assert_eq!(run(&mut initial, &KEY), Outcome::Boot);
    initial.next(3, 12);
    for pos in 1..=70 {
        for full in [false, true] {
            let mut p = initial.clone();
            p.eewritten = 0;
            p.cut_eebyte = Some((pos, full));
            assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
            p.awake = true;
            p.cut_eebyte = None;
            p.online = false;
            let ready = run(&mut p, &KEY) == Outcome::Boot;
            if ready {
                assert_eq!(&p.ee[..69], record(&manifest(&data(3), 12, &KEY)));
            }
            p.online = true;
            assert_eq!(run(&mut p, &KEY), Outcome::Boot);
            assert_eq!(p.flash, data(3));
            p.next(1, 11);
            assert_eq!(run(&mut p, &KEY), Outcome::Boot);
            assert_eq!(p.flash, data(3));
        }
    }
}

#[test]
fn authentic_equal_release_repairs_damaged_flash_without_changing_the_floor() {
    let mut p = Memory::factory();
    let journal = p.ee;
    p.flash[153] ^= 1;
    p.next(9, 10);
    assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
    assert_eq!((p.written, p.eewritten), (0, 0));
    p.next(1, 10);
    assert_eq!(run(&mut p, &KEY), Outcome::Boot);
    assert_eq!((p.written, p.eewritten), (1, 0));
    assert_eq!(p.flash, data(1));
    assert_eq!(p.ee, journal);
}

#[test]
fn forced_repair_resumes_after_a_torn_application_vector_page() {
    for programmed_bytes in [0, PAGE / 2, PAGE] {
        let mut device = Memory::factory();
        let journal = device.ee;
        device.next(1, 10);
        device.flash[..4].fill(0xff);
        device.flash[192] ^= 1;
        device.cut_page = Some((1, programmed_bytes));
        assert_eq!(run(&mut device, &KEY), Outcome::Recovery);
        assert!(!device.awake);
        assert_eq!(device.ee, journal);

        device.awake = true;
        device.cut_page = None;
        device.online = false;
        assert_eq!(run(&mut device, &KEY), Outcome::Recovery);
        device.online = true;
        assert_eq!(run(&mut device, &KEY), Outcome::Boot);
        assert_eq!(device.flash, data(1));
        assert_eq!(device.ee, journal);
        assert_eq!(device.eewritten, 0);
    }
}

#[test]
fn mutable_stage_readback_failure_and_damaged_trust_recover() {
    for key in [[0; 32], [0xff; 32]] {
        let mut p = Memory::factory();
        let m = manifest(&p.flash, 10, &key);
        p.ee[..69].copy_from_slice(&record(&m));
        assert_eq!(run(&mut p, &key), Outcome::Recovery);
        assert_eq!((p.written, p.eewritten), (0, 0));
    }
    let mut p = Memory::factory();
    p.next(2, 11);
    p.mutate_after_auth = true;
    assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
    assert_eq!(p.eewritten, 0);
    p.next(2, 11);
    assert_eq!(run(&mut p, &KEY), Outcome::Boot);
    let mut p = Memory::factory();
    p.next(2, 11);
    p.corrupt_readback = true;
    assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
    assert_eq!(p.eewritten, 0);
    let mut p = Memory::factory();
    p.ee[43] ^= 1;
    p.next(2, 11);
    assert_eq!(run(&mut p, &KEY), Outcome::Recovery);
    assert_eq!(p.written, 0);
    let mut p = Memory::factory();
    assert_eq!(run(&mut p, &[6; 32]), Outcome::Recovery);
}
