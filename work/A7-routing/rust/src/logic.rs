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

mod switch_setup;
pub use switch_setup::configure;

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
mod tests;
