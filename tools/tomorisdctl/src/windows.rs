//! Read-only PCI PnP topology and NVMe Identify Controller on Windows 10+.
use crate::Adapter;
use std::collections::HashMap;
use std::ffi::c_void;
use std::ptr::{null, null_mut};

#[repr(C)]
struct Guid(u32, u16, u16, [u8; 8]);
#[repr(C)]
struct PropKey(Guid, u32);

const DEVICE: Guid = Guid(
    0xa45c254e,
    0xdf1c,
    0x4efd,
    [0x80, 0x20, 0x67, 0xd1, 0x46, 0xa8, 0x50, 0xe0],
);
const PCI: Guid = Guid(
    0x3ab22e31,
    0x8264,
    0x4b4e,
    [0x9a, 0xf5, 0xa8, 0xd2, 0xd8, 0xe3, 0x3e, 0x62],
);
const DISK_INTERFACE: Guid = Guid(
    0x53f56307,
    0xb6bf,
    0x11d0,
    [0x94, 0xf2, 0, 0xa0, 0xc9, 0x1e, 0xfb, 0x8b],
);
const DISK_CLASS: &str = "{4d36e967-e325-11ce-bfc1-08002be10318}";
const BUFFER_SMALL: u32 = 0x1a;

#[link(name = "cfgmgr32")]
unsafe extern "system" {
    fn CM_Get_Device_ID_List_SizeW(n: *mut u32, filter: *const u16, flags: u32) -> u32;
    fn CM_Get_Device_ID_ListW(filter: *const u16, ids: *mut u16, n: u32, flags: u32) -> u32;
    fn CM_Locate_DevNodeW(node: *mut u32, instance: *mut u16, flags: u32) -> u32;
    fn CM_Get_Parent(parent: *mut u32, node: u32, flags: u32) -> u32;
    fn CM_Get_DevNode_PropertyW(
        node: u32,
        key: *const PropKey,
        ty: *mut u32,
        buf: *mut u8,
        n: *mut u32,
        flags: u32,
    ) -> u32;
    fn CM_Get_Device_Interface_List_SizeW(
        n: *mut u32,
        guid: *const Guid,
        instance: *const u16,
        flags: u32,
    ) -> u32;
    fn CM_Get_Device_Interface_ListW(
        guid: *const Guid,
        instance: *const u16,
        paths: *mut u16,
        n: u32,
        flags: u32,
    ) -> u32;
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn CreateFileW(
        path: *const u16,
        access: u32,
        share: u32,
        sa: *const c_void,
        disposition: u32,
        flags: u32,
        template: *mut c_void,
    ) -> *mut c_void;
    fn DeviceIoControl(
        handle: *mut c_void,
        code: u32,
        input: *const c_void,
        n: u32,
        output: *mut c_void,
        out_n: u32,
        actual: *mut u32,
        ov: *mut c_void,
    ) -> i32;
    fn CloseHandle(handle: *mut c_void) -> i32;
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(Some(0)).collect()
}

fn strings(raw: &[u16]) -> Vec<String> {
    raw.split(|v| *v == 0)
        .take_while(|s| !s.is_empty())
        .filter_map(|s| String::from_utf16(s).ok())
        .collect()
}

// Hot removal/addition may change the size between the two ConfigMgr calls.
fn list(
    mut size: impl FnMut(&mut u32) -> u32,
    mut read: impl FnMut(&mut [u16]) -> u32,
) -> Result<Vec<String>, String> {
    for _ in 0..4 {
        let mut n = 0;
        let rc = size(&mut n);
        if rc != 0 || n > 16 * 1024 * 1024 {
            return Err(format!(
                "Windows device list size failed ({rc:#x}, {n} units)"
            ));
        }
        let mut buf = vec![0; n.max(1) as usize];
        let rc = read(&mut buf);
        if rc == 0 {
            return Ok(strings(&buf));
        }
        if rc != BUFFER_SMALL {
            return Err(format!("Windows device list read failed ({rc:#x})"));
        }
    }
    Err("Windows device list changed during enumeration".into())
}

