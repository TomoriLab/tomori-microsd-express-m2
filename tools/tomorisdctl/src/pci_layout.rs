//! R9 layout fields published in standard PCIe configuration space.
pub(super) const VENDOR: u16 = 0x12d8;
pub(super) const DEVICE: u16 = 0xc008;
pub(super) const PORTS: [u8; 5] = [1, 4, 5, 6, 7];
pub(super) const LINK_MASK: u32 = 0xff3c_0fff;
pub(super) const UPSTREAM_LINK: u32 = 0x0004_0013;
pub(super) const CARD_LINK: u32 = 0x0138_0013;
pub(super) const CARD_SLOT: u32 = (1 << 19) | (1 << 15) | (18 << 7) | 0x43;
