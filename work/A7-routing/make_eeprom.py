"""A7 bring-up image. Packing assumptions require comparison with a known-good dump."""
from pathlib import Path
from struct import pack, unpack_from

# P1 slot 1, provisional 1.8 W budget (18 x 0.1 W). A7 SAFE LED is locally driven.
# APB/PCP/HPC asserted. Preserve reset Surprise value here; MCU clears by I2C.
slot_cap = (1 << 19) | (1 << 15) | (18 << 7) | 0x63
# DS43484 Rev 5-2, Table 5-4 and section 9.3.45. The board straps select
# six x1 ports. All six logical bridges advertise ASPM support in 74h.
# Keep the documented port-specific reporting bits and bit 22 reset value.
common_link_cap = (1 << 22) | (3 << 12) | (1 << 4) | 3
up_link_cap = common_link_cap | (1 << 18)
records = [(0, 0x74, up_link_cap)]
for port in (1, 4, 5, 6, 7):
    down_link_cap = common_link_cap | (port << 24) | (7 << 19)
    records.append((port, 0x74, down_link_cap))
records.append((1, 0x7c, slot_cap))
size = 4 + 8 * len(records)
payload = bytearray(pack('<HH', 0x1516, size))
for port, offset, value in records:
    assert offset % 4 == 0
    payload += pack('<HHI', port, offset // 4, value)
assert unpack_from('<HH',payload)==(0x1516,len(payload))
for i, record in enumerate(records):
    port, word, value = unpack_from('<HHI', payload, 4 + 8*i)
    assert (port, word*4, value) == record
target=Path(__file__).with_name('a7_eeprom_bench_only.bin')
target.write_bytes(payload + bytes([255])*(16384-len(payload)))
print(len(target.read_bytes()),payload.hex(' '))

