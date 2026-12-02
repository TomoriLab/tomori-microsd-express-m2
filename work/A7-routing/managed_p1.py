"""PI7C9X3G606GP sideband management; bus implements write(bytes), read(count).
Use only before host enumeration; default 7-bit slave address is 0x6f.
"""
def header(command, port, offset, byte_enable=15):
    if not (0 <= port <= 31 and 0 <= offset < 4096 and offset % 4 == 0):
        raise ValueError("invalid port or register")
    return bytes((command, port >> 1, ((port & 1) << 7) | (byte_enable << 2) | (offset >> 10), (offset >> 2) & 255))

def read32(bus, port, offset):
    bus.write(header(4, port, offset))
    response = bus.read(4)
    if len(response) != 4:
        raise IOError("incomplete switch read")
    return int.from_bytes(response, "big")

def select_managed_p1(bus):
    # Preserve every other field in the register. P0 0x50c[2] is excluded
    # from this sequence by the transparent-mode access table.
    value = read32(bus, 1, 0x7c)
    # Match the bench profile checked by the Rust controller before opening the link.
    expected = (1 << 19) | (1 << 15) | (18 << 7) | 0x43
    if (value & ~0x20) != expected:
        return False
    if value & 0x20:
        bus.write(header(3, 1, 0x7c) + (value & ~0x20).to_bytes(4, "big"))
    return read32(bus, 1, 0x7c) == (value & ~0x20)


