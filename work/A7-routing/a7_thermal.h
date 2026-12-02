/* P0 0x53c reports three over-threshold bits. Qualify a hot event twice;
 * latch through read failures and re-arm after eight consecutive cool polls. */
typedef struct {
    uint8_t hot_samples;
    uint8_t cool_samples;
    bool notified;
} ThermalGuard;

static bool thermal_request(ThermalGuard *g, bool valid, uint32_t status,
                            bool powered_present, bool request_pending) {
    if (!valid || status == UINT32_MAX || (status & 0xbf000000UL)) {
        g->hot_samples = g->cool_samples = 0;
        return false;
    }
    if (!(status & 7)) {
        g->hot_samples = 0;
        if (g->cool_samples < 8) ++g->cool_samples;
        if (g->cool_samples == 8) g->notified = false;
        return false;
    }
    g->cool_samples = 0;
    if (g->hot_samples < 2) ++g->hot_samples;
    if (g->hot_samples < 2 || !powered_present || g->notified) return false;
    g->notified = true;
    return !request_pending;
}