fn devices(filter: &str, flags: u32) -> Result<Vec<String>, String> {
    let w = wide(filter);
    list(
        |n| unsafe { CM_Get_Device_ID_List_SizeW(n, w.as_ptr(), flags) },
        |b| unsafe { CM_Get_Device_ID_ListW(w.as_ptr(), b.as_mut_ptr(), b.len() as u32, flags) },
    )
}
fn locate(instance: &str) -> Option<u32> {
    let mut w = wide(instance);
    let mut n = 0;
    (unsafe { CM_Locate_DevNodeW(&mut n, w.as_mut_ptr(), 0) } == 0).then_some(n)
}
fn parent(n: u32) -> Option<u32> {
    let mut p = 0;
    (unsafe { CM_Get_Parent(&mut p, n, 0) } == 0).then_some(p)
}
fn property(node: u32, key: PropKey, expected: u32) -> Option<Vec<u8>> {
    let mut ty = 0;
    let mut n = 0;
    if unsafe { CM_Get_DevNode_PropertyW(node, &key, &mut ty, null_mut(), &mut n, 0) }
        != BUFFER_SMALL
        || n > 1024 * 1024
        || n == 0
    {
        return None;
    }
    let mut b = vec![0; n as usize];
    if unsafe { CM_Get_DevNode_PropertyW(node, &key, &mut ty, b.as_mut_ptr(), &mut n, 0) } != 0
        || ty != expected
        || n as usize > b.len()
    {
        return None;
    }
    b.truncate(n as usize);
    Some(b)
}
fn pci_number(node: u32, pid: u32) -> Option<u32> {
    Some(u32::from_le_bytes(
        property(node, PropKey(PCI, pid), 7)?.try_into().ok()?,
    ))
}
fn dev_strings(node: u32, pid: u32) -> Vec<String> {
    let Some(b) = property(node, PropKey(DEVICE, pid), 0x2012) else {
        return vec![];
    };
    let (units, remainder) = b.as_chunks::<2>();
    if !remainder.is_empty() {
        return vec![];
    }
    let w: Vec<_> = units.iter().copied().map(u16::from_le_bytes).collect();
    strings(&w)
}

#[derive(Default, Clone)]
struct Node {
    parent: Option<u32>,
    switch: bool,
    bridge: bool,
    role: Option<u32>,
    gen: Option<u32>,
    width: Option<u32>,
    nvme: bool,
    location: Option<String>,
}

fn has_id(ids: &[String], token: &str) -> bool {
    ids.iter()
        .filter_map(|id| id.strip_prefix("PCI\\"))
        .any(|id| id.split('&').any(|item| item == token))
}
fn is_switch(id: &str) -> bool {
    let Some(fields) = id.strip_prefix("PCI\\").and_then(|s| s.split('\\').next()) else {
        return false;
    };
    let mut fields = fields.split('&');
    fields.next() == Some("VEN_12D8") && fields.next() == Some("DEV_C008")
}
fn pci_nodes() -> Result<HashMap<u32, Node>, String> {
    let mut nodes = HashMap::new();
    for instance in devices("PCI", 0x101)? {
        let Some(n) = locate(&instance) else {
            continue;
        };
        let ids: Vec<_> = dev_strings(n, 4)
            .into_iter()
            .map(|id| id.to_ascii_uppercase())
            .collect();
        let switch = is_switch(&instance.to_ascii_uppercase());
        let bridge = has_id(&ids, "CC_060400") || has_id(&ids, "CC_0604");
        let nvme = has_id(&ids, "CC_010802");
        let mut node = Node {
            parent: parent(n),
            switch,
            bridge,
            nvme,
            ..Default::default()
        };
        if switch && bridge {
            node.role = pci_number(n, 1);
            node.gen = pci_number(n, 11);
            node.width = pci_number(n, 12);
            node.location = dev_strings(n, 37).into_iter().next();
        }
        nodes.insert(n, node);
    }
    Ok(nodes)
}

