/* ATtiny1616 memory map. GNU AVR ELF tags SRAM VMAs with 0x800000;
   the CPU uses the low 16 bits of SRAM addresses. */
OUTPUT_FORMAT("elf32-avr")
OUTPUT_ARCH(avr:103)
ENTRY(__vectors)

MEMORY {
  flash (rx) : ORIGIN = 0x0000, LENGTH = 16K
  mapped (r) : ORIGIN = 0x8000, LENGTH = 16K
  sram  (rw) : ORIGIN = 0x803800, LENGTH = 2K
}

SECTIONS {
  .text : {
    KEEP(*(.vectors))
    __vectors_end = .;
    *(.trampolines .trampolines.* .progmem .progmem.*)
    *(.text .text.*)
    . = ALIGN(2);
  } > flash

  /* Ordinary data-space loads address immutable data in mapped flash. */
  .rodata (ORIGIN(mapped) + SIZEOF(.text)) : AT(SIZEOF(.text)) {
    *(.rodata .rodata.* .gnu.linkonce.r.*)
    . = ALIGN(2);
  } > mapped

  .data : AT(LOADADDR(.rodata) + SIZEOF(.rodata)) {
    __data_start = .;
    *(.data .data.* .sdata .sdata.*)
    __data_end = .;
  } > sram
  __data_load_mapped = ORIGIN(mapped) + LOADADDR(.data);

  .bss (NOLOAD) : {
    __bss_start = .;
    *(.bss .bss.* .sbss .sbss.*)
    *(COMMON)
    __bss_end = .;
  } > sram

  /DISCARD/ : { *(.eh_frame .eh_frame.* .comment .note.GNU-stack) }
}

ASSERT(__vectors == 0 && __vectors_end == 124, "invalid ATtiny1616 reset/vector table")
ASSERT(LOADADDR(.data) + SIZEOF(.data) <= LENGTH(flash), "ATtiny1616 flash overflow")
ASSERT(__bss_end < ORIGIN(sram) + LENGTH(sram), "no ATtiny1616 stack space remains")
