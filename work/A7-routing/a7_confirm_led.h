#ifndef A7_CONFIRM_LED_H
#define A7_CONFIRM_LED_H
/* 10-bit ADC, 2.5 V reference, 1:1 resistor dividers.
   Code 8 is nominally 39.1 mV at either card rail. */
static bool rail_discharged(uint16_t code) {
    return code < 8;
}

static bool confirm_led(EjectState *eject, bool safe) {
    /* Recheck the host after the ADC conversions before the LED's
       rising edge. A re-power, unplug or I2C failure cancels approval. */
    if (safe && !(PORTB.OUT & LED)) {
        uint32_t confirmed;
        const uint32_t off_present = (1UL << 10) | (1UL << 22);
        const uint32_t status_mask = off_present | (1UL << 17);
        safe = reg(1,0x80,false,&confirmed) &&
               (confirmed & status_mask) == off_present &&
               rail_discharged(adc(4)) && rail_discharged(adc(5));
    }
    if (safe) safe = (PORTB.IN & PIN5_bm) &&
                     !(PORTC.IN & (PIN0_bm | PIN1_bm));
    if (!safe && eject->discharge_samples == 8) *eject = (EjectState){0};

    return safe;
}
#endif