fn is_port(n: &Node, role: u32) -> bool {
    n.switch && n.bridge && n.role == Some(role) && n.gen == Some(3) && n.width == Some(1)
}

// The bus exposes MaxLinkSpeed/Width and switch role, but not the PCIe Link
// Capabilities Port Number or Slot Capabilities register. Match the six-port
// Gen3 x1 layout; an identically configured third-party design is indistinguishable.
fn layouts(nodes: &HashMap<u32, Node>) -> Vec<(String, Vec<u32>)> {
    let mut out = Vec::new();
    for (&up, n) in nodes {
        if !is_port(n, 9) {
            continue;
        }
        let Some(location) = n.location.as_ref() else {
            continue;
        };
        let down: Vec<_> = nodes.iter().filter(|(_, n)| n.parent == Some(up)).collect();
        if down.len() != 5 || !down.iter().all(|(_, n)| is_port(n, 10)) {
            continue;
        }
        let consumers: Vec<_> = nodes
            .iter()
            .filter(|(_, n)| down.iter().any(|(id, _)| n.parent == Some(**id)))
            .collect();
        if consumers.len() > 1 || consumers.iter().any(|(_, n)| !n.nvme) {
            continue;
        }
        out.push((
            location.clone(),
            consumers.into_iter().map(|(&id, _)| id).collect(),
        ));
    }
    out.sort_by(|a, b| a.0.cmp(&b.0));
    out
}

// STORAGE_PROTOCOL_DATA_DESCRIPTOR, then NVME_IDENTIFY_CONTROLLER_DATA.MN.
fn model(data: &[u8]) -> Option<String> {
    let word = |i: usize| Some(u32::from_le_bytes(data.get(i..i + 4)?.try_into().ok()?));
    if word(0)? != 48 || word(4)? != 48 || word(8)? != 3 || word(12)? != 1 {
        return None;
    }
    let offset = word(24)? as usize;
    let len = word(28)? as usize;
    if offset < 40 || len < 4096 {
        return None;
    }
    let start = 8usize.checked_add(offset)?;
    let id = data.get(start..start.checked_add(len)?)?;
    let vid = u16::from_le_bytes([id[0], id[1]]);
    let namespaces = u32::from_le_bytes(id[516..520].try_into().ok()?);
    if matches!(vid, 0 | 0xffff) || namespaces == 0 {
        return None;
    }
    let mn = std::str::from_utf8(&id[24..64])
        .ok()?
        .trim_end_matches([' ', '\0']);
    if mn.trim().is_empty() || !mn.bytes().all(|b| (32..127).contains(&b)) {
        return None;
    }
    Some(mn.to_owned())
}
fn query_model(path: &str) -> Option<String> {
    let w = wide(path);
    let h = unsafe { CreateFileW(w.as_ptr(), 0, 3, null(), 3, 0, null_mut()) };
    if h as isize == -1 {
        return None;
    }
    let mut b = [0u8; 4144];
    // StorageAdapterProtocolSpecificProperty, standard query; NVMe Identify,
    // CNS=1 (controller), descriptor offset 40, complete 4096-byte response.
    for (i, v) in [49u32, 0, 3, 1, 1, 0, 40, 4096].iter().enumerate() {
        b[4 * i..4 * i + 4].copy_from_slice(&v.to_le_bytes());
    }
    let mut actual = 0;
    let n = b.len() as u32;
    let buf = b.as_mut_ptr().cast();
    let ok = unsafe { DeviceIoControl(h, 0x002d1400, buf, n, buf, n, &mut actual, null_mut()) };
    unsafe {
        CloseHandle(h);
    }
    if ok == 0 {
        return None;
    }
    model(b.get(..actual as usize)?)
}

