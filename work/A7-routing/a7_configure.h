static bool configure(void) {
    uint32_t status, device, port, caps, check;
    if (!reg(0,0x308,false,&status) || status==UINT32_MAX || !(status&16)) return false;
    if (!reg(0,0x00,false,&device) || device!=0xc00812d8UL) return false;
    /* DS43484 9.3.186: P0 must be upstream and chip CD mode clear.
       Section 9.3.183: both routed ports must be transparent bridges. */
    if (!reg(0,0x504,false,&check) || (check & 0x47U)) return false;
    for (uint8_t routed_port=0; routed_port<2; ++routed_port) {
        if (!reg(routed_port,0x4c8,false,&check) || (check & 2U)) return false;
    }
    /* DS43484 9.3.187 and Table 5-1: normal operation, six x1 ports,
       internal fast mode disabled. Verify the latched configuration. */
    if (!reg(0,0x508,false,&check) || (check & 0xfc) != (5U << 2)) return false;
    /* Check the loaded speed, width, ASPM advertisement, port number and
       downstream DL_Active reporting before exposing either routed link. */
    /* Bits 18..21 also distinguish upstream clock management from
       downstream surprise, active-link and bandwidth reporting. */
    const uint32_t link_mask = 0xff3c0fffUL;
    if (!reg(0,0x74,false,&check) || (check & link_mask)!=0x00040013UL) return false;
    if (!reg(1,0x74,false,&check) || (check & link_mask)!=0x01380013UL) return false;
    /* P0 must report hot-plug enabled with the 16-bit I/O expander. */
    if (!reg(0,0x50c,false,&device) || device==UINT32_MAX || (device&0x0a)!=0x0a) return false;
    /* DS43484 9.3.41: both PCIe capability headers are version 2.
       Only the downstream bridge advertises the card slot. */
    const uint32_t port_mask = 0x01ff00ffUL;
    if (!reg(0,0x68,false,&port) || (port & port_mask)!=0x00520010UL) return false;
    if (!reg(1,0x68,false,&port) || (port & port_mask)!=0x01620010UL) return false;
    /* Exact A7 bench image: slot 1, 1.8 W, button and power controller.
       Surprise is I2C-writable only in transparent mode. */
    const uint32_t managed_caps=(1UL<<19)|(1UL<<15)|(18UL<<7)|0x43;
    if (!reg(1,0x7c,false,&caps) || (caps & ~32UL)!=managed_caps) return false;
    if (caps&32) {
        caps=managed_caps;
        if (!reg(1,0x7c,true,&caps)) return false;
    }
    if (!reg(1,0x7c,false,&check) || check!=managed_caps) return false;
    /* DS43484 9.3.218-220: start periodic conversion on all three sensors. */
    for (uint16_t addr=0x5d8; addr<=0x5e0; addr+=4) {
        if (!reg(0,addr,false,&check) || check==UINT32_MAX) return false;
        if ((check & 7U)!=1U) {
            uint32_t periodic=1;
            if (!reg(0,addr,true,&periodic) || !reg(0,addr,false,&check) ||
                (check & 7U)!=1U) return false;
        }
    }
    return reg(0,0x53c,false,&check) && !(check & 0xbf000000UL);
}


