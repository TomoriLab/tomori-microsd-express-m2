// Compiled only in the disposable guest fixture build. The production binary
// is separately compiled and must correctly reject both virtual TI switches.
pub(crate) fn scan() -> Result<Vec<crate::Adapter>, String> {
    // Entire DWORDs recorded from the stock XIO3130 model by the guest.
    crate::linux::scan_qemu(
        std::path::Path::new("/sys"),
        (u32::MAX, 0x0000_0411),
        (u32::MAX, 0x0100_0400),
        (u32::MAX, 0x000a_007b),
    )
}