fn nearest_pci(
    mut node: u32,
    nodes: &HashMap<u32, Node>,
    mut get_parent: impl FnMut(u32) -> Option<u32>,
) -> Option<u32> {
    // Stop at the first PCI devnode to avoid borrowing a drive from another
    // controller or from a non-NVMe branch of this switch.
    for _ in 0..64 {
        node = get_parent(node)?;
        if nodes.contains_key(&node) {
            return Some(node);
        }
    }
    None
}
fn disk_models(nodes: &HashMap<u32, Node>, wanted: &[u32]) -> Result<HashMap<u32, String>, String> {
    let mut found = HashMap::new();
    if wanted.is_empty() {
        return Ok(found);
    }
    for instance in devices(DISK_CLASS, 0x300)? {
        let Some(ctrl) = locate(&instance).and_then(|n| nearest_pci(n, nodes, parent)) else {
            continue;
        };
        if !wanted.contains(&ctrl) || found.contains_key(&ctrl) {
            continue;
        }
        let w = wide(&instance);
        let paths = list(
            |n| unsafe { CM_Get_Device_Interface_List_SizeW(n, &DISK_INTERFACE, w.as_ptr(), 0) },
            |b| unsafe {
                CM_Get_Device_Interface_ListW(
                    &DISK_INTERFACE,
                    w.as_ptr(),
                    b.as_mut_ptr(),
                    b.len() as u32,
                    0,
                )
            },
        );
        if let Some(m) = paths
            .unwrap_or_default()
            .iter()
            .find_map(|p| query_model(p))
        {
            found.insert(ctrl, m);
        }
    }
    Ok(found)
}
pub(crate) fn scan() -> Result<Vec<Adapter>, String> {
    let nodes = pci_nodes()?;
    let matched = layouts(&nodes);
    if nodes.values().any(|n| {
        n.switch
            && n.bridge
            && (n.role.is_none()
                || n.width.is_none()
                || n.gen.is_none()
                || (n.role == Some(9) && n.location.is_none()))
    }) {
        let message = "Windows did not expose the port role, link capability, or location for a 12D8:C008 bridge; its board layout could not be verified.";
        if matched.is_empty() {
            return Err(message.into());
        }
        eprintln!("{message}");
    }
    let wanted: Vec<_> = matched
        .iter()
        .flat_map(|(_, c)| c.iter().copied())
        .collect();
    let models = disk_models(&nodes, &wanted).unwrap_or_else(|err| {
        eprintln!("Cannot read Windows disk interfaces: {err}");
        HashMap::new()
    });
    Ok(matched
        .into_iter()
        .map(|(location, controllers)| Adapter {
            location,
            models: controllers.iter().map(|c| models.get(c).cloned()).collect(),
        })
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn port(p: Option<u32>, role: u32) -> Node {
        Node {
            parent: p,
            switch: true,
            bridge: true,
            role: Some(role),
            gen: Some(3),
            width: Some(1),
            location: Some("PCIROOT(0)#PCI(0100)".to_string()),
            ..Node::default()
        }
    }
    fn fixture() -> HashMap<u32, Node> {
        let mut nodes = HashMap::from([(12, port(None, 9))]);
        for child in 21..26 {
            nodes.insert(child, port(Some(12), 10));
        }
        nodes
    }
    fn endpoint(p: u32) -> Node {
        Node {
            parent: Some(p),
            nvme: true,
            ..Default::default()
        }
    }
    #[test]
    fn six_ports_empty_and_scoped_direct_card() {
        let mut n = fixture();
        n.insert(900, endpoint(901));
        assert!(layouts(&n)[0].1.is_empty());
        n.insert(70, endpoint(21));
        assert_eq!(layouts(&n)[0].1, [70]);
        n.insert(71, endpoint(22));
        assert!(layouts(&n).is_empty());
    }
    #[test]
    fn incompletely_observed_or_other_switch_is_not_a_match() {
        for (idx, attr) in [
            (12, 0),
            (21, 0),
            (25, 1),
            (21, 2),
            (23, 3),
            (25, 4),
            (24, 5),
        ] {
            let mut n = fixture();
            let p = n.get_mut(&idx).unwrap();
            match attr {
                0 => p.width = Some(2),
                1 => p.gen = None,
                2 => p.role = Some(8),
                3 => p.switch = false,
                4 => p.bridge = false,
                _ => p.parent = None,
            };
            assert!(layouts(&n).is_empty());
        }
        let mut n = fixture();
        n.insert(
            99,
            Node {
                parent: Some(21),
                ..Node::default()
            },
        );
        assert!(layouts(&n).is_empty());
    }
    #[test]
    fn exact_device_and_class_fields() {
        assert!(is_switch("PCI\\VEN_12D8&DEV_C008&SUBSYS_12345678\\2"));
        assert!(!is_switch("PCI\\VEN_12D8&DEV_C0081\\2"));
        assert!(!is_switch("USB\\VEN_12D8&DEV_C008\\2"));
        assert!(has_id(&["PCI\\VEN_1234&CC_010802".into()], "CC_010802"));
        assert!(!has_id(&["PCI\\CC_010801".into()], "CC_010802"));
    }
    #[test]
    fn selects_nearest_controller_and_bounds_cycles() {
        let mut n = fixture();
        n.insert(70, endpoint(21));
        let p = HashMap::from([(98, 97), (97, 70), (70, 21), (94, 93), (93, 94), (92, 23)]);
        assert_eq!(nearest_pci(98, &n, |i| p.get(&i).copied()), Some(70));
        assert_eq!(nearest_pci(92, &n, |i| p.get(&i).copied()), Some(23));
        assert_eq!(nearest_pci(94, &n, |i| p.get(&i).copied()), None);
    }
    #[test]
    fn decodes_only_complete_nvme_identify_model() {
        let mut bytes = [0u8; 4144];
        for (i, v) in [48u32, 48, 3, 1, 1, 0, 40, 4096].iter().enumerate() {
            bytes[4 * i..4 * i + 4].copy_from_slice(&v.to_le_bytes());
        }
        bytes[48..50].copy_from_slice(&0x1234u16.to_le_bytes());
        bytes[48 + 516..48 + 520].copy_from_slice(&1u32.to_le_bytes());
        bytes[48 + 24..48 + 64].fill(b' ');
        bytes[48 + 24..48 + 33].copy_from_slice(b"Test SD E");
        assert_eq!(model(&bytes).as_deref(), Some("Test SD E"));
        assert!(model(&bytes[..4095]).is_none());
        bytes[48 + 516] = 0;
        assert!(model(&bytes).is_none());
        bytes[48 + 516] = 1;
        bytes[48 + 27] = 0;
        assert!(model(&bytes).is_none());
        bytes[27] = 0xff;
        assert!(model(&bytes).is_none());
    }
    // Read-only opt-in diagnostic for a development machine even if an A7
    // is absent. Prints only counts; never identifies unrelated storage in scan().
    #[test]
    #[ignore]
    fn live_host_diagnostic() {
        let n = pci_nodes().unwrap();
        let ids: Vec<_> = n
            .iter()
            .filter(|(_, n)| n.nvme)
            .map(|(&id, _)| id)
            .collect();
        let models = disk_models(&n, &ids).unwrap();
        let capabilities = n
            .keys()
            .filter(|&&id| {
                pci_number(id, 1).is_some()
                    && pci_number(id, 11).is_some()
                    && pci_number(id, 12).is_some()
            })
            .count();
        println!("PCI nodes publishing type and both maximum link properties: {capabilities}");
        println!("present PCI nodes {}, PCI NVMe controllers {}, linked controllers returning Identify Model {}, A7 layout matches {}",n.len(),ids.len(),models.len(),scan().unwrap().len());
    }
}
