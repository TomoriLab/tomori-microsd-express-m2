#![no_std]
#![no_main]

mod board;
use board::Board;
use tomori_a7::logic::{
    configure, confirm_led, rail_discharged, Bus, EjectInputs, EjectState, LedIo, LinkThermal,
};

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // Force the indicator and upstream gate low while awaiting watchdog reset.
    Board.led(false);
    Board.link(false);
    loop {
        core::hint::spin_loop();
    }
}

#[no_mangle]
pub extern "C" fn main() -> ! {
    let mut board = Board::init();
    loop {
        unsafe { board::feed_watchdog() };
        board.link(false);
        board.led(false);
        board.good(false);
        board.fault(false);
        board.attention(false);
        if !board.host_ready() || !configure(&mut board) || !board.host_ready() {
            unsafe { board::delay_1ms() };
            continue;
        }
        board.link(true);
        service(&mut board);
    }
}

fn service(board: &mut Board) {
    let mut eject = EjectState::default();
    let mut thermal = LinkThermal::default();
    let mut thermal_tick = 0u8;
    let mut rail_wait = 0u16;
    while board.host_ready() {
        unsafe { board::feed_watchdog() };
        let slot = match board.read(1, 0x80) {
            Some(v) if v != u32::MAX => v,
            _ => {
                board.good(false);
                board.fault(true);
                board.attention(false);
                board.led(false);
                eject = EjectState::default();
                rail_wait = 0;
                continue;
            }
        };
        let on = slot & (1 << 10) == 0;
        let present = slot & (1 << 22) != 0;
        let monitors = board.monitors();
        let adc18 = board.adc(4);
        let adc33 = board.adc(5);
        let rails_good = (350..=387).contains(&adc18) && (642..=709).contains(&adc33);
        let powered = on && present;
        board.good(powered && rails_good);
        rail_wait = if powered && !rails_good {
            (rail_wait + 1).min(500)
        } else {
            0
        };
        board.fault(rail_wait == 500);
        let fault = slot & (1 << 17) != 0 || rail_wait == 500;
        let pressed = board.button();
        let low18 = rail_discharged(adc18);
        let low33 = rail_discharged(adc33);
        let safe = eject.poll(EjectInputs {
            on,
            present,
            rails_good,
            pressed,
            fault,
            low18,
            low33,
            reset_asserted: monitors & 1 == 0,
            clock_disabled: monitors & 2 == 0,
        });
        board.attention(eject.attention);
        let confirmed = confirm_led(board, &mut eject, safe);
        board.led(confirmed);
        if !on && !present && low18 && low33 {
            thermal.empty_slot(board);
            thermal_tick = 0;
        }
        if powered && rails_good && !fault && !pressed && !eject.pending && !eject.approved {
            thermal_tick += 1;
            if thermal_tick == 64 {
                thermal_tick = 0;
                thermal.poll(board);
            }
        }
        if eject.pending {
            for _ in 0..40 {
                if board.monitors() != monitors || !board.host_ready() {
                    break;
                }
                unsafe { board::delay_100us() };
            }
        } else if !eject.approved || eject.discharged18 {
            unsafe { board::delay_4ms() };
        }
    }
}
