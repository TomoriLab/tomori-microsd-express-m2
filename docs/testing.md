# A7 hardware and software testing

Pull requests and pushes to `main` run the hardware and software workflow. The QEMU workflow runs for CLI and guest-harness changes. Ubuntu jobs use the explicit GitHub-hosted `ubuntu-26.04` image. The QEMU guest and its package snapshot are Debian to reproduce the kernel and device models in the recorded experiment. [Hardware and software workflow](../.github/workflows/verify.yml) · [QEMU workflow](../.github/workflows/qemu.yml)

| Local entry point | What a pass establishes |
|---|---|
| `python tools/ci/verify.py software` | Native firmware, bootloader and platform CLI tests, host-side update tests, DRC runner tests on stored fixtures, and a real local CLI enumeration. A host with zero matching devices is a valid enumeration result. |
| `python tools/ci/verify.py board --board hardware/A7/Tomori-A7-R11.brd` | Compare schematic pins, footprints and PCB nets. Trace 12 PCIe pairs through lands, wires and vias. Check planar skew and layer transitions against the R9 artwork baseline, six-layer setup, mechanical geometry, front interfaces, power wiring and the regenerated bench EEPROM. |
| `python tools/ci/verify.py avr` | Both Rust AVR builds link; watchdog and boot scenarios execute the generated HEX. Native CLI staging matches the reference EEPROM byte for byte, and the boot engine installs the candidate and recovers after an interrupted write. |
| `python tools/ci/verify.py analog --board hardware/A7/Tomori-A7-R11.brd` | The board-derived ngspice model produces complete traces. Commanded removals obey the reset, clock isolation and rail discharge ordering. Firmware executes against the traces and the 68 sampled phase offsets are checked for premature SAFE indications. |
| `python tools/ci/circuit_acceptance.py outputs/ci hardware/A7/Tomori-A7-R11.brd` | Run after `verify.py analog --board hardware/A7/Tomori-A7-R11.brd`. Evaluate the board and its matching waveform artifacts against the product requirements. Write `acceptance.json` and exit with status 1 on any failed requirement. |
| [QEMU replay](../simulation/qemu/README.md) | Linux processes two virtual PCIe card swaps, reads both Identify models and preserves the first card's data. The shipping CLI rejects the TI bridge; a test executable exercises the matching route. |

Local AVR builds require PowerShell 7, AVR binutils, native GNU objcopy on Linux, Rust nightly-2026-06-01 with rust-src, a stable Rust toolchain, Node.js and avr8js 0.21.0. Set `A7_AVR8JS` to the installed module path. Analog tests also require ngspice. Circuit jobs consume the firmware artifact from the same CI run and save waveform CSVs and the co-simulation JSON report for seven days. Each native software job also saves its tested CLI archive for seven days. The Linux job generates a disposable signing key for the native OpenPGP test. The Windows job exercises the pinned AVRDUDE 8.1 dry-run backend. No update credentials are needed.

The brownout case reports both rail crossing times. In the R9 model, card 3.3 V crosses the low threshold before 1.8 V under forced input collapse. At some normal eject timings, the controller misses the intermediate discharge state and leaves SAFE off. Both behaviors are recorded in the traces. New Fusion DRC, physical voltage/clock waveforms, signal integrity and enclosure compatibility require their respective tools or equipment. [R9 circuit results and assumptions](../simulation/hardware/analog.md)

The functional acceptance job checks SAFE availability as well as premature indication. Normal, heavy, fast and stretched-I²C cases each require SAFE at all 17 measured command offsets. U15's analog trip threshold and the firmware ADC threshold are reported separately. Six additional SPICE stimuli cover retained power, reset alone, clock alone, power command alone and each card regulator stuck on. The AVR co-simulation executes both stuck-on cases to check the physical SAFE output stays low after host approval. The model assumes an initially powered card. It does not resolve 100 MHz clock feedthrough, startup negotiation or device behavior outside supply limits.

The R11 schematic and PCB match across 177 parts and 650 connected pins. The native Fusion 2707.1.23 receipt records zero errors, warnings and airwires for the checked board. [Board](../hardware/A7/Tomori-A7-R11.brd) · [Schematic](../hardware/A7/Tomori-A7-R11.sch) · [Fusion DRC receipt](../hardware/A7/Tomori-A7-R11.drc.tsv)

