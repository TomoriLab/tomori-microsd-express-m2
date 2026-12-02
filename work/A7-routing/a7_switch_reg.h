static bool reg(uint8_t port,uint16_t addr,bool write,uint32_t *value) {
    bool ok=start() && put(0xde) && put(write?3:4) && put(port>>1)
        && put(((port&1)<<7)|0x3c|(addr>>10)) && put(addr>>2);
    if (write) {
        for (int8_t shift=24;ok && shift>=0;shift-=8) ok=put(*value>>shift);
        return stop() && ok;
    }
    ok=stop() && ok && start() && put(0xdf);
    uint32_t data=0;
    for (uint8_t i=0;ok && i<4;i++) {
        uint8_t b=0; ok=get(&b,i==3); data=(data<<8)|b;
    }
    if (!stop() || !ok) return false;
    *value=data; return true;
}

