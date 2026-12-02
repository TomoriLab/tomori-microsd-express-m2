/* __region_start and __region_length are supplied separately for boot and app.
   ATtiny1616 has a 0x8000 flash data-space alias regardless of section split. */
OUTPUT_FORMAT("elf32-avr")
OUTPUT_ARCH(avr:103)
ENTRY(__vectors)
MEMORY {
  flash (rx) : ORIGIN = __region_start, LENGTH = __region_length
  mapped (r) : ORIGIN = 0x8000 + __region_start, LENGTH = __region_length
  sram (rw) : ORIGIN = 0x803800, LENGTH = 2048
}
SECTIONS {
  .text : {
    KEEP(*(.vectors))
    __vectors_end = .;
    *(.trampolines .trampolines.* .progmem .progmem.*)
    *(.text .text.*)
    . = ALIGN(2);
  } > flash
  .rodata (ORIGIN(mapped) + SIZEOF(.text)) : AT(ORIGIN(flash) + SIZEOF(.text)) {
    *(.rodata .rodata.* .gnu.linkonce.r.*)
    . = ALIGN(2);
  } > mapped
  .data : AT(LOADADDR(.rodata) + SIZEOF(.rodata)) {
    __data_start = .;
    *(.data .data.* .sdata .sdata.*)
    __data_end = .;
  } > sram
  __data_load_mapped = 0x8000 + LOADADDR(.data);
  .bss (NOLOAD) : {
    __bss_start = .;
    *(.bss .bss.* .sbss .sbss.*)
    *(COMMON)
    __bss_end = .;
  } > sram
  /DISCARD/ : { *(.eh_frame .eh_frame.* .comment .note.GNU-stack) }
}
ASSERT(__vectors_end - __vectors == 124, "field vector table width")
ASSERT(LOADADDR(.data) + SIZEOF(.data) <= ORIGIN(flash) + LENGTH(flash), "field region overflow")
ASSERT(__bss_end < ORIGIN(sram) + LENGTH(sram), "no AVR stack")