Static acceptance additionally checks the PHY termination reference, switch operating/test-pin bias and the direct CLKREQ connection. A passing placement or DRC check cannot establish the electrical behavior of these pins. [Diodes DS43484, pin descriptions](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf#page=28)

## User removal and reinsertion

The R11 operator replay executes the compiled ATtiny1616 HEX against board-derived ngspice waveforms. A simulated user waits for D11 to light, requires continuous illumination for 250 ms, removes the original card and inserts a replacement after another 300 ms. The switch reports presence to the MCU over I²C. The replacement stays in the powered-off slot. A separate Linux/QEMU replay exercises filesystem flush, slot removal and NVMe Identify on replacement. [Linux guest replay](../simulation/qemu/README.md)

The circuit artifact contains `operator/operator-summary.json` and `operator/removal.png`. Seventeen command offsets cover each of four load and bus conditions. Fault trials cover host denial, input collapse, stuck 1.8 V or 3.3 V, and permission withdrawn during the wait. The R10 baseline with its original firmware exchanged 15 of 68 cards. In its late-withdrawal challenge, the light stayed on through the pull.

In the R11 controller replay, all 68 normal offsets completed the exchange. The additional short-hold RC corner produced a qualified indication at all 17 stretched-I²C offsets.

R11 extends the 3.3 V hold during managed shutdown so the MCU can observe 1.8 V crossing the discharge threshold while 3.3 V is still present. If an ON snapshot conflicts with the newer ADC readings during a pending request, the firmware repeats the complete acquisition once. It reads fresh host permission before first asserting PB4. When host slot power returns with the original card still present, U42 drives Q45 to shunt D11 while PB4 can still be high. The challenge restores the expander output 0.73 ms after the host command and allows another 10 µs for the shunt to settle. These are model inputs. The independent observer checks D11 went dark before the planned pull, then verifies that both rails returned in the companion power-up transient. The experiment assumes an instantaneous final visual check and a power-on command that stays asserted. Human stopping time, repeated command reversals within one MCU poll and OS approval timing remain unverified. [Q45 data sheet](https://assets.nexperia.com/documents/data-sheet/PMV20XNE.pdf) · [TPS3808 release timing](https://www.ti.com/lit/ds/symlink/tps3808.pdf)

In a legacy R10 run, `operator/witness-proposal.json` evaluates an alternative that captures the order of the electrical transitions until firmware can read the host command. It reports availability of evidence during the sampled analog interval. The proposed latch has no connection on R10 and earns no credit in its hardware coverage.

## Coverage targets

The software target is 100% of executable lines and branch outcomes for the Rust controller, bootloader and CLI, plus the Python field-update and service programs. Each Windows, macOS and Linux job measures its own native code. Its `at_target` gate requires all mapped product lines and branch outcomes to execute and every executable source expected on that host to have a map. The report lists missing outcomes and unexpected unmapped files. A single host leaves `at_product_target` null and lists the other operating systems and AVR under `product_targets_outside_report`. AVR instruction replay exercises target hardware paths but does not supply source-level branch counts.

Run the native report with the pinned Rust nightly and its LLVM tools. Install coverage.py 7.18.0 in the test Python environment.

```sh
rustup toolchain install nightly-2026-06-01 --profile minimal --component llvm-tools-preview
python tools/ci/software_coverage.py outputs/software-coverage
```

The hardware target is a passing result for every declared requirement. The catalog covers board connectivity and geometry, native Fusion DRC, simulated behavior and physical measurements. It reports both executed and passed fractions against the full catalog. A missing measurement stays unverified. Reproduce the report with waveforms for the same board and firmware.

```sh
python tools/ci/verify.py analog --board hardware/A7/Tomori-A7-R11.brd
python tools/ci/circuit_acceptance.py outputs/ci hardware/A7/Tomori-A7-R11.brd
python tools/ci/hardware_coverage.py outputs/ci/acceptance.json hardware/A7/Tomori-A7-R11.brd --drc hardware/A7/Tomori-A7-R11.drc.tsv --output outputs/ci/hardware-coverage.json
```

Both coverage commands accept `--enforce-target`. It writes the report before returning failure when coverage falls below the target. In GitHub Actions, enable `enforce_coverage` on a manual run to apply the same gate. A failed circuit requirement also fails the ordinary PR acceptance job. Supply `--drc` with the native report for the exact board and `--bench` with a reviewed bench report and its independent `--bench-sha256` when those measurements exist.

## Bench enumeration

The manual bench workflow runs on the default branch on a dedicated Linux runner labelled `tomori-a7`, in the `tomori-a7-bench` environment. Register that runner only on a machine attached to the test board. Restrict its access to reviewed code and restrict deployment branches for the environment. The runner account requires read access to the complete upstream and downstream PCI configuration space. Configure its expected unique DSN and card model in the root-owned `/etc/tomori-a7/bench.json`; use JSON `null` for an empty powered-off slot. The workflow reads the selected unit, slot and optional card. It does not stage firmware or change slot power. The hosted jobs can run without any bench runner.
