//! ATtiny1616 control logic for the A7 switch and managed card slot.

pub trait Bus {
    fn read(&mut self, port: u8, addr: u16) -> Option<u32>;
    fn write(&mut self, port: u8, addr: u16, value: u32) -> bool;
}

const SLOT_POWER_OFF: u32 = 1 << 10;
const SLOT_FAULT: u32 = 1 << 17;
const SLOT_PRESENT: u32 = 1 << 22;
const SENSOR_ERRORS: u32 = 0xbf00_0000;
const MANAGED_CAPS: u32 = (1 << 19) | (1 << 15) | (18 << 7) | 0x43;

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
        (0, 0x50c, 0x0a, 0x0a),
        (0, 0x68, 0x01ff_00ff, 0x0052_0010),
        (1, 0x68, 0x01ff_00ff, 0x0162_0010),
    ] {
        if !matches!(bus.read(port, addr), Some(v) if v != u32::MAX && v & mask == expected) {
            return false;
        }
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

#[derive(Default, Clone, Copy)]
pub struct EjectInputs {
    pub present: bool,
    pub fault: bool,
    pub on: bool,
    pub rails_good: bool,
    pub pressed: bool,
    pub reset_asserted: bool,
    pub clock_disabled: bool,
    pub low18: bool,
    pub low33: bool,
}

#[derive(Default)]
pub struct EjectState {
    pending_age: u16,
    press_samples: u8,
    release_samples: u8,
    discharge_samples: u8,
    button_released: bool,
    press_started_on: bool,
    pub pending: bool,
    pub approved: bool,
    pub attention: bool,
    pub discharged18: bool,
    saw_reset_asserted: bool,
    saw_clock_disabled: bool,
}

impl EjectState {
    fn debounce(&mut self, i: EjectInputs) {
        if !i.pressed {
            self.release_samples = (self.release_samples + 1).min(4);
            if self.release_samples == 4 {
                self.button_released = true;
                self.attention = false;
            }
            self.press_samples = 0;
            return;
        }
        self.release_samples = 0;
        if self.button_released && ((i.on && i.rails_good) || (!i.on && i.low18 && i.low33)) {
            if self.press_samples == 0 {
                self.press_started_on = i.on;
            }
            if self.press_started_on == i.on {
                self.press_samples += 1;
                if self.press_samples == 4 {
                    self.attention = true;
                    self.button_released = false;
                    self.pending = i.on && !self.pending;
                    self.approved = false;
                    self.pending_age = 0;
                }
                return;
            }
        }
        // A press spanning insertion or a power transition cannot request removal.
        self.button_released = false;
        self.press_samples = 0;
    }

    pub fn poll(&mut self, i: EjectInputs) -> bool {
        if !i.present || i.fault {
            *self = Self::default();
            return false;
        }
        self.debounce(i);
        if i.on {
            self.approved = false;
            if self.pending {
                if i.rails_good {
                    self.pending_age += 1;
                }
                if !i.rails_good || self.pending_age >= 6000 {
                    self.pending = false;
                }
            }
        } else if self.pending {
            self.approved = true;
            self.pending = false;
            self.discharged18 = false;
            self.saw_reset_asserted = false;
            self.saw_clock_disabled = false;
        }
        let guards_low = i.reset_asserted && i.clock_disabled;
        if self.approved {
            // Require an earlier sample with 1.8 V low before accepting 3.3 V low.
            if (self.saw_reset_asserted && !i.reset_asserted)
                || (self.saw_clock_disabled && !i.clock_disabled)
                || (i.clock_disabled && !i.reset_asserted)
                || (i.low33 && !self.discharged18)
                || (i.low18 && !guards_low)
                || (self.discharged18 && !i.low18)
                || (self.discharge_samples != 0 && !i.low33)
            {
                self.approved = false;
            }
            self.discharged18 = i.low18;
            self.saw_reset_asserted |= i.reset_asserted;
            self.saw_clock_disabled |= i.clock_disabled;
        }
        if self.approved && guards_low && i.low18 && i.low33 {
            self.discharge_samples = (self.discharge_samples + 1).min(8);
        } else {
            self.discharge_samples = 0;
        }
        self.discharge_samples == 8
    }
}

/// 10-bit ADC, 2.5 V reference and 1:1 dividers. Code 8 is about 39 mV at the rail.
pub fn rail_discharged(code: u16) -> bool {
    code < 8
}

pub trait LedIo: Bus {
    fn adc(&mut self, channel: u8) -> u16;
    fn led_on(&self) -> bool;
    fn guards_low_and_host_ready(&self) -> bool;
}

pub fn confirm_led(io: &mut impl LedIo, eject: &mut EjectState, mut safe: bool) -> bool {
    if safe && !io.led_on() {
        let expected = SLOT_POWER_OFF | SLOT_PRESENT;
        safe = matches!(io.read(1, 0x80), Some(v) if v & (expected | SLOT_FAULT) == expected)
            && rail_discharged(io.adc(4))
            && rail_discharged(io.adc(5));
    }
    safe = safe && io.guards_low_and_host_ready();
    if !safe && eject.discharge_samples == 8 {
        *eject = EjectState::default();
    }
    safe
}

#[derive(Default)]
pub struct LinkThermal {
    hot: u8,
    cool: u8,
    previous: u8,
    pending: Option<SpeedChange>,
    inhibited: u8,
}

#[derive(Clone, Copy)]
struct SpeedChange {
    from: u8,
    to: u8,
    target_writes: u8,
    retrains: u8,
    delay: u8,
    acknowledged: bool,
    verified: bool,
}

const SETTLE_POLLS: u8 = 8;
const MAX_ATTEMPTS: u8 = 2;

impl SpeedChange {
    fn new(from: u8, to: u8) -> Self {
        Self {
            from,
            to,
            target_writes: 0,
            retrains: 0,
            delay: 0,
            acknowledged: false,
            verified: false,
        }
    }
}

fn active_link(bus: &mut impl Bus) -> Option<u32> {
    bus.read(1, 0x78)
        .filter(|v| *v != u32::MAX && v & (1 << 29) != 0 && v & ((1 << 27) | 0x10) == 0)
}

fn link_control2(bus: &mut impl Bus) -> Option<u32> {
    bus.read(1, 0x98).filter(|&v| v != u32::MAX)
}

// The upper halves of these registers contain status, including W1C bits.
fn target_value(control: u32, speed: u8) -> u32 {
    (control & 0xfff0) | u32::from(speed)
}

impl LinkThermal {
    fn advance(&mut self, bus: &mut impl Bus, speed: u8, change: &mut SpeedChange) -> bool {
        let Some(ctl) = link_control2(bus) else {
            return false;
        };
        let target = (ctl & 15) as u8;
        // A completed write followed by a different target may be host policy.
        // Never reclaim that target or assert a retrain on the host's behalf.
        if ctl & 0x10 != 0
            || (target != change.from && target != change.to)
            || (target == change.from && (change.acknowledged || change.verified))
            || (target == change.to && change.target_writes == 0)
        {
            self.previous = 0;
            self.inhibited = change.to;
            return true;
        }

        if target == change.from {
            // A missing ACK may precede or follow an applied write. Only retry
            // after observing the old setting and allowing the link to settle.
            if change.delay != 0 {
                change.delay -= 1;
                return false;
            }
            if change.target_writes == MAX_ATTEMPTS {
                self.inhibited = change.to;
                return true;
            }
            if (change.to == 2 && self.hot != 2) || (change.to == 3 && self.cool != 32) {
                return true;
            }
            change.target_writes += 1;
            let value = target_value(ctl, change.to);
            change.acknowledged = bus.write(1, 0x98, value);
            change.delay = SETTLE_POLLS;
            if !matches!(link_control2(bus), Some(v) if v & 0xffff == value) {
                return false;
            }
        }

        if !change.verified {
            change.verified = true;
            change.delay = 0;
            self.previous = if change.to == 2 { change.from } else { 0 };
        }
        if speed == change.to {
            return true;
        }
        if speed != change.from {
            // The negotiated link is already at a different operating point.
            // In particular, thermal throttling must never retrain Gen1 up to Gen2.
            self.inhibited = change.to;
            return true;
        }
        if change.delay != 0 {
            change.delay -= 1;
            return false;
        }
        if change.retrains == MAX_ATTEMPTS {
            self.inhibited = change.to;
            return true;
        }
        // Do not retrain following a qualified reversal of thermal demand.
        if (change.to == 2 && self.cool == 32) || (change.to == 3 && self.hot == 2) {
            return true;
        }
        let Some(link) = active_link(bus) else {
            return false;
        };
        if ((link >> 16) & 15) as u8 != change.from {
            return false;
        }
        let Some(latest) = link_control2(bus) else {
            return false;
        };
        if latest & 0x1f != u32::from(change.to) {
            self.previous = 0;
            self.inhibited = change.to;
            return true;
        }
        change.retrains += 1;
        change.delay = SETTLE_POLLS;
        // Loss of the ACK does not establish that the retrain was rejected.
        // Observe speed/target first, then permit at most one spaced retry.
        bus.write(1, 0x78, (link & 0xffff) | 0x20);
        false
    }

    pub fn poll(&mut self, bus: &mut impl Bus) {
        let sample = bus
            .read(0, 0x53c)
            .filter(|v| v & SENSOR_ERRORS == 0)
            .and_then(|sensor| active_link(bus).map(|link| (sensor, link)));
        let Some((sensor, link)) = sample else {
            self.hot = 0;
            self.cool = 0;
            return;
        };
        let speed = ((link >> 16) & 15) as u8;
        if sensor & 7 != 0 {
            self.cool = 0;
            self.hot = (self.hot + 1).min(2);
            if self.hot == 2 && self.inhibited == 3 {
                self.inhibited = 0;
            }
        } else {
            self.hot = 0;
            self.cool = (self.cool + 1).min(32);
            if self.cool == 32 && self.inhibited == 2 {
                self.inhibited = 0;
            }
        }
        let change = if let Some(change) = self.pending {
            change
        } else if self.hot == 2 && self.previous == 0 && self.inhibited != 2 && speed == 3 {
            SpeedChange::new(3, 2)
        } else if self.cool == 32
            && self.previous == 3
            && self.inhibited != 3
            && (speed == 2 || speed == 3)
        {
            // If the link never left Gen3, restore just the owned target.
            SpeedChange::new(2, 3)
        } else {
            return;
        };
        let mut change = change;
        let done = self.advance(bus, speed, &mut change);
        self.pending = if done { None } else { Some(change) };
    }

    /// Called by the application only for an empty, discharged slot.
    pub fn empty_slot(&mut self, bus: &mut impl Bus) {
        let may_have_installed_gen2 = self.previous == 3
            || matches!(self.pending, Some(c) if c.to == 2 && c.target_writes != 0);
        if may_have_installed_gen2 {
            let Some(ctl) = link_control2(bus) else {
                return;
            };
            if ctl & 0x1f == 2 {
                let mask = SLOT_PRESENT | SLOT_POWER_OFF;
                if !matches!(bus.read(1, 0x80), Some(v) if v & mask == SLOT_POWER_OFF) {
                    return;
                }
                let value = target_value(ctl, 3);
                if !bus.write(1, 0x98, value)
                    || !matches!(link_control2(bus), Some(v) if v & 0xffff == value)
                {
                    return;
                }
            }
        }
        *self = Self::default();
    }
}

#[cfg(test)]
mod tests {
    extern crate std;
    use self::std::vec::Vec;
    use super::*;

    struct TestBus {
        registers: [[u32; 0x5e4 / 4]; 2],
        calls: usize,
        fail_at: usize,
        ignore_writes: bool,
        writes: Vec<(u8, u16, u32)>,
        rail: [u16; 2],
        led_on: bool,
        guards: bool,
    }

    impl TestBus {
        fn new() -> Self {
            Self {
                registers: [[0; 0x5e4 / 4]; 2],
                calls: 0,
                fail_at: 0,
                ignore_writes: false,
                writes: Vec::new(),
                rail: [7; 2],
                led_on: false,
                guards: true,
            }
        }

        fn get(&mut self, port: u8, addr: u16) -> &mut u32 {
            &mut self.registers[usize::from(port)][usize::from(addr / 4)]
        }

        fn configured() -> Self {
            let mut b = Self::new();
            for (port, addr, value) in [
                (0, 0, 0xc008_12d8),
                (0, 0x308, 16),
                (0, 0x508, 20),
                (0, 0x74, 0x0004_0013),
                (1, 0x74, 0x0138_0013),
                (0, 0x50c, 10),
                (0, 0x68, 0x0052_a410),
                (1, 0x68, 0x0162_a410),
                (1, 0x7c, MANAGED_CAPS | 32),
            ] {
                *b.get(port, addr) = value;
            }
            b
        }

        fn thermal() -> Self {
            let mut b = Self::new();
            *b.get(0, 0x53c) = 1;
            *b.get(1, 0x78) = (1 << 29) | (3 << 16);
            *b.get(1, 0x98) = 0xf000_0003;
            b
        }
    }

    impl Bus for TestBus {
        fn read(&mut self, port: u8, addr: u16) -> Option<u32> {
            self.calls += 1;
            (self.calls != self.fail_at).then(|| *self.get(port, addr))
        }

        fn write(&mut self, port: u8, addr: u16, value: u32) -> bool {
            self.calls += 1;
            if self.calls == self.fail_at {
                return false;
            }
            self.writes.push((port, addr, value));
            if !self.ignore_writes {
                if addr == 0x78 {
                    let old = *self.get(port, addr);
                    *self.get(port, addr) = (old & 0xffff_0000) | (value & !0x20);
                } else {
                    *self.get(port, addr) = value;
                }
            }
            true
        }
    }

    impl LedIo for TestBus {
        fn adc(&mut self, channel: u8) -> u16 {
            self.rail[usize::from(channel - 4)]
        }
        fn led_on(&self) -> bool {
            self.led_on
        }
        fn guards_low_and_host_ready(&self) -> bool {
            self.guards
        }
    }

    #[test]
    fn configure_checks_each_transaction_and_write_readback() {
        let mut good = TestBus::configured();
        assert!(configure(&mut good));
        assert_eq!(
            good.writes,
            [
                (1, 0x7c, MANAGED_CAPS),
                (0, 0x5d8, 1),
                (0, 0x5dc, 1),
                (0, 0x5e0, 1)
            ]
        );
        for fail_at in 1..=good.calls {
            let mut bus = TestBus::configured();
            bus.fail_at = fail_at;
            assert!(!configure(&mut bus), "transaction {fail_at}");
        }
        good.writes.clear();
        assert!(configure(&mut good));
        assert!(good.writes.is_empty());
        let mut bad = TestBus::configured();
        bad.ignore_writes = true;
        assert!(!configure(&mut bad));
        for (port, addr, flip) in [
            (0, 0, 1),
            (0, 0x308, 16),
            (0, 0x504, 1),
            (0, 0x504, 64),
            (0, 0x4c8, 2),
            (1, 0x4c8, 2),
            (0, 0x508, 4),
            (0, 0x74, 0x10),
            (1, 0x74, 1 << 21),
            (0, 0x50c, 8),
            (0, 0x68, 1 << 24),
            (1, 0x68, 1 << 24),
            (1, 0x7c, 2),
            (0, 0x53c, 1 << 31),
        ] {
            let mut bad = TestBus::configured();
            *bad.get(port, addr) ^= flip;
            assert!(!configure(&mut bad), "P{port} {addr:#06x}");
        }
    }

    fn powered() -> EjectInputs {
        EjectInputs {
            present: true,
            on: true,
            rails_good: true,
            ..Default::default()
        }
    }
    fn off() -> EjectInputs {
        EjectInputs {
            present: true,
            ..Default::default()
        }
    }
    fn one_rail_low() -> EjectInputs {
        EjectInputs {
            reset_asserted: true,
            clock_disabled: true,
            low18: true,
            ..off()
        }
    }
    fn both_low() -> EjectInputs {
        EjectInputs {
            low33: true,
            ..one_rail_low()
        }
    }
    fn request(s: &mut EjectState) {
        for _ in 0..4 {
            assert!(!s.poll(powered()));
        }
        for _ in 0..4 {
            assert!(!s.poll(EjectInputs {
                pressed: true,
                ..powered()
            }));
        }
        assert!(s.pending && s.attention && !s.approved);
    }
    fn assert_stays_off(s: &mut EjectState) {
        for _ in 0..10 {
            assert!(!s.poll(both_low()));
        }
    }

    #[test]
    fn host_off_and_ordered_discharge_gate_eight_stable_samples() {
        let mut s = EjectState::default();
        assert_stays_off(&mut s);
        request(&mut s);
        assert!(!s.poll(off()));
        assert!(s.approved);
        assert!(!s.poll(EjectInputs {
            reset_asserted: true,
            ..off()
        }));
        assert!(!s.poll(one_rail_low()));
        for _ in 0..7 {
            assert!(!s.poll(both_low()));
        }
        assert!(s.poll(both_low()));
        assert!(s.poll(both_low()));
        assert!(!s.poll(one_rail_low()));
        assert_stays_off(&mut s);
    }

    #[test]
    fn unordered_or_rebounded_signals_invalidate_the_host_approval() {
        let reset = EjectInputs {
            reset_asserted: true,
            ..off()
        };
        let gated = EjectInputs {
            clock_disabled: true,
            ..reset
        };
        for (first, next) in [
            (off(), both_low()),
            (
                off(),
                EjectInputs {
                    clock_disabled: true,
                    ..off()
                },
            ),
            (reset, off()),
            (gated, reset),
            (one_rail_low(), gated),
            (
                off(),
                EjectInputs {
                    low18: true,
                    ..off()
                },
            ),
            (
                one_rail_low(),
                EjectInputs {
                    fault: true,
                    ..one_rail_low()
                },
            ),
            (
                one_rail_low(),
                EjectInputs {
                    present: false,
                    ..one_rail_low()
                },
            ),
            (one_rail_low(), powered()),
        ] {
            let mut s = EjectState::default();
            request(&mut s);
            assert!(!s.poll(first));
            assert!(!s.poll(next));
            assert_stays_off(&mut s);
        }
    }

    #[test]
    fn held_insertion_button_bounce_timeout_and_power_failure() {
        let mut s = EjectState::default();
        for _ in 0..4 {
            s.poll(both_low());
        }
        for _ in 0..3 {
            s.poll(EjectInputs {
                pressed: true,
                ..both_low()
            });
        }
        for _ in 0..5 {
            s.poll(EjectInputs {
                pressed: true,
                ..powered()
            });
        }
        assert!(!s.attention && !s.pending);
        request(&mut s);
        for _ in 0..3 {
            s.poll(powered());
        }
        for _ in 0..5 {
            s.poll(EjectInputs {
                pressed: true,
                ..powered()
            });
        }
        assert!(s.attention && s.pending);
        s.poll(EjectInputs {
            rails_good: false,
            ..powered()
        });
        assert!(!s.pending);
        assert_stays_off(&mut s);
        request(&mut s);
        for _ in 0..5998 {
            s.poll(powered());
        }
        assert!(s.pending);
        s.poll(powered());
        assert!(!s.pending);
        assert_stays_off(&mut s);
        request(&mut s);
        for _ in 0..4 {
            s.poll(powered());
        }
        for _ in 0..4 {
            s.poll(EjectInputs {
                pressed: true,
                ..powered()
            });
        }
        assert!(!s.pending);
        assert_stays_off(&mut s);
    }

    #[test]
    fn final_led_validation_covers_all_combinations_of_sensor_and_host_failures() {
        for code in 0..1024 {
            assert_eq!(rail_discharged(code), code <= 7);
        }
        for faults in 0..128 {
            let mut s = EjectState {
                approved: true,
                discharge_samples: 8,
                ..Default::default()
            };
            let mut b = TestBus::new();
            *b.get(1, 0x80) = if faults & 2 == 0 { SLOT_POWER_OFF } else { 0 }
                | if faults & 4 == 0 { SLOT_PRESENT } else { 0 }
                | if faults & 8 == 0 { 0 } else { SLOT_FAULT };
            b.fail_at = faults & 1;
            b.rail = [
                if faults & 16 == 0 { 7 } else { 8 },
                if faults & 32 == 0 { 7 } else { 8 },
            ];
            b.guards = faults & 64 == 0;
            assert_eq!(confirm_led(&mut b, &mut s, true), faults == 0, "{faults}");
            assert_eq!(s.approved, faults == 0);
        }
    }

    #[test]
    fn a_transient_bus_failure_does_not_disable_thermal_control_for_the_card() {
        for at in 1..=10 {
            let mut s = LinkThermal::default();
            let mut b = TestBus::thermal();
            b.fail_at = at;
            for _ in 0..24 {
                s.poll(&mut b);
                if b.writes.iter().any(|&(_, addr, _)| addr == 0x78) {
                    *b.get(1, 0x78) = (1 << 29) | (2 << 16);
                }
            }
            assert_eq!(*b.get(1, 0x98) & 15, 2, "fault at access {at}");
            assert_eq!((*b.get(1, 0x78) >> 16) & 15, 2, "fault at access {at}");
        }
    }

    #[test]
    fn ambiguous_ack_and_host_override_during_retrain_recovery() {
        struct LostAck {
            bus: TestBus,
            addr: u16,
            injected: bool,
        }
        impl Bus for LostAck {
            fn read(&mut self, p: u8, a: u16) -> Option<u32> {
                self.bus.read(p, a)
            }
            fn write(&mut self, p: u8, a: u16, v: u32) -> bool {
                let ok = self.bus.write(p, a, v);
                if a == self.addr && !self.injected {
                    self.injected = true;
                    false
                } else {
                    ok
                }
            }
        }
        for addr in [0x98, 0x78] {
            let mut b = LostAck {
                bus: TestBus::thermal(),
                addr,
                injected: false,
            };
            let mut s = LinkThermal::default();
            s.poll(&mut b);
            s.poll(&mut b);
            assert!(b.injected);
            *b.bus.get(1, 0x78) = (1 << 29) | (2 << 16);
            for _ in 0..40 {
                s.poll(&mut b);
            }
            assert_eq!(b.bus.writes, [(1, 0x98, 2), (1, 0x78, 0x20)]);
        }
        for policy in [1, 3, 0x12] {
            let mut b = TestBus::thermal();
            let mut s = LinkThermal::default();
            s.poll(&mut b);
            s.poll(&mut b);
            *b.get(1, 0x98) = policy;
            for _ in 0..100 {
                s.poll(&mut b);
            }
            *b.get(0, 0x53c) = 0;
            for _ in 0..40 {
                s.poll(&mut b);
            }
            *b.get(1, 0x80) = SLOT_POWER_OFF;
            s.empty_slot(&mut b);
            assert_eq!(*b.get(1, 0x98), policy);
            assert_eq!(b.writes.len(), 2);
        }
    }

    #[test]
    fn cool_restore_recovers_from_a_transient_at_every_access() {
        for fault in 1..=8 {
            let mut b = TestBus::thermal();
            let mut s = LinkThermal::default();
            s.poll(&mut b);
            s.poll(&mut b);
            *b.get(1, 0x78) = (1 << 29) | (2 << 16);
            s.poll(&mut b);
            *b.get(0, 0x53c) = 0;
            for _ in 0..31 {
                s.poll(&mut b);
            }
            b.fail_at = b.calls + fault;
            for _ in 0..80 {
                s.poll(&mut b);
                if b.writes
                    .iter()
                    .filter(|&&(_, addr, _)| addr == 0x78)
                    .count()
                    == 2
                {
                    *b.get(1, 0x78) = (1 << 29) | (3 << 16);
                }
            }
            assert_eq!(*b.get(1, 0x98) & 15, 3, "restore fault at {fault}");
            assert_eq!((*b.get(1, 0x78) >> 16) & 15, 3, "restore fault at {fault}");
            assert_eq!(s.previous, 0);
        }
    }

    #[test]
    fn thermal_downgrade_and_restoration_only_write_link_controls() {
        let mut s = LinkThermal::default();
        let mut bus = TestBus::thermal();
        s.poll(&mut bus);
        assert!(bus.writes.is_empty());
        s.poll(&mut bus);
        assert_eq!(bus.writes, [(1, 0x98, 2), (1, 0x78, 0x20)]);
        *bus.get(1, 0x78) = (1 << 29) | (2 << 16);
        s.poll(&mut bus);
        assert!(s.pending.is_none());
        *bus.get(0, 0x53c) = 0;
        for _ in 0..31 {
            s.poll(&mut bus);
        }
        assert_eq!(bus.writes.len(), 2);
        s.poll(&mut bus);
        assert_eq!(bus.writes[2..], [(1, 0x98, 3), (1, 0x78, 0x20)]);
        *bus.get(1, 0x78) = (1 << 29) | (3 << 16);
        s.poll(&mut bus);
        assert!(s.pending.is_none());
        assert_eq!(s.inhibited, 0);
    }

    #[test]
    fn unresponsive_link_is_rate_limited_and_empty_restore_requires_off_absent_slot() {
        let mut s = LinkThermal::default();
        let mut b = TestBus::thermal();
        for _ in 0..42 {
            s.poll(&mut b);
        }
        assert_eq!(s.inhibited, 2);
        let writes = b.writes.len();
        s.poll(&mut b);
        assert_eq!(b.writes.len(), writes);
        for slot in [SLOT_POWER_OFF | SLOT_PRESENT, SLOT_PRESENT, 0] {
            *b.get(1, 0x80) = slot;
            s.empty_slot(&mut b);
            assert_eq!(s.inhibited, 2);
            assert_eq!(b.writes.len(), 3);
        }
        *b.get(1, 0x80) = SLOT_POWER_OFF;
        s.empty_slot(&mut b);
        assert_eq!(s.inhibited, 0);
        assert_eq!(s.previous, 0);
        assert_eq!(b.writes[3..], [(1, 0x98, 3)]);
    }

    #[test]
    fn thermal_inactive_training_sensor_fault_and_mismatched_target() {
        for (addr, val) in [
            (0x78, 3 << 16),
            (0x78, (1 << 29) | (3 << 16) | (1 << 27)),
            (0x78, (1 << 29) | (3 << 16) | 0x10),
            (0x98, 1),
            (0x98, 0x13),
            (0x53c, 0x8000_0001),
        ] {
            let mut s = LinkThermal::default();
            let mut b = TestBus::thermal();
            *b.get(if addr == 0x53c { 0 } else { 1 }, addr) = val;
            for _ in 0..4 {
                s.poll(&mut b);
            }
            assert!(b.writes.is_empty());
        }
    }
}
