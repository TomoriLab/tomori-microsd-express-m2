/* DS43484: downstream Link Control/Status 78h and Link Control 2 98h.
   Never echo the W1C status half, issue link disable, or change slot power. */
typedef struct {
    uint8_t hot, cool, previous, expected, wait;
    bool failed;
} LinkThermal;

static void thermal_link_poll(LinkThermal *s) {
    uint32_t sensor, link, ctl;
    if (s->failed) return;
    if (!reg(0,0x53c,false,&sensor) || (sensor & 0xbf000000UL) ||
        !reg(1,0x78,false,&link) || link==UINT32_MAX ||
        !(link & (1UL<<29)) || (link & (1UL<<27)) || (link & 0x10U)) {
        s->hot=s->cool=0;
        return;
    }
    uint8_t speed=(link>>16)&15;
    if (s->expected) {
        if (speed==s->expected) { s->expected=0; s->wait=0; }
        else if (++s->wait>=8) s->failed=true;
        return;
    }
    if (sensor & 7U) {
        s->cool=0;
        if (s->hot<2) ++s->hot;
    } else {
        s->hot=0;
        if (s->cool<32) ++s->cool;
    }
    bool reduce=s->hot==2 && !s->previous && speed==3;
    bool restore=s->cool==32 && s->previous && speed==2;
    if (!reduce && !restore) return;
    uint8_t target=reduce?2:s->previous;
    if (!reg(1,0x98,false,&ctl) || ctl==UINT32_MAX ||
        (ctl & 0x10U) || (ctl & 15U)!=speed) return;
    uint32_t next=(ctl & 0xfff0U) | target;
    if (reduce) s->previous=speed;
    if (!reg(1,0x98,true,&next) || !reg(1,0x98,false,&ctl) ||
        (ctl & 0xffffU)!=next) { s->failed=true; return; }
    if (!reg(1,0x78,false,&link) || link==UINT32_MAX ||
        !(link & (1UL<<29)) || (link & ((1UL<<27)|0x10U))) {
        s->failed=true; return;
    }
    next=(link & 0xffffU) | 0x20U;
    if (!reg(1,0x78,true,&next)) { s->failed=true; return; }
    if (restore) s->previous=0;
    s->expected=target;
}

/* An empty, discharged slot can have its target restored without retraining.
   Only undo the Gen2 target this firmware installed. */
static void thermal_empty_slot(LinkThermal *s) {
    if (s->previous) {
        uint32_t ctl, slot;
        if (!reg(1,0x98,false,&ctl) || ctl==UINT32_MAX) return;
        if ((ctl & 15U)==2) {
            if (!reg(1,0x80,false,&slot) ||
                (slot & ((1UL<<22)|(1UL<<10)))!=(1UL<<10)) return;
            uint32_t value=(ctl & 0xfff0U) | s->previous;
            if (!reg(1,0x98,true,&value) || !reg(1,0x98,false,&ctl) ||
                (ctl & 0xffffU)!=value) return;
        }
    }
    *s=(LinkThermal){0};
}
