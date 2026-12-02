#include <avr/io.h>
#include <avr/wdt.h>
#include <stdint.h>
#include <stdbool.h>
#include <util/delay.h>
#include "a7_eject.h"


/* Factory 20 MHz oscillator /6. PA1/PA2 are open-drain software I2C. */
#define SDA PIN1_bm
#define SCL PIN2_bm
#define LINK PIN3_bm /* PB3, U40 VQFN pad 11 */
#define BUTTON PIN6_bm
#define LED PIN4_bm  /* PB4, U40 VQFN pad 10 */

static void release(uint8_t bits) { PORTA.DIRCLR = bits; }
static void low(uint8_t bits) { PORTA.DIRSET = bits; }
static bool clock_high(void) {
    release(SCL);
    for (uint16_t i=0;i<200;i++) {
        if (PORTA.IN & SCL) { _delay_us(5); return true; }
        _delay_us(5);
    }
    return false;
}
static bool start(void) {
    release(SDA);
    if (!clock_high() || !(PORTA.IN & SDA)) return false;
    low(SDA); _delay_us(5); low(SCL); return true;
}
static bool stop(void) {
    low(SDA); _delay_us(5);
    bool ok=clock_high(); release(SDA); _delay_us(5);
    return ok && (PORTA.IN & SDA);
}
static bool bit(bool high, bool *sample) {
    if (high) release(SDA); else low(SDA);
    _delay_us(5);
    if (!clock_high()) return false;
    *sample=(PORTA.IN & SDA)!=0;
    low(SCL); return true;
}
static bool put(uint8_t value) {
    bool v;
    for (uint8_t m=128;m;m>>=1)
        if (!bit((value & m)!=0,&v)) return false;
    return bit(true,&v) && !v;
}
static bool get(uint8_t *value,bool last) {
    bool v; uint8_t b=0;
    for (uint8_t i=0;i<8;i++) {
        if (!bit(true,&v)) return false;
        b=(b<<1)|v;
    }
    *value=b; return bit(last,&v);
}
#include "a7_switch_reg.h"
#include "a7_configure.h"
#include "a7_link_thermal.h"
static uint16_t adc(uint8_t mux) {
    ADC0.MUXPOS=mux;
    ADC0.COMMAND=ADC_STCONV_bm;
    while (!(ADC0.INTFLAGS & ADC_RESRDY_bm)) {}
    ADC0.INTFLAGS=ADC_RESRDY_bm;
    return ADC0.RES;
}
#include "a7_confirm_led.h"
int main(void) {
    PORTA.OUTCLR=SDA|SCL;
    PORTB.OUTCLR=LINK|LED;
    PORTB.DIRSET=LINK|LED;
    while (WDT.STATUS & WDT_SYNCBUSY_bm) {}
    _PROTECTED_WRITE(WDT.CTRLA, WDT_PERIOD_256CLK_gc);
    /* PA4/PA5 are dedicated card-rail sense inputs. */
    PORTA.PIN4CTRL=PORT_ISC_INPUT_DISABLE_gc;
    PORTA.PIN5CTRL=PORT_ISC_INPUT_DISABLE_gc;
    VREF.CTRLA=VREF_ADC0REFSEL_2V5_gc;
    VREF.CTRLB|=VREF_ADC0REFEN_bm;
    _delay_ms(1);
    ADC0.CTRLC=ADC_PRESC_DIV16_gc|ADC_REFSEL_INTREF_gc;
    ADC0.SAMPCTRL=16;
    ADC0.CTRLA=ADC_ENABLE_bm;
    for (;;) {
        wdt_reset();
        PORTB.OUTCLR=LINK|LED;
        PORTB.OUTCLR=PIN0_bm; PORTB.DIRSET=PIN0_bm;
        PORTC.OUTCLR=PIN3_bm; PORTC.DIRCLR=PIN3_bm;
        PORTC.DIRCLR=PIN2_bm; PORTC.OUTCLR=PIN2_bm;
        if (!(PORTB.IN & PIN5_bm) || !configure()) { _delay_ms(1); continue; }
        if (!(PORTB.IN & PIN5_bm)) continue;
        PORTB.OUTSET=LINK;
        EjectState eject = {0};
        uint16_t rail_wait=0;
        LinkThermal heat={0};
        uint8_t thermal_tick=0;


        while (PORTB.IN & PIN5_bm) {
            wdt_reset();
            uint32_t slot;
            if (!reg(1,0x80,false,&slot) || slot==UINT32_MAX) {
                PORTB.OUTCLR=PIN0_bm; PORTC.DIRSET=PIN3_bm;
                PORTC.DIRCLR=PIN2_bm; PORTB.OUTCLR=LED;
                eject=(EjectState){0}; rail_wait=0; continue;
            }
            bool on=!(slot&(1UL<<10)), present=(slot&(1UL<<22))!=0;
            uint8_t monitors = PORTC.IN;
            uint16_t sense18=adc(4), sense33=adc(5);
            bool rails_good=sense18>=350 && sense18<=387 && sense33>=642 && sense33<=709;
            if (on && present && rails_good) PORTB.OUTSET=PIN0_bm;
            else PORTB.OUTCLR=PIN0_bm;
            if (!on || !present || rails_good) rail_wait=0;
            else if (rail_wait<500) ++rail_wait;
            if (rail_wait==500) PORTC.DIRSET=PIN3_bm;
            else PORTC.DIRCLR=PIN3_bm;
            bool pressed=!(PORTA.IN & BUTTON);
            bool fault = (slot & (1UL << 17)) || rail_wait == 500;
            bool reset_asserted = !(monitors & PIN0_bm);
            bool clock_disabled = !(monitors & PIN1_bm);
            bool safe = eject_poll(&eject, present, fault, on, rails_good, pressed,
                                   reset_asserted, clock_disabled, rail_discharged(sense18), rail_discharged(sense33));
            if (eject.attention) PORTC.DIRSET=PIN2_bm; else PORTC.DIRCLR=PIN2_bm;
            safe = confirm_led(&eject, safe);
            if (safe) PORTB.OUTSET=LED; else PORTB.OUTCLR=LED;
            if (!on && !present && rail_discharged(sense18) && rail_discharged(sense33)) {
                thermal_empty_slot(&heat);
                thermal_tick=0;
            }
            if (on && present && rails_good && !fault && !pressed && !eject.pending &&
                !eject.approved && ++thermal_tick==64) {
                thermal_tick=0;
                thermal_link_poll(&heat);
            }
            /* Sample the intermediate rail state as soon as the I2C/ADC
               loop permits. Keep the normal dwell for final LED debounce. */
            if (eject.pending) {
                /* Re-read host status promptly when reset or clock enable
                   changes. Only the slot-control read can grant approval. */
                for (uint8_t tick=0; tick<40; ++tick) {
                    if (((PORTC.IN ^ monitors) & (PIN0_bm | PIN1_bm)) ||
                        !(PORTB.IN & PIN5_bm)) break;
                    _delay_us(100);
                }
            } else if (!eject.approved || eject.discharged18) {
                _delay_ms(4);
            }
        }
    }
}








