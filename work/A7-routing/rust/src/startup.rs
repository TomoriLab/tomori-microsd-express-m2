//! ATtiny1616 reset and full interrupt-vector table (Microchip DS40001997, §§6–8, CPUINT).
use core::arch::naked_asm;
use core::ptr::{addr_of, read_volatile, write_volatile};

// Flash is smaller than 64K words, so every absolute JMP has first word 0x940c.
// An AVR function pointer supplies its 16-bit word address as the second word.
#[repr(C)]
#[derive(Clone, Copy)]
struct Jump {
    opcode: u16,
    target: unsafe extern "C" fn() -> !,
}

const _: () = assert!(core::mem::size_of::<Jump>() == 4);

#[used]
#[link_section = ".vectors"]
#[no_mangle]
static __vectors: [Jump; 31] = {
    let mut entries = [Jump {
        opcode: 0x940c,
        target: unexpected_interrupt,
    }; 31];
    entries[0].target = reset;
    entries
};

#[unsafe(naked)]
unsafe extern "C" fn reset() -> ! {
    // Set the zero-register invariant and SREG before running compiler-generated
    // instructions. SRAM ends at 0x3fff; set SP explicitly before any call/push.
    naked_asm!(
        "cli",
        "clr r1",
        "out 0x3f, r1",
        "ldi r16, 0x3f",
        "out 0x3e, r16",
        "ldi r16, 0xff",
        "out 0x3d, r16",
        "jmp {start}",
        start = sym initialize_memory,
    );
}

#[unsafe(naked)]
unsafe extern "C" fn unexpected_interrupt() -> ! {
    // No ISR is enabled by this polling firmware. A hardware software-reset also
    // returns the GPIO gate outputs to their reset state on an unexpected vector.
    naked_asm!(
        "cli",
        "ldi r16, 0xd8",
        "ldi r17, 1",
        "out 0x34, r16",
        "sts 0x0041, r17",
        "2: rjmp 2b",
    );
}

extern "C" {
    static __data_load_mapped: u8;
    static __data_start: u8;
    static __data_end: u8;
    static __bss_start: u8;
    static __bss_end: u8;
}

unsafe extern "C" fn initialize_memory() -> ! {
    let mut source = addr_of!(__data_load_mapped) as usize;
    let mut dest = addr_of!(__data_start) as usize;
    while dest < addr_of!(__data_end) as usize {
        // The tinyAVR 1-series exposes flash as ordinary data space at 0x8000.
        write_volatile(dest as *mut u8, read_volatile(source as *const u8));
        dest += 1;
        source += 1;
    }
    dest = addr_of!(__bss_start) as usize;
    while dest < addr_of!(__bss_end) as usize {
        write_volatile(dest as *mut u8, 0);
        dest += 1;
    }
    crate::main()
}
