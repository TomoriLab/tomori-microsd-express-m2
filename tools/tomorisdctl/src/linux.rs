//! Read-only recognition of the R9 port layout in Linux PCI sysfs.
//! The standard PCIe capability is discovered through the capability list.
use crate::{pci_layout, Adapter};
use pci_layout::PORTS;
use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};

type Id = (u16, u16);
type Mask = (u32, u32);

#[derive(Clone, Copy)]
struct Profile {
    upstream: Id,
    downstream: Id,
    upstream_link: Mask,
    card_link: Mask,
    slot_cap: Mask,
    pcie_version: Option<u8>,
}

// These match the checks performed before enabling the link in the R9
// controller's configure() in work/A7-routing/rust/src/logic.rs.
const R9: Profile = Profile {
    upstream: (pci_layout::VENDOR, pci_layout::DEVICE),
    downstream: (pci_layout::VENDOR, pci_layout::DEVICE),
    upstream_link: (pci_layout::LINK_MASK, pci_layout::UPSTREAM_LINK),
    card_link: (pci_layout::LINK_MASK, pci_layout::CARD_LINK),
    slot_cap: (u32::MAX, pci_layout::CARD_SLOT),
    pcie_version: Some(2),
};

pub(super) fn bdf(name: &str) -> bool {
    let b = name.as_bytes();
    b.len() == 12
        && b[4] == b':'
        && b[7] == b':'
        && b[10] == b'.'
        && b[8] <= b'1'
        && (b'0'..=b'7').contains(&b[11])
        && b.iter()
            .enumerate()
            .all(|(i, v)| matches!(i, 4 | 7 | 10) || v.is_ascii_hexdigit())
}

fn number(dev: &Path, field: &str) -> io::Result<u32> {
    let value = fs::read_to_string(dev.join(field))?;
    u32::from_str_radix(value.trim().trim_start_matches("0x"), 16)
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, format!("invalid PCI {field}")))
}

fn bridge(dev: &Path, id: Id) -> io::Result<bool> {
    Ok(number(dev, "vendor")? == u32::from(id.0)
        && number(dev, "device")? == u32::from(id.1)
        && number(dev, "class")? >> 8 == 0x0604)
}

fn children(dir: &Path) -> io::Result<Vec<PathBuf>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        if entry.file_name().to_str().is_some_and(bdf) {
            found.push(entry.path());
        }
    }
    found.sort();
    Ok(found)
}

#[derive(Clone, Copy)]
pub(super) struct Capability {
    pub offset: u64,
    pub flags: u16,
    pub link: u32,
    pub slot: u32,
}

fn truncated() -> io::Error {
    io::Error::new(
        io::ErrorKind::PermissionDenied,
        "Linux did not expose the full standard PCI configuration space",
    )
}

fn pcie_capability(dev: &Path) -> io::Result<Option<Capability>> {
    let file = File::open(dev.join("config"))?;
    cap_from(&file)
}

pub(super) fn cap_from(file: &File) -> io::Result<Option<Capability>> {
    let mut config = [0u8; 256];
    #[cfg(unix)]
    let n = {
        use std::os::unix::fs::FileExt;
        file.read_at(&mut config, 0)?
    };
    #[cfg(windows)]
    let n = {
        use std::os::windows::fs::FileExt;
        file.seek_read(&mut config, 0)?
    };
    let c = &config[..n];
    if n < 64 {
        return Err(truncated());
    }
    // Type 1 header, status capability-list bit. 0xff values can be observed
    // when a tunnel or board vanishes during enumeration.
    if c[0] == 0xff && c[1] == 0xff || c[0x0e] & 0x7f != 1 || c[0x06] & 0x10 == 0 {
        return Ok(None);
    }
    let mut ptr = c[0x34] as usize;
    let mut visited = [false; 64];
    while ptr != 0 {
        if ptr < 0x40 || !ptr.is_multiple_of(4) || visited[ptr / 4] {
            return Ok(None);
        }
        visited[ptr / 4] = true;
        if ptr + 2 > n {
            return if n < 256 { Err(truncated()) } else { Ok(None) };
        }
        if c[ptr] == 0x10 {
            if ptr + 24 > n {
                return if n < 256 { Err(truncated()) } else { Ok(None) };
            }
            let dword =
                |off: usize| u32::from_le_bytes(c[ptr + off..ptr + off + 4].try_into().unwrap());
            return Ok(Some(Capability {
                offset: ptr as u64,
                flags: u16::from_le_bytes([c[ptr + 2], c[ptr + 3]]),
                link: dword(12),
                slot: dword(20),
            }));
        }
        ptr = c[ptr + 1] as usize;
    }
    Ok(None)
}

