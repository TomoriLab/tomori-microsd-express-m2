//! Linux PCI configuration access for an individually qualified, empty R9.
//! Only the staging engine may issue serial EEPROM operations.
use crate::firmware::{self, Package, Registers};
use crate::linux::{self, bdf, cap_from};
use std::fs::{self, File, OpenOptions};
use std::io;
use std::os::unix::fs::{FileExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

const CONTROL: u64 = 0x308;
const ADDRESS_DATA: u64 = 0x30c;

fn rd<const N: usize>(fd: &File, at: u64) -> Result<[u8; N], String> {
    let mut buf = [0; N];
    if fd
        .read_at(&mut buf, at)
        .map_err(|e| format!("PCI config {at:#x}: {e}"))?
        != N
    {
        return Err(format!("Short PCI configuration read at {at:#x}"));
    }
    Ok(buf)
}
fn word(fd: &File, at: u64) -> Result<u16, String> {
    rd(fd, at).map(u16::from_le_bytes)
}
fn dword(fd: &File, at: u64) -> Result<u32, String> {
    rd(fd, at).map(u32::from_le_bytes)
}
#[derive(PartialEq, Eq)]
struct Identity {
    revision: u8,
    subsystem: u32,
    dsn: String,
}

fn identity(fd: &File) -> Result<Identity, String> {
    let cap = cap_from(fd)
        .map_err(|e| e.to_string())?
        .ok_or("Missing PCIe bridge capability")?;
    if dword(fd, 0)? != 0xc008_12d8
        || (cap.flags >> 4) & 15 != 5
        || rd::<1>(fd, 0xa4)?[0] != 0x0d
        || word(fd, 0x1a0)? != 3
    {
        return Err("Unexpected bridge silicon, port role, subsystem or DSN capability".into());
    }
    let serial = u64::from_le_bytes(rd(fd, 0x1a4)?);
    if matches!(serial, 0 | 0xffff_ffff_ffff_ffff | 0x0816_4896_0000_12d8) {
        return Err("This bridge does not carry a distinct factory-qualified serial".into());
    }
    Ok(Identity {
        revision: rd::<1>(fd, 8)?[0],
        subsystem: dword(fd, 0xa8)?,
        dsn: format!("{serial:016x}"),
    })
}

fn no_storage(bridge: &Path, devices: &Path, blocks: &Path) -> Result<(), String> {
    let ports = linux::r9_ports(bridge)
        .map_err(|e| e.to_string())?
        .ok_or("Cannot verify the R9 managed six-port layout")?;
    // The kernel can retain a child even after link power-down. Reject any PCI
    // descendant other than those five managed port functions.
    for entry in fs::read_dir(devices).map_err(|e| e.to_string())? {
        let path = fs::canonicalize(entry.map_err(|e| e.to_string())?.path())
            .map_err(|e| e.to_string())?;
        if path != bridge && path.starts_with(bridge) && !ports.values().any(|v| v == &path) {
            return Err("A downstream PCI device is still present".into());
        }
    }
    for (port, path) in ports {
        let fd = File::open(path.join("config")).map_err(|e| e.to_string())?;
        let c = cap_from(&fd)
            .map_err(|e| e.to_string())?
            .ok_or("Missing downstream PCIe capability")?;
        if dword(&fd, 0)? != 0xc008_12d8
            || (c.flags >> 4) & 15 != 6
            || c.link >> 24 != u32::from(port)
            || c.link & (1 << 20) == 0
            || word(&fd, c.offset + 0x12)? & 0x2800 != 0
        {
            return Err("Downstream link is active, training, unreadable, or changed".into());
        }
        if port == 1
            && (c.flags & 0x100 == 0
                || c.slot & 0x42 != 0x42
                || word(&fd, c.offset + 0x1a)? & 0x40 != 0
                || word(&fd, c.offset + 0x18)? & 0x400 == 0)
        {
            return Err("The card slot is powered, occupied, or no longer managed".into());
        }
    }
    for entry in fs::read_dir(blocks).map_err(|e| e.to_string())? {
        let path = fs::canonicalize(entry.map_err(|e| e.to_string())?.path())
            .map_err(|e| e.to_string())?;
        if path.starts_with(bridge) {
            return Err("The kernel still associates a block device with this bridge".into());
        }
    }
    Ok(())
}

fn lock_unit(run: &Path, dsn: &str) -> Result<File, String> {
    // /run is controlled by the administrator. Never follow an existing link
    // or use a lock inode replaceable by another account. The name and flock
    // semantics match the existing Python service tool.
    let parent = fs::symlink_metadata(run).map_err(|e| e.to_string())?;
    if !parent.is_dir() || parent.uid() != 0 || parent.mode() & 0o022 != 0 {
        return Err("Untrusted update lock directory".into());
    }
    let path = run.join(format!("tomori-field-{dsn}.lock"));
    let newly = OpenOptions::new()
        .create_new(true)
        .read(true)
        .write(true)
        .mode(0o600)
        .open(&path);
    let file = match newly {
        Ok(f) => f,
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {
            let md = fs::symlink_metadata(&path).map_err(|e| e.to_string())?;
            if !md.is_file() || md.uid() != 0 || md.mode() & 0o022 != 0 || md.nlink() != 1 {
                return Err("Untrusted update lock file".into());
            }
            let f = OpenOptions::new()
                .read(true)
                .write(true)
                .open(&path)
                .map_err(|e| e.to_string())?;
            let opened = f.metadata().map_err(|e| e.to_string())?;
            if (opened.dev(), opened.ino()) != (md.dev(), md.ino()) {
                return Err("Update lock changed".into());
            }
            f
        }
        Err(e) => return Err(format!("Cannot create update lock: {e}")),
    };
    file.try_lock()
        .map_err(|e| format!("Cannot exclusively lock this device: {e}"))?;
    Ok(file)
}

struct Session {
    fd: File,
    bridge: PathBuf,
    ident: Identity,
    dev_ino: (u64, u64),
    devices: PathBuf,
    blocks: PathBuf,
    word_address: Option<u16>,
}
impl Session {
    fn check(&self) -> Result<(), String> {
        let current = fs::metadata(&self.bridge).map_err(|e| e.to_string())?;
        if (current.dev(), current.ino()) != self.dev_ino || identity(&self.fd)? != self.ident {
            return Err("Factory-qualified bridge changed during update".into());
        }
        no_storage(&self.bridge, &self.devices, &self.blocks)
    }
}

fn permitted_word(word: u16) -> bool {
    let byte = usize::from(word) * 2;
    (0x0100..0x0140).contains(&byte) || (0x0200..0x0200 + firmware::APP_SIZE).contains(&byte)
}
impl Registers for Session {
    fn read(&mut self, reg: u64) -> Result<u32, String> {
        if !matches!(reg, CONTROL | ADDRESS_DATA) {
            return Err("Unexpected EEPROM bridge register".into());
        }
        dword(&self.fd, reg)
    }
    fn write(&mut self, reg: u64, val: u32) -> Result<(), String> {
        match reg {
            CONTROL => {
                let opcode = (val >> 16) & 255;
                match opcode {
                    2 | 6 => {
                        self.check()?;
                        if opcode == 2 && !self.word_address.is_some_and(permitted_word) {
                            return Err(
                                "Write falls outside the enrolled update staging area".into()
                            );
                        }
                    }
                    3..=5 => {}
                    _ => return Err("Unexpected EEPROM command".into()),
                }
            }
            ADDRESS_DATA => {}
            _ => return Err("Unexpected EEPROM bridge register".into()),
        }
        if self
            .fd
            .write_at(&val.to_le_bytes(), reg)
            .map_err(|e| e.to_string())?
            != 4
        {
            return Err("Short PCI configuration write".into());
        }
        if reg == ADDRESS_DATA {
            self.word_address = Some(val as u16);
        }
        Ok(())
    }
    fn barrier(&mut self) -> Result<(), String> {
        self.check()
    }
}

pub(crate) fn update(address: &str, package: &Package) -> Result<(), String> {
    if !bdf(address) || address.bytes().any(|b| b.is_ascii_uppercase()) {
        return Err("Supply a complete lowercase PCI BDF, e.g. 0000:03:00.0".into());
    }
    let devices = PathBuf::from("/sys/bus/pci/devices");
    let blocks = PathBuf::from("/sys/class/block");
    let bridge = fs::canonicalize(devices.join(address)).map_err(|e| e.to_string())?;
    if !bridge.starts_with("/sys/devices") {
        return Err("Invalid PCI sysfs path".into());
    }
    let pinned = fs::metadata(&bridge).map_err(|e| e.to_string())?;
    let config = bridge.join("config");
    let probe = File::open(&config).map_err(|e| e.to_string())?;
    let ident = identity(&probe)?;
    let expected = crate::qualification::verify(&ident.dsn, ident.revision, ident.subsystem)?;
    no_storage(&bridge, &devices, &blocks)?;
    let _lock = lock_unit(Path::new("/run"), &ident.dsn)?;
    let fd = OpenOptions::new()
        .read(true)
        .write(true)
        .open(&config)
        .map_err(|e| e.to_string())?;
    let mut session = Session {
        fd,
        bridge,
        ident,
        dev_ino: (pinned.dev(), pinned.ino()),
        devices,
        blocks,
        word_address: None,
    };
    session.check()?;
    firmware::stage(&mut session, package, &expected).map(|_| ())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::linux::tests::Tree;
    use std::os::unix::fs::symlink;

    fn topology() -> (Tree, PathBuf, PathBuf) {
        let tree = Tree::new();
        let devices = tree.0.join("bus-index");
        let blocks = tree.0.join("block-index");
        fs::create_dir(&devices).unwrap();
        fs::create_dir(&blocks).unwrap();
        for port in [1, 4, 5, 6, 7] {
            let path = tree.port(port);
            symlink(&path, devices.join(path.file_name().unwrap())).unwrap();
        }
        let config = tree.port(1).join("config");
        let mut bytes = fs::read(&config).unwrap();
        bytes[0x88..0x8a].copy_from_slice(&0x400u16.to_le_bytes());
        fs::write(config, bytes).unwrap();
        (tree, devices, blocks)
    }

    #[test]
    fn empty_means_power_off_all_links_inactive_no_children_or_block() {
        for failure in 0..8 {
            let (t, index, blocks) = topology();
            assert!(no_storage(&t.0, &index, &blocks).is_ok());
            let path = t.port(if failure == 7 { 4 } else { 1 }).join("config");
            let mut bytes = fs::read(&path).unwrap();
            match failure {
                0 => bytes[0x89] = 0,     // slot powered
                1 => bytes[0x8a] |= 0x40, // presence detected
                2 => bytes[0x83] |= 0x20, // data link layer active
                3 => bytes[0x83] |= 0x08, // link training
                4 => {
                    symlink(t.port(1), blocks.join("nvme0n1")).unwrap();
                }
                5 => {
                    let nested = t.port(1).join("0000:03:00.0");
                    fs::create_dir(&nested).unwrap();
                    symlink(nested, index.join("0000:03:00.0")).unwrap();
                }
                6 => bytes[0x84] ^= 0x20,  // slot capability changed
                _ => bytes[0x7e] &= !0x10, // DLL active reporting unavailable
            }
            fs::write(path, bytes).unwrap();
            assert!(
                no_storage(&t.0, &index, &blocks).is_err(),
                "failure {failure}"
            );
        }
    }

    #[test]
    fn identity_requires_unique_serial_and_upstream_capabilities() {
        let t = Tree::new();
        let path = t.0.join("config");
        let mut bytes = fs::read(&path).unwrap();
        bytes.resize(0x200, 0);
        bytes[0xa4] = 0x0d;
        bytes[0xa8..0xac].copy_from_slice(&0xc00812d8u32.to_le_bytes());
        bytes[8] = 0x11;
        bytes[0x1a0] = 3;
        for serial in [
            0,
            0xffff_ffff_ffff_ffff,
            0x0816_4896_0000_12d8,
            0x0102_0304_0506_0708u64,
        ] {
            bytes[0x1a4..0x1ac].copy_from_slice(&serial.to_le_bytes());
            fs::write(&path, &bytes).unwrap();
            let id = identity(&File::open(&path).unwrap());
            if serial == 0x0102_0304_0506_0708 {
                let id = id.unwrap();
                assert_eq!(id.dsn, "0102030405060708");
                assert_eq!(id.subsystem, 0xc00812d8);
                assert_eq!(id.revision, 0x11);
            } else {
                assert!(id.is_err());
            }
        }
        bytes[0xa4] = 0;
        fs::write(&path, &bytes).unwrap();
        assert!(identity(&File::open(path).unwrap()).is_err());
    }
    #[test]
    fn writes_only_manifest_and_staged_payload() {
        for word in 0..=u16::MAX {
            let addr = u32::from(word) * 2;
            assert_eq!(
                permitted_word(word),
                (0x100..0x140).contains(&addr) || (0x200..0x2400).contains(&addr)
            );
        }
        assert!(!permitted_word(0x3000 / 2));
        assert!(!permitted_word(0x3080 / 2));
    }
}
