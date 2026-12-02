#![no_std]
#![no_main]
#![feature(asm_experimental_arch)]
#![allow(dead_code)]

mod auth;
mod engine;
mod platform;
mod memory;
#[allow(unused_imports)]
#[path = "../../src/board.rs"]
mod board;
#[path = "../../src/startup.rs"]
mod startup;

use board::Board;
use engine::Outcome;
use platform::Hardware;

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    Board.link(false);
    Board.good(false);
    Board.led(false);
    loop { core::hint::spin_loop(); }
}

#[no_mangle]
pub extern "C" fn main() -> ! {
    let board = Board::init(); // Upstream lane gate, PGOOD and green LED remain low.
    let mut hw = Hardware::new(board);
    if let Some(key) = hw.key() {
        // Healthy installations perform no bridge EEPROM operations on an ordinary boot.
        let requested = hw.button_held();
        if !requested && engine::run(&mut hw, &key) == Outcome::Boot {
            hw.start_application();
        }
        loop {
            board::feed_watchdog();
            hw.enable_stage();
            if engine::run(&mut hw, &key) == Outcome::Boot {
                hw.start_application();
            }
            // A physical reset always returns to this immutable boot section.
            board::delay_4ms();
        }
    }
    loop { board::feed_watchdog(); board::delay_4ms(); }
}