fn masked(v: u32, (mask, expected): Mask) -> bool {
    v & mask == expected
}
fn role(c: Capability, ty: u16, profile: Profile) -> bool {
    (c.flags >> 4) & 15 == ty
        && profile
            .pcie_version
            .is_none_or(|v| c.flags & 15 == u16::from(v))
}

fn models(port: &Path) -> io::Result<Vec<Option<String>>> {
    let mut found = Vec::new();
    for endpoint in children(port)? {
        if number(&endpoint, "class")? != 0x010802 {
            continue;
        }
        let mut controllers = Vec::new();
        match fs::read_dir(endpoint.join("nvme")) {
            Ok(entries) => {
                for entry in entries {
                    let entry = entry?;
                    let name = entry.file_name();
                    if name
                        .to_str()
                        .and_then(|s| s.strip_prefix("nvme"))
                        .is_some_and(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()))
                    {
                        controllers.push(entry.path());
                    }
                }
            }
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::NotFound | io::ErrorKind::PermissionDenied
                ) => {}
            Err(e) => return Err(e),
        }
        controllers.sort();
        if controllers.is_empty() {
            found.push(None);
        }
        for ctrl in controllers {
            let model = fs::read_to_string(ctrl.join("model")).ok().and_then(|s| {
                let name = s.trim();
                (!name.is_empty() && !name.chars().any(char::is_control)).then(|| name.to_owned())
            });
            found.push(model);
        }
    }
    Ok(found)
}

fn matched_ports(dev: &Path, profile: Profile) -> io::Result<Option<BTreeMap<u8, PathBuf>>> {
    if !bridge(dev, profile.upstream)? {
        return Ok(None);
    }
    // This shape is visible even when standard capabilities are restricted.
    // It excludes downstream and generic bridges before requesting config.
    let children = children(dev)?;
    if children.len() != PORTS.len() {
        return Ok(None);
    }
    for d in &children {
        if !bridge(d, profile.downstream)? {
            return Ok(None);
        }
    }
    let Some(up) = pcie_capability(dev)? else {
        return Ok(None);
    };
    if !role(up, 5, profile) || up.flags & 0x100 != 0 || !masked(up.link, profile.upstream_link) {
        return Ok(None);
    }
    let mut ports = BTreeMap::new();
    for down in children {
        let Some(c) = pcie_capability(&down)? else {
            return Ok(None);
        };
        let port = (c.link >> 24) as u8;
        if !role(c, 6, profile) || !PORTS.contains(&port) || ports.insert(port, down).is_some() {
            return Ok(None);
        }
        if port == 1
            && (c.flags & 0x100 == 0
                || !masked(c.link, profile.card_link)
                || !masked(c.slot, profile.slot_cap))
        {
            return Ok(None);
        }
    }
    Ok(Some(ports))
}

pub(super) fn r9_ports(dev: &Path) -> io::Result<Option<BTreeMap<u8, PathBuf>>> {
    matched_ports(dev, R9)
}

