//! Decode Apple's IOService-plane ioreg archive. A PCI function can have
//! intervening driver/service nodes before its immediate child PCI functions.
//! The register properties come from IOPCIBridge::checkProperties in Apple's
//! IOPCIFamily. The archive structure is emitted by IOKitTools/ioreg.tproj.
use crate::{pci_layout, Adapter};
use plist::{Dictionary, Value};
use std::collections::{BTreeMap, BTreeSet};

const FLAGS: &str = "IOPCIExpressCapabilities";
const LINK: &str = "IOPCIExpressLinkCapabilities";
const SLOT: &str = "IOPCIExpressSlotCapabilities";

fn children(node: &Dictionary) -> impl Iterator<Item = &Dictionary> {
    node.get("IORegistryEntryChildren")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(Value::as_dictionary)
}

fn conforms(node: &Dictionary, class: &str) -> bool {
    node.get("IOObjectClass").and_then(Value::as_string) == Some(class)
        || node
            .get("IOObjectInheritance")
            .and_then(Value::as_array)
            .is_some_and(|classes| classes.iter().any(|c| c.as_string() == Some(class)))
}

// IOPCIBridge publishes IDs/class as OSData and its PCIe properties as numbers.
fn register(node: &Dictionary, name: &str) -> Option<u32> {
    let value = node.get(name)?;
    if let Some(number) = value.as_unsigned_integer() {
        u32::try_from(number).ok()
    } else {
        Some(u32::from_le_bytes(value.as_data()?.try_into().ok()?))
    }
}

fn bridge(node: &Dictionary) -> bool {
    conforms(node, "IOPCIDevice")
        && register(node, "vendor-id") == Some(pci_layout::VENDOR.into())
        && register(node, "device-id") == Some(pci_layout::DEVICE.into())
        && register(node, "class-code").is_some_and(|c| c >> 8 == 0x0604)
}

fn nearest_pci<'a>(parent: &'a Dictionary, found: &mut Vec<&'a Dictionary>) {
    for child in children(parent) {
        if conforms(child, "IOPCIDevice") {
            found.push(child);
        } else {
            nearest_pci(child, found);
        }
    }
}

fn property_text(value: Option<&Value>) -> Option<String> {
    let value = value?;
    let raw = match value {
        Value::String(s) => s.as_str(),
        Value::Data(bytes) => std::str::from_utf8(bytes).ok()?,
        _ => return None,
    };
    let s = raw.trim_matches(|c: char| c == '\0' || c.is_ascii_whitespace());
    (!s.is_empty() && !s.chars().any(char::is_control)).then(|| s.to_string())
}

fn storage_models(
    node: &Dictionary,
    controllers: &mut BTreeSet<String>,
    products: &mut BTreeSet<String>,
) {
    for child in children(node) {
        if conforms(child, "IOPCIDevice") {
            continue;
        }
        if conforms(child, "IONVMeController") {
            let inner = child
                .get("Controller Characteristics")
                .and_then(Value::as_dictionary);
            if let Some(model) = property_text(child.get("Model Number"))
                .or_else(|| property_text(inner.and_then(|p| p.get("Model Number"))))
            {
                controllers.insert(model);
            }
        }
        if conforms(child, "IOBlockStorageDevice") {
            let inner = child
                .get("Device Characteristics")
                .and_then(Value::as_dictionary);
            if let Some(model) = property_text(inner.and_then(|p| p.get("Product Name"))) {
                products.insert(model);
            }
        }
        storage_models(child, controllers, products);
    }
}

fn models(p1: &Dictionary) -> Vec<Option<String>> {
    let mut endpoints = Vec::new();
    nearest_pci(p1, &mut endpoints);
    endpoints
        .into_iter()
        .filter(|n| register(n, "class-code") == Some(0x010802))
        .map(|endpoint| {
            let mut controllers = BTreeSet::new();
            let mut products = BTreeSet::new();
            storage_models(endpoint, &mut controllers, &mut products);
            let names = if controllers.is_empty() {
                products
            } else {
                controllers
            };
            (names.len() == 1).then(|| names.into_iter().next().unwrap())
        })
        .collect()
}

