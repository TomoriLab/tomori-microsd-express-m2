# A7 analog shutdown model

## Running the R11 revision

```sh
python simulation/hardware/run.py outputs/r11/waveforms --board hardware/A7/Tomori-A7-R11.brd
python simulation/hardware/run.py outputs/r11/fault-waveforms --suite faults --board hardware/A7/Tomori-A7-R11.brd
```

On R11, a low EN18 drives Q47 through the CTRL_HOLD-powered U85. R85 discharges CARD_1V8 even after the buck falls below its specified input voltage. U15's 562 kΩ / 10 kΩ divider trips at nominally 21.7 mV. The two modeled ±12 mV offsets keep the trip below the firmware's nominal 39.0625 mV low-rail boundary. R85's peak nominal current is bounded by 1.8 V / 4.12 Ω = 437 mA. A 75 µF card-plus-board rail stores 122 µJ at 1.8 V. If the regulator is stuck on continuously, R85 can dissipate 0.80 W at 1.8 V and minimum resistance. The selected 1206 PCAN is rated 2 W at 70 °C. Its linear derating to zero at 150 °C gives approximately 1.63 W at 85 °C. Actual allowable dissipation depends on the board copper and assembly. The manufacturer used a larger heat-spreading test board with thermal vias. [Comparator](https://www.ti.com/lit/ds/symlink/tlv3012.pdf) · [Discharge resistor](https://www.vishay.com/docs/60125/pcan.pdf)

U86's SN74LVC1G58 has C tied low. Its output is the R86/C87 delayed EN33 signal AND the inverse of CLK_CMD_3V3. The host-side M2_3V3 supply powers U86. Both command withdrawal and a previously charged timing capacitor are required to extend U4 enable. D85 preserves the original immediate EN33 path, so the RC delay does not slow startup. A power-only command with clock held high bypasses the timer. U16 also waits for EN18 and the physical 1.8 V comparator. The independent `fast_grace.csv` experiment lowers R86 by 1% and C87 by 28%, sets input sink leakage to 1 µA and raises the assumed falling threshold to 0.433 × M2_3V3. It starts with a fully powered card. [Gate truth table and thresholds](https://www.ti.com/lit/ds/symlink/sn74lvc1g58.pdf) · [C87 characterization](https://product.tdk.com/system/files/dam/doc/product/capacitor/ceramic/mlcc/charasheet/c2012x7r1e105k125ab.pdf)

