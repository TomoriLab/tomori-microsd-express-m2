use super::{Bus, MANAGED_CAPS, SENSOR_ERRORS};

/// Check the switch's EEPROM configuration and enable periodic thermal conversions.
/// The caller keeps the upstream link gated until all readbacks succeed.
pub fn configure(bus: &mut impl Bus) -> bool {
    if !matches!(bus.read(0, 0x308), Some(s) if s != u32::MAX && s & 16 != 0)
        || bus.read(0, 0x00) != Some(0xc008_12d8)
    {
        return false;
    }
    // P0 upstream; transparent bridges, six x1 ports, Gen3 x1 and managed hotplug.
    for (port, addr, mask, expected) in [
        (0, 0x504, 0x47, 0),
        (0, 0x4c8, 2, 0),
        (1, 0x4c8, 2, 0),
        (0, 0x508, 0xfc, 5 << 2),
        (0, 0x74, 0xff3c_0fff, 0x0004_0013),
        (1, 0x74, 0xff3c_0fff, 0x0138_0013),
        (0, 0x68, 0x01ff_00ff, 0x0052_0010),
        (1, 0x68, 0x01ff_00ff, 0x0162_0010),
    ] {
        if !matches!(bus.read(port, addr), Some(v) if v != u32::MAX && v & mask == expected) {
            return false;
        }
    }
    // The TCA9535 needs the 16-bit expander mode before the host sees the slot.
    let Some(config) = bus.read(0, 0x50c) else {
        return false;
    };
    if config == u32::MAX || config & 2 == 0 {
        return false;
    }
    let expander_config = config | (1 << 3);
    if config != expander_config
        && (!bus.write(0, 0x50c, expander_config) || bus.read(0, 0x50c) != Some(expander_config))
    {
        return false;
    }
    // The surprise-removal bit can be cleared dynamically in transparent mode.
    match bus.read(1, 0x7c) {
        Some(caps) if caps == MANAGED_CAPS => (),
        Some(caps) if caps == (MANAGED_CAPS | 32) => {
            if !bus.write(1, 0x7c, MANAGED_CAPS) {
                return false;
            }
        }
        _ => return false,
    }
    if bus.read(1, 0x7c) != Some(MANAGED_CAPS) {
        return false;
    }
    for addr in [0x5d8, 0x5dc, 0x5e0] {
        match bus.read(0, addr) {
            None | Some(u32::MAX) => return false,
            Some(v) if v & 7 == 1 => (),
            Some(_) => {
                if !bus.write(0, addr, 1) || !matches!(bus.read(0, addr), Some(v) if v & 7 == 1) {
                    return false;
                }
            }
        }
    }
    matches!(bus.read(0, 0x53c), Some(v) if v & SENSOR_ERRORS == 0)
}
