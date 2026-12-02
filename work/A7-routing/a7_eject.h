#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint16_t pending_age;
    uint8_t press_samples;
    uint8_t release_samples;
    uint8_t discharge_samples;
    bool button_released;
    bool press_started_on;
    bool pending;
    bool approved;
    bool attention;
    bool discharged18;
    bool saw_reset_asserted;
    bool saw_clock_disabled;
} EjectState;

static bool eject_poll(EjectState *s, bool present, bool fault, bool on,
                       bool rails_good, bool pressed, bool reset_asserted, bool clock_disabled,
                       bool low18, bool low33) {
    bool guards_low = reset_asserted && clock_disabled;
    bool rails_low = low18 && low33;
    if (!present || fault) {
        *s = (EjectState){0};
        return false;
    }
    if (pressed) s->release_samples = 0;
    if (!pressed) {
        if (s->release_samples < 4) ++s->release_samples;
        if (s->release_samples == 4) {
            s->button_released = true;
            s->attention = false;
        }
        s->press_samples = 0;
    } else if (s->button_released && ((on && rails_good) || (!on && rails_low))) {
        if (s->press_samples == 0) s->press_started_on = on;
        if (s->press_started_on != on) {
            /* A held insertion button cannot turn into an eject request
               when the host powers up during button debounce. */
            s->button_released = false;
            s->press_samples = 0;
        } else if (++s->press_samples == 4) {
            s->attention = true;
            s->button_released = false;
            /* A button on a discharged, present slot requests insertion. */
            s->pending = on && !s->pending;
            s->approved = false;
            s->pending_age = 0;
        }
    } else {
        s->press_samples = 0;
        /* A held button during insertion or power-up cannot start an eject. */
        s->button_released = false;
    }
    if (on) {
        s->approved = false;
        /* A rail failure while the host still requests power invalidates
           this request, including a later off command after rail recovery. */
        if (s->pending && (!rails_good || ++s->pending_age >= 6000))
            s->pending = false;
    } else if (s->pending) {
        /* pending can only be set in an earlier powered-on sample. */
        s->approved = true;
        s->pending = false;
        s->discharged18 = false;
        s->saw_reset_asserted = false;
        s->saw_clock_disabled = false;
    }
    /* Invalidate this host approval if an observed rail collapses out of order.
       Eight later low samples cannot make the same removal request safe again. */
    if (s->approved) {
        /* A first observation with both rails already low cannot establish
           their order. Require an earlier post-command sample with only
           the 1.8 V rail discharged before accepting 3.3 V discharge. */
        if ((s->saw_reset_asserted && !reset_asserted) ||
            (s->saw_clock_disabled && !clock_disabled) ||
            (clock_disabled && !reset_asserted) || (low33 && !s->discharged18) || (low18 && !guards_low) ||
            (s->discharged18 && !low18) || (s->discharge_samples && !low33)) {
            s->approved = false;
        }
        s->discharged18 = low18;
        s->saw_reset_asserted |= reset_asserted;
        s->saw_clock_disabled |= clock_disabled;
    }
    if (s->approved && guards_low && rails_low) {
        if (s->discharge_samples < 8) ++s->discharge_samples;
    } else {
        s->discharge_samples = 0;
    }
    return s->discharge_samples == 8;
}

