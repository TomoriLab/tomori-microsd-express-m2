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
            (0, 0x50c, 0x80e2),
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
            (0, 0x50c, 0x80ea),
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
        (0, 0x50c, 2),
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
