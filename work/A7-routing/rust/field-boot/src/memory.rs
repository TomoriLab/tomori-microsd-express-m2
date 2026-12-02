//! Compact byte operations for the AVR ABI. Volatile accesses also keep LLVM
//! from substituting a recursive call to the intrinsic being implemented.
use core::ptr::{read_volatile, write_volatile};

// The AVR LLVM object may reference these ABI symbols from discarded builtins.
// Supply their actual behavior so the link never resolves an absent symbol to zero.
#[no_mangle]
unsafe extern "C" fn __do_copy_data() {
    extern "C" {
        static __data_load_mapped: u8;
        static __data_start: u8;
        static __data_end: u8;
    }
    let start = core::ptr::addr_of!(__data_start) as usize;
    let count = (core::ptr::addr_of!(__data_end) as usize) - start;
    memcpy(start as *mut u8, core::ptr::addr_of!(__data_load_mapped), count);
}

#[no_mangle]
extern "C" fn __mulsi3(mut x: u32, mut y: u32) -> u32 {
    let mut result = 0u32;
    while y != 0 {
        if y & 1 != 0 { result = result.wrapping_add(x); }
        x <<= 1;
        y >>= 1;
    }
    result
}

#[no_mangle]
unsafe extern "C" fn memcpy(dst: *mut u8, src: *const u8, len: usize) -> *mut u8 {
    for i in 0..len { write_volatile(dst.add(i), read_volatile(src.add(i))); }
    dst
}

#[no_mangle]
unsafe extern "C" fn memset(dst: *mut u8, value: i16, len: usize) -> *mut u8 {
    for i in 0..len { write_volatile(dst.add(i), value as u8); }
    dst
}

#[no_mangle]
unsafe extern "C" fn memcmp(left: *const u8, right: *const u8, len: usize) -> i16 {
    for i in 0..len {
        let difference = i16::from(read_volatile(left.add(i))) - i16::from(read_volatile(right.add(i)));
        if difference != 0 { return difference; }
    }
    0
}
