#[test]
fn bench_eeprom_matches_six_port_profile() {
    let image = include_bytes!("../../a7_eeprom_bench_only.bin");
    assert_eq!(image.len(), 16 * 1024);
    assert_eq!(u16::from_le_bytes([image[0], image[1]]), 0x1516);
    let length = usize::from(u16::from_le_bytes([image[2], image[3]]));
    assert_eq!(length, 60);
    let expected: [(u16, u16, u32); 7] = [
        (0, 0x74, 0x0044_3013),
        (1, 0x74, 0x0178_3013),
        (4, 0x74, 0x0478_3013),
        (5, 0x74, 0x0578_3013),
        (6, 0x74, 0x0678_3013),
        (7, 0x74, 0x0778_3013),
        (1, 0x7c, 0x0008_8963),
    ];
    for (record, (port, address, value)) in image[4..length].chunks_exact(8).zip(expected) {
        assert_eq!(u16::from_le_bytes(record[..2].try_into().unwrap()), port);
        assert_eq!(
            u16::from_le_bytes(record[2..4].try_into().unwrap()) * 4,
            address
        );
        assert_eq!(u32::from_le_bytes(record[4..8].try_into().unwrap()), value);
    }
    assert!(image[length..].iter().all(|&byte| byte == 0xff));
}