fn candidate(dev: &Path, profile: Profile) -> io::Result<Option<Vec<Option<String>>>> {
    matched_ports(dev, profile)?
        .map(|p| models(&p[&1]))
        .transpose()
}
fn scan_tree(root: &Path, profile: Profile) -> Result<Vec<Adapter>, String> {
    let entries = children(&root.join("bus/pci/devices"))
        .map_err(|e| format!("Cannot enumerate Linux PCI devices: {e}"))?;
    let mut result = Vec::new();
    let mut unreadable = Vec::new();
    let devices = fs::canonicalize(root.join("devices"))
        .map_err(|e| format!("Cannot resolve Linux device tree: {e}"))?;
    for entry in entries {
        let dev = match fs::canonicalize(&entry) {
            Ok(v) => v,
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Err(e) => return Err(e.to_string()),
        };
        let Ok(relative) = dev.strip_prefix(&devices) else {
            continue;
        };
        let location = format!(
            "/sys/devices/{}",
            relative
                .iter()
                .map(|s| s.to_string_lossy())
                .collect::<Vec<_>>()
                .join("/")
        );
        match candidate(&dev, profile) {
            Ok(Some(models)) => result.push(Adapter { location, models }),
            Ok(None) => {}
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(e) if e.kind() == io::ErrorKind::PermissionDenied => unreadable.push(location),
            Err(e) => return Err(format!("{location}: {e}")),
        }
    }
    if !unreadable.is_empty() {
        let message=format!("Cannot verify PCIe capability, port and slot registers for {}. Linux may limit config reads to 64 bytes. Run the same read-only command with permission to read standard PCI configuration space.",unreadable.join(", "));
        if result.is_empty() {
            return Err(message);
        }
        eprintln!("{message}");
    }
    Ok(result)
}

pub(crate) fn scan() -> Result<Vec<Adapter>, String> {
    #[cfg(tomori_qemu_fixture)]
    return crate::qemu_listing::scan();
    #[cfg(not(tomori_qemu_fixture))]
    scan_tree(Path::new("/sys"), R9)
}