fn required(node: &Dictionary, field: &str) -> Result<u32, String> {
    register(node, field).ok_or_else(|| {
        format!("IORegistry omitted {field} for a possible A7; its port layout cannot be verified")
    })
}

fn candidate(node: &Dictionary) -> Result<Option<Adapter>, String> {
    if !bridge(node) {
        return Ok(None);
    }
    let mut ports = Vec::new();
    nearest_pci(node, &mut ports);
    if ports.len() != pci_layout::PORTS.len() || !ports.iter().all(|p| bridge(p)) {
        return Ok(None);
    }
    // Match capability version 2, role, and upstream Slot Implemented clear.
    if required(node, FLAGS)? & 0x1ff != 0x52
        || required(node, LINK)? & pci_layout::LINK_MASK != pci_layout::UPSTREAM_LINK
    {
        return Ok(None);
    }
    let mut mapped = BTreeMap::new();
    for port in ports {
        let flags = required(port, FLAGS)?;
        let link = required(port, LINK)?;
        if flags & 0xff != 0x62 || mapped.insert(link >> 24, port).is_some() {
            return Ok(None);
        }
    }
    if !mapped.keys().copied().eq(pci_layout::PORTS.map(u32::from)) {
        return Ok(None);
    }
    let port = mapped[&1];
    if required(port, FLAGS)? & 0x100 == 0
        || required(port, LINK)? & pci_layout::LINK_MASK != pci_layout::CARD_LINK
        || required(port, SLOT)? != pci_layout::CARD_SLOT
    {
        return Ok(None);
    }
    let id = node
        .get("IORegistryEntryID")
        .and_then(Value::as_unsigned_integer)
        .ok_or("IORegistry did not publish the upstream entry ID")?;
    Ok(Some(Adapter {
        location: format!("IOService:registry-id:{id:#x}"),
        models: models(port),
    }))
}

fn visit(node: &Dictionary, found: &mut Vec<Adapter>, errors: &mut BTreeSet<String>) {
    match candidate(node) {
        Ok(Some(adapter)) => found.push(adapter),
        Err(e) => {
            errors.insert(e);
        }
        Ok(None) => {}
    }
    for child in children(node) {
        visit(child, found, errors);
    }
}

fn scan_plist(archive: &Value) -> Result<Vec<Adapter>, String> {
    let roots = archive
        .as_array()
        .ok_or("Unexpected IORegistry plist root")?;
    let mut found = Vec::new();
    let mut errors = BTreeSet::new();
    for node in roots {
        visit(
            node.as_dictionary().ok_or("Invalid IORegistry entry")?,
            &mut found,
            &mut errors,
        );
    }
    if !errors.is_empty() {
        let message = errors.into_iter().collect::<Vec<_>>().join("; ");
        if found.is_empty() {
            return Err(message);
        }
        eprintln!("tomorisdctl: {message}");
    }
    found.sort_by(|a, b| a.location.cmp(&b.location));
    Ok(found)
}

