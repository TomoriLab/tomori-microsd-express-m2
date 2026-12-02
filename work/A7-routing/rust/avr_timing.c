/* avr-libc supplies the protected CCP write and clock-counted delays. */
#include <avr/io.h>
#include <avr/wdt.h>
#include <util/delay.h>

void watchdog_start(void) {
    while (WDT.STATUS & WDT_SYNCBUSY_bm) {}
    _PROTECTED_WRITE(WDT.CTRLA, WDT_PERIOD_256CLK_gc);
}
void feed_watchdog(void) { wdt_reset(); }
void delay_5us(void) { _delay_us(5); }
void delay_100us(void) { _delay_us(100); }
void delay_1ms(void) { _delay_ms(1); }
void delay_4ms(void) { _delay_ms(4); }