// The QEMU surrogate has different silicon IDs and immutable advertised caps.
// Production scan() always uses R9. The fixture retains all topology checks.
#[cfg(any(test, tomori_qemu_fixture))]
pub(crate) fn scan_qemu(
    root: &Path,
    upstream_link: Mask,
    card_link: Mask,
    slot_cap: Mask,
) -> Result<Vec<Adapter>, String> {
    let qemu = Profile {
        upstream: (0x104c, 0x8232),
        downstream: (0x104c, 0x8233),
        upstream_link,
        card_link,
        slot_cap,
        pcie_version: None,
    };
    scan_tree(root, qemu)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    static SEQ: AtomicUsize = AtomicUsize::new(0);

    pub(crate) struct Tree(pub(crate) PathBuf);
    impl Tree {
        pub(crate) fn new() -> Self {
            let path = std::env::temp_dir().join(format!(
                "tomori-linux-{}-{}",
                std::process::id(),
                SEQ.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&path).unwrap();
            let tree = Self(path);
            entry(&tree.0, 5, 0);
            for port in PORTS {
                entry(&tree.port(port), 6, port);
            }
            tree
        }
        pub(crate) fn port(&self, port: u8) -> PathBuf {
            self.0.join(format!("0000:02:{port:02x}.0"))
        }
    }
    impl Drop for Tree {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    fn entry(dir: &Path, kind: u16, port: u8) {
        fs::create_dir_all(dir).unwrap();
        for (k, v) in [
            ("vendor", "0x12d8"),
            ("device", "0xc008"),
            ("class", "0x060400"),
        ] {
            fs::write(dir.join(k), v).unwrap();
        }
        // Conventional chain includes a preceding capability at 0x40.
        let mut config = [0u8; 256];
        config[..4].copy_from_slice(&0xc00812d8u32.to_le_bytes());
        config[6] = 0x10;
        config[14] = 1;
        config[0x34] = 0x40;
        config[0x40] = 1;
        config[0x41] = 0x70;
        config[0x70] = 0x10;
        let flags = 2 | kind << 4 | if port == 1 { 0x100 } else { 0 };
        config[0x72..0x74].copy_from_slice(&flags.to_le_bytes());
        let link = if port == 0 {
            R9.upstream_link.1
        } else {
            (u32::from(port) << 24) | 0x00380013
        };
        config[0x7c..0x80].copy_from_slice(&link.to_le_bytes());
        if port == 1 {
            config[0x84..0x88].copy_from_slice(&R9.slot_cap.1.to_le_bytes());
        }
        fs::write(dir.join("config"), config).unwrap();
    }
    fn add_nvme(port: &Path, model: Option<&str>) {
        let dev = port.join("0000:03:00.0");
        fs::create_dir_all(&dev).unwrap();
        fs::write(dev.join("class"), "0x010802").unwrap();
        if let Some(model) = model {
            let driver = dev.join("nvme/nvme0");
            fs::create_dir_all(&driver).unwrap();
            fs::write(driver.join("model"), model).unwrap();
        }
    }
    #[test]
    fn exact_signature_reports_only_the_card_port() {
        let t = Tree::new();
        add_nvme(&t.port(4), Some("unrelated SSD"));
        assert_eq!(candidate(&t.0, R9).unwrap(), Some(vec![]));
        add_nvme(&t.port(1), None);
        assert_eq!(candidate(&t.0, R9).unwrap(), Some(vec![None]));
        add_nvme(&t.port(1), Some("  Example SD Express  \n"));
        assert_eq!(
            candidate(&t.0, R9).unwrap(),
            Some(vec![Some("Example SD Express".into())])
        );
    }
    #[test]
    fn rejects_other_topologies_and_capabilities() {
        for case in 0..8 {
            let t = Tree::new();
            let p = t.port(1);
            let mut c = fs::read(p.join("config")).unwrap();
            match case {
                0 => {
                    fs::remove_dir_all(t.port(7)).unwrap();
                }
                1 => {
                    entry(&t.port(3), 6, 3);
                }
                2 => {
                    fs::write(t.port(4).join("device"), "0xabcd").unwrap();
                }
                3 => {
                    c[0x7f] = 4;
                }
                4 => {
                    c[0x72] = 0x52;
                }
                5 => {
                    c[0x7c] = 0x12;
                }
                6 => {
                    c[0x84] ^= 0x20;
                }
                _ => {
                    c[0x41] = 0x40;
                }
            }
            fs::write(p.join("config"), c).unwrap();
            assert!(candidate(&t.0, R9).unwrap().is_none(), "case {case}");
        }
    }
    #[test]
    #[cfg(unix)]
    fn canonical_sysfs_path_and_qemu_ids_are_distinct() {
        use std::os::unix::fs::symlink;
        let t = Tree::new();
        let fixture = t.0.join("sys");
        let index = fixture.join("bus/pci/devices");
        let devices = fixture.join("devices/pci0000:00");
        fs::create_dir_all(&index).unwrap();
        fs::create_dir_all(&devices).unwrap();
        let up = devices.join("0000:01:00.0");
        entry(&up, 5, 0);
        for port in PORTS {
            entry(&up.join(format!("0000:02:{port:02x}.0")), 6, port);
        }
        symlink(&up, index.join("0000:01:00.0")).unwrap();
        assert_eq!(
            scan_tree(&fixture, R9).unwrap()[0].location,
            "/sys/devices/pci0000:00/0000:01:00.0"
        );
        assert!(
            scan_qemu(&fixture, R9.upstream_link, R9.card_link, R9.slot_cap)
                .unwrap()
                .is_empty()
        );
    }
    #[test]
    fn truncated_config_distinguishes_insufficient_access_from_no_match() {
        let t = Tree::new();
        let conf = t.0.join("config");
        let c = fs::read(&conf).unwrap();
        fs::write(conf, &c[..64]).unwrap();
        assert_eq!(
            candidate(&t.0, R9).unwrap_err().kind(),
            io::ErrorKind::PermissionDenied
        );
    }
}
