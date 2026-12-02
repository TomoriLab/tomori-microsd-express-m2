# A7 R10 recovery fixture

JDBG is a three-contact pogo interface on the front of the board, beside the mounting end. It connects to the ATtiny1616's physical UPDI interface even when the application, bootloader, or host management link cannot run. The [pad location drawing](Tomori-A7-R10-UPDI.png) uses the front-side PCB coordinates below.

| Pin | Front legend | Center X, Y (mm) | Function |
| --- | --- | --- | --- |
| 1 | VTREF | 1.30, 78.60 | Target voltage sense from the controller's protected 3.3 V rail through R79, 10 kΩ. |
| 2 | GND | 3.80, 78.60 | Common return for the programmer and fixture supply. |
| 3 | UPDI | 6.30, 78.60 | Dedicated connection to U40 pin 19, PA0. |

The exposed pads are 1.00 mm in diameter on 2.50 mm centers. Align a keyed fixture to the board mounting end. The symmetric three-pad pattern permits a reversed probe block if used without a mechanical key.

## Bench connection

1. Remove the board from the computer or enclosure, remove the microSD card and turn off the fixture supply.
2. Connect fixture ground, a high-impedance target-voltage sense input and the UPDI signal. Disable the programmer's target-power output. Supply the board through its normal M.2 3.3 V input from a current-limited fixture. The 10 kΩ sense resistor limits unintended current but cannot block it.
3. Confirm target voltage at JDBG.1 and verify the programmer can sense it through 10 kΩ. A 1 MΩ input reads about 99% of the rail. A programmer that loads VTREF more heavily must have its input voltage thresholds checked before use.
4. For ordinary recovery, identify the ATtiny1616 over standard UPDI and use the [firmware recovery procedure](../../../tools/firmware_update/README.md). Restore the correct board-specific image and provisioned data, then read back and compare them before reinstalling the board.

## Recovery when the UPDI pin configuration has changed

The ATtiny1616 supports high-voltage UPDI activation when PA0 has been configured as GPIO or RESET. Only a compatible programmer controlling the prescribed power and pulse sequence may apply the activation pulse to JDBG.3. JDBG.1 and the board input stay at the normal target voltage. Continuous 12 V on any contact can damage the board. R10 routes PA0 directly to JDBG.3, with no external clamp or pull-up in this net. High-voltage activation, fixture timing, connector contact and recovery from a locked device have not been tested on a physical R10.

Unlocking a locked chip may require a destructive chip erase. Recoverable contents after erase depend on fuse configuration and the available per-device backup. Preserve the original service record and recovery image before proceeding. Physical damage to the controller or loss of the protected supply requires a hardware repair. [ATtiny1616 data sheet, UPDI high-voltage activation](https://ww1.microchip.com/downloads/en/DeviceDoc/ATtiny1614-16-17-DataSheet-DS40002204A.pdf#page=472) · [Microchip UPDI programmer guidance](https://developerhelp.microchip.com/xwiki/bin/view/software-tools/programmers-and-debuggers/avr-updi-info/)