#[cfg(target_os = "macos")]
pub(crate) fn scan() -> Result<Vec<Adapter>, String> {
    let output = std::process::Command::new("/usr/sbin/ioreg")
        .args([
            "-a",
            "-i",
            "-l",
            "-p",
            "IOService",
            "-r",
            "-c",
            "IOPCIDevice",
        ])
        .output()
        .map_err(|e| format!("Cannot run ioreg: {e}"))?;
    if !output.status.success() {
        return Err(format!("ioreg failed ({})", output.status));
    }
    if output.stdout.is_empty() {
        return Ok(Vec::new());
    }
    let archive = Value::from_reader(std::io::Cursor::new(output.stdout))
        .map_err(|e| format!("Invalid IORegistry archive: {e}"))?;
    scan_plist(&archive)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn node(class: &str, kids: Vec<Value>) -> Dictionary {
        let mut n = Dictionary::new();
        n.insert("IOObjectClass".into(), Value::String(class.into()));
        n.insert("IORegistryEntryChildren".into(), Value::Array(kids));
        n
    }
    fn wrap(kids: Vec<Value>) -> Value {
        Value::Dictionary(node("IOService", kids))
    }
    fn pci(class: u32, kids: Vec<Value>) -> Dictionary {
        let mut n = node("IOPCIDevice", kids);
        for (name, val) in [
            ("vendor-id", 0x12d8u32),
            ("device-id", 0xc008),
            ("class-code", class),
        ] {
            n.insert(name.into(), Value::Data(val.to_le_bytes().into()));
        }
        n
    }
    fn nvme(name: Option<&str>) -> Value {
        let mut c = node("AppleNVMeController", vec![]);
        c.insert(
            "IOObjectInheritance".into(),
            Value::Array(vec!["IONVMeController".into()]),
        );
        if let Some(name) = name {
            c.insert("Model Number".into(), Value::Data(name.as_bytes().into()));
        }
        Value::Dictionary(pci(0x010802, vec![Value::Dictionary(c)]))
    }
    fn board(ports: &[u32], card: Vec<Value>) -> Dictionary {
        let mut kids = Vec::new();
        for &num in ports {
            let mut p = pci(
                0x060400,
                vec![wrap(if num == 1 {
                    card.clone()
                } else {
                    vec![nvme(Some("Unrelated disk"))]
                })],
            );
            let (flags, link) = if num == 1 {
                (0x162u32, 0x0138_0013)
            } else {
                (0x62, num << 24 | 0x13)
            };
            p.insert(FLAGS.into(), Value::Integer(flags.into()));
            p.insert(LINK.into(), Value::Integer(link.into()));
            p.insert(SLOT.into(), Value::Integer(0x88943u32.into()));
            kids.push(Value::Dictionary(p));
        }
        let mut n = pci(0x060400, vec![wrap(kids)]);
        n.insert("IORegistryEntryID".into(), Value::Integer(0x1234u64.into()));
        n.insert(FLAGS.into(), Value::Integer(0x52u32.into()));
        n.insert(LINK.into(), Value::Integer(0x0004_0013u32.into()));
        n
    }
    fn scan_board(n: Dictionary) -> Result<Vec<Adapter>, String> {
        scan_plist(&Value::Array(vec![Value::Dictionary(n)]))
    }
    #[test]
    fn only_card_under_physical_port_one() {
        let found = scan_board(board(
            &[7, 5, 1, 4, 6],
            vec![nvme(Some(" CARD-A\0  ")), nvme(None)],
        ))
        .unwrap();
        assert_eq!(
            found,
            vec![Adapter {
                location: "IOService:registry-id:0x1234".into(),
                models: vec![Some("CARD-A".into()), None]
            }]
        );
        assert!(scan_board(board(&[1, 4, 5, 6, 7], vec![])).unwrap()[0]
            .models
            .is_empty());
    }
    #[test]
    fn topology_role_and_missing_capability() {
        for ports in [&[1, 4, 5, 6][..], &[1, 4, 5, 6, 6], &[1, 2, 3, 4, 5]] {
            assert!(scan_board(board(ports, vec![])).unwrap().is_empty());
        }
        let mut n = board(&[1, 4, 5, 6, 7], vec![]);
        n.insert(FLAGS.into(), Value::Integer(0x42u32.into()));
        assert!(scan_board(n).unwrap().is_empty());
        let mut n = board(&[1, 4, 5, 6, 7], vec![]);
        n.remove(LINK);
        assert!(scan_board(n).unwrap_err().contains(LINK));
    }
    #[test]
    fn storage_fallback_ignores_volumes_and_nested_pci() {
        let mut storage = node("IOBlockStorageDevice", vec![]);
        let mut properties = Dictionary::new();
        properties.insert(
            "Product Name".into(),
            Value::String("Namespace model".into()),
        );
        storage.insert(
            "Device Characteristics".into(),
            Value::Dictionary(properties),
        );
        let mut volume = node("IOMedia", vec![]);
        volume.insert("Model Number".into(), Value::String("Partition".into()));
        let endpoint = Value::Dictionary(pci(
            0x010802,
            vec![
                Value::Dictionary(volume),
                Value::Dictionary(storage),
                nvme(Some("Nested")),
            ],
        ));
        let found = scan_board(board(&[1, 4, 5, 6, 7], vec![endpoint])).unwrap();
        assert_eq!(found[0].models, vec![Some("Namespace model".into())]);
    }
}
