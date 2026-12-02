//! Keyed BLAKE2s-256, RFC 7693, with a 32-byte key and the default parameter block.
const IV: [u32; 8] = [
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
];
const SIGMA: [[u8; 16]; 10] = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    [14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3],
    [11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4],
    [7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8],
    [9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13],
    [2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9],
    [12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11],
    [13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10],
    [6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5],
    [10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0],
];

// A boot image plus its manifest is less than 11 KiB, so the upper counter
// word of RFC 7693 is always zero for this private hashing context.
pub struct Mac {
    h: [u32; 8],
    block: [u8; 64],
    count: u32,
    used: usize,
}

const MIX: [[u8; 4]; 8] = [
    [0, 4, 8, 12],
    [1, 5, 9, 13],
    [2, 6, 10, 14],
    [3, 7, 11, 15],
    [0, 5, 10, 15],
    [1, 6, 11, 12],
    [2, 7, 8, 13],
    [3, 4, 9, 14],
];

#[inline(never)]
fn mix(v: &mut [u32; 16], lanes: &[u8; 4], x: u32, y: u32) {
    let ia = usize::from(lanes[0] & 15);
    let ib = usize::from(lanes[1] & 15);
    let ic = usize::from(lanes[2] & 15);
    let id = usize::from(lanes[3] & 15);
    let (mut a, mut b, mut c, mut d) = (v[ia], v[ib], v[ic], v[id]);
    a = a.wrapping_add(b).wrapping_add(x);
    d = (d ^ a).rotate_right(16);
    c = c.wrapping_add(d);
    b = (b ^ c).rotate_right(12);
    a = a.wrapping_add(b).wrapping_add(y);
    d = (d ^ a).rotate_right(8);
    c = c.wrapping_add(d);
    b = (b ^ c).rotate_right(7);
    v[ia] = a;
    v[ib] = b;
    v[ic] = c;
    v[id] = d;
}

impl Mac {
    pub fn new(key: &[u8; 32]) -> Self {
        let mut h = IV;
        h[0] ^= 0x0101_2020;
        let mut block = [0; 64];
        block[..32].copy_from_slice(key);
        Self {
            h,
            block,
            count: 0,
            used: 64,
        }
    }

    fn compress(&mut self, last: bool) {
        self.count += self.used as u32;
        let mut m = [0u32; 16];
        for (dst, bytes) in m.iter_mut().zip(self.block.chunks_exact(4)) {
            *dst = u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]);
        }
        let mut v = [0; 16];
        v[..8].copy_from_slice(&self.h);
        v[8..].copy_from_slice(&IV);
        v[12] ^= self.count;
        if last {
            v[14] = !v[14];
        }
        for order in &SIGMA {
            for (lanes, pair) in MIX.iter().zip(order.chunks_exact(2)) {
                mix(
                    &mut v,
                    lanes,
                    m[(pair[0] & 15) as usize],
                    m[(pair[1] & 15) as usize],
                );
            }
        }
        for i in 0..8 {
            self.h[i] ^= v[i] ^ v[i + 8];
        }
    }

    pub fn update(&mut self, mut input: &[u8]) {
        while !input.is_empty() {
            if self.used == 64 {
                self.compress(false);
                self.used = 0;
            }
            let size = input.len().min(64 - self.used);
            self.block[self.used..self.used + size].copy_from_slice(&input[..size]);
            self.used += size;
            input = &input[size..];
        }
    }

    pub fn finish(&mut self) -> [u8; 32] {
        self.block[self.used..].fill(0);
        self.compress(true);
        let mut digest = [0; 32];
        for (to, h) in digest.chunks_exact_mut(4).zip(&self.h) {
            to.copy_from_slice(&h.to_le_bytes());
        }
        digest
    }
}

pub fn equal(left: &[u8], right: &[u8]) -> bool {
    left.len() == right.len()
        && left
            .iter()
            .zip(right)
            .fold(0u8, |diff, (a, b)| diff | (a ^ b))
            == 0
}