C54 is a polarized 100 µF reservoir on the output of U47. Its model uses a separate 0.2 Ω series resistance. At the typical design slew rate of 0.606 V/ms from the 3.3 nF C60, the extra 78 µF versus R10 draws about 47 mA during ramp-up. A 156 µF C54 plus 120% of the other protected and control-hold capacitors draws approximately 124 mA from capacitive charging alone. These estimates exclude regulator startups, load current and eFuse production variation. The added capacitor is behind the reverse-blocking FETs. During a sudden input collapse the protected reservoir can still supply a transient reverse current until the eFuse turns off. The reverse-charge result is model dependent. [Reservoir tolerance and ESR](https://www.vishay.com/docs/40189/t58.pdf) · [eFuse slew and reverse blocking](https://www.ti.com/lit/ds/symlink/tps25947.pdf)

The R11 eject run also tests eight forced-input collapses with independent card capacitance and loading. It uses both comparator-offset polarities, 40–156 µF C54 (component tolerance plus temperature excursion), a 1%-high discharge resistor with an additional +1% temperature drift and a separate 150 mΩ hot routing allowance and independent board MLCC factors. The worst opposed loads put 47 µF and 10 kΩ on CARD_1V8 against 0.47 µF and 12 Ω on CARD_3V3. The runner requires disjoint crossing brackets, the 1.8 V bracket first, and both rails to remain below the ADC boundary thereafter. These bounds describe the selected resistive card/load models. Internal card inter-rail leakage, nonresistive UVLO loads and actual enclosure supply dynamics require separate evidence.

## Reproducing the R9 baseline

Run from the repository root with Python 3.8+ and ngspice. On Windows the runner also recognizes a local standalone ngspice console executable bundled with Autodesk. This experiment starts after R9 and a present card have reached a powered steady state.

```sh
python simulation/hardware/run.py outputs/A7-hardware-simulation/analog --board hardware/A7/Tomori-A7-R9.brd
```

The runner reads the actual nets, component values and rail decoupling from `hardware/A7/Tomori-A7-R9.brd`. It checks pin assignments for the modeled parts and writes one transient CSV per case and an `analog-manifest.json` with the CAD hash, SPICE deck hash, effective load parameters and CSV hashes. The unmodified command was tested with ngspice-41. Each transient runs to 30 ms at 27 °C with adaptive integration steps of at most 3 µs.

## Power and clock controls

U47 feeds V3V3 from M2_3V3. U14 supplies the independent CTRL_HOLD capacitors. Nominal capacitance directly connected between each rail and ground is 1 µF on M2_3V3, 41 µF on V3V3, 20.8 µF on CTRL_HOLD, 23.3 µF on CARD_1V8 and 1.1 µF on CARD_3V3. The manifest enumerates every capacitor contributing to each total.

U3 trips when the card power command goes low or the input falls below its sense threshold. R13/C21 and R14/C22 introduce nominal 22 µs and 100 µs RC time constants. R66/C62 independently conditions the switch clock command with a 22 µs time constant. U7, U8 and U10 pull PERST# low. U12 pulls CLK_VALID low. With a valid CTRL_HOLD supply, U11 then routes the switch's REFCLK pair to an unused throw. The output column `refclk_isolated` is 1 for a valid disconnected select state, 0 for a valid connected state and −1 for an indeterminate logic/supply range. The waveform does not contain the 100 MHz differential clock or measure its feedthrough. [TPS3808](https://www.ti.com/lit/ds/symlink/tps3808.pdf) · [TMUX136](https://www.ti.com/lit/ds/symlink/tmux136.pdf) · [SN74LVC2G17](https://www.ti.com/lit/ds/symlink/sn74lvc2g17.pdf)

U1 discharges CARD_1V8 through L1 when disabled and supplied. R10 provides an additional 330 Ω drain. U15 compares the rail to 1.242 V × 10 kΩ / (240 kΩ + 10 kΩ), nominally 49.68 mV. Its output and EN18/EN33 feed U16, which controls U4. The QOD pin of U4 is tied to CARD_3V3. The nominal comparator threshold and the firmware's nominal 39.0625 mV ADC threshold are distinct. [TPS62825](https://www.ti.com/lit/ds/symlink/tps62825.pdf) · [TLV3012](https://www.ti.com/product/TLV3012) · [TPS22919](https://www.ti.com/lit/ds/symlink/tps22919.pdf)

## Stimuli and models

| Case | Added card capacitance, 1.8 / 3.3 V | Card load, 1.8 / 3.3 V | Effective board capacitance | U1 discharge at 0.4 V | U15 input offset | Stimulus at 5 ms |
|---|---:|---:|---:|---:|---:|---|
| clean_eject | 4.7 / 4.7 µF | 100 / 100 Ω | 80% | 200 mA | 0 mV | Power, reset and clock permissions fall together |
| loaded_eject | 47 / 100 µF | 12 / 22 Ω | 100% | 75 mA | −12 mV | Power permission falls, reset and clock follow 60 and 80 µs later |
| fast_eject | 0.10 / 0.47 µF | 20 / 33 Ω | 65% | 400 mA | +12 mV | Power, reset and clock permissions fall together |
| brownout | 4.7 / 4.7 µF | 100 / 100 Ω | 80% | 200 mA | 0 mV | A 3.3 V Thévenin source falls to 0 V in 5 µs through 0.10 Ω. All three permissions stay high |

The card values are sensitivity inputs. Actual SD Express cards can have different input capacitances, startup currents, internal regulators, cutoff voltages and inter-rail return paths. Treat the command edges as independent external stimuli. No ORICO controller or operating-system timing data was supplied. Constant card resistances, aggregate 12 Ω board load, assumed Schmitt falling threshold of 0.38 VDD, estimated 100 kΩ hold load, inductor resistance and parasitic diodes are behavioral approximations. The buck is an averaged regulator with a discharge current limited above 0.4 V and proportionally reduced below it. TI specifies 75–400 mA at VSW = 0.4 V. The 200 mA case is an interpolation. Logic gate propagation delays in the few-nanosecond region are unresolved.

The model uses separate 150 ns MR and 20 µs SENSE falling-edge propagation proxies for TPS3808, and a 6 µs nominal comparator response. U47 has 28.3 mΩ typical on-resistance, a reverse comparator threshold and a finite turn-off envelope set from the 1 µs typical response comment. Its detailed linear ORing loop, source inductance and BFET waveforms are unknown. `input_current_a` is positive from U47 input to output and excludes displacement current in C61. U14 is a forward resistor plus a reverse leakage approximation. These models do not establish a maximum reverse-current peak or allowable injected charge. [TPS25947](https://www.ti.com/lit/ds/symlink/tps25947.pdf) · [LM66100](https://www.ti.com/lit/ds/symlink/lm66100.pdf)

## R9 results

Crossings below are in µs relative to 5 ms. They use linear interpolation between bracketing ngspice samples. PERST# and CLK_VALID columns use 0.4 V and 0.6 V falling thresholds. The final two columns use 39.0625 mV.

| Case | PERST# low | CLK_VALID low | KEEP33 below 0.9 V | CARD_1V8 low | CARD_3V3 low |
|---|---:|---:|---:|---:|---:|
| clean_eject | <0.1 | 21.47 | 374.33 | 378.67 | 851.24 |
| loaded_eject | 0.15 | 21.68 | 1335.59 | 1315.34 | 6456.66 |
| fast_eject | <0.1 | 21.47 | 199.97 | 199.63 | 271.88 |
| brownout | 20.34 | 41.70 | 5214.23 | 5601.42 | 1809.59 |

The model predicts ordered rail decay for all three supplied-power ejections. In the clean case the load-switch control can fall before the 1.8 V rail reaches the firmware threshold because U15 uses the higher nominal threshold. The card's 3.3 V rail reaches the firmware threshold later in all three ejections.

[Card rail voltage plots](results/card-power.png) · [Model inputs and trace digests](results/analog-manifest.json)

During the forced-input brownout, V3V3 falls below 2.7 V after 71.69 µs and below U1's 2.4 V recommended operating minimum after 119.99 µs. CARD_3V3 follows the failing source even though KEEP33 is still high. Its low threshold precedes CARD_1V8 by about 3.79 ms in this scenario. Below operating minima, exact decay depends on uncontrolled leakage, body paths, the card and its load. The illustrative eFuse model integrates about 1.03 µC of reverse charge at the forced edge. This value depends on the assumed source, transistor model and reverse-comparator response. The physical card, silicon, OS removal approval, enclosure and link were not measured.

## Firmware and circuit co-simulation

The AVR instruction harness executes the full R9 flash image. Its device models present the scheduled host command to the simulated switch and sample the analog traces at the ADC acquisition instant. Set `A7_AVR8JS` to the local avr8js 0.21.0 package. The optional plot uses Matplotlib 3.11.

```sh
node simulation/hardware/firmware_cosim.cjs outputs/A7-hardware-simulation/analog simulation/hardware/results
python simulation/hardware/plot_power.py outputs/A7-hardware-simulation/analog simulation/hardware/results/card-power.png
```

Each of four commanded-removal cases was run with 17 phase offsets between host command and MCU polling. The safe LED lit at 16 offsets with the higher-capacitance card and at zero offsets with the nominal card, low-capacitance card and longer I²C clock stretch. No premature LED assertion occurred in the 68 sampled combinations. These are deterministic timing cases, not probability estimates. The traces show that the ADC can miss the intermediate discharge state before the switch read completes. For input collapse, the harness stops the MCU at an assumed 2.7 V. The UPDI service profile leaves BOD disabled, so this cutoff does not predict a physical reset voltage. [Full results](results/cosim-summary.json)
