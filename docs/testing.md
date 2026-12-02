# A7 R9 testing

Pull requests and pushes to `main` run the hardware and software workflow. The QEMU workflow runs for CLI and guest-harness changes. Ubuntu jobs use the explicit GitHub-hosted `ubuntu-26.04` image. The QEMU guest and its package snapshot are Debian to reproduce the kernel and device models in the recorded experiment. [Hardware and software workflow](../.github/workflows/verify.yml) · [QEMU workflow](../.github/workflows/qemu.yml)

| Local entry point | What a pass establishes |
|---|---|
| `python tools/ci/verify.py software` | Native firmware, bootloader and platform CLI tests, host-side update tests, DRC runner tests on stored fixtures, and a real local CLI enumeration. A host with zero matching devices is a valid enumeration result. |
| `python tools/ci/verify.py board` | Schematic parts, footprint assignments and all net-to-pad connections agree with the R9 PCB. The six-layer setup and regenerated bench EEPROM match the project. |
| `python tools/ci/verify.py avr` | Both Rust AVR builds link; watchdog and boot scenarios execute the generated HEX. Native CLI staging matches the reference EEPROM byte for byte, and the boot engine installs the candidate and recovers after an interrupted write. |
| `python tools/ci/verify.py analog` | The board-derived ngspice model produces complete traces. Commanded removals obey the reset, clock isolation and rail discharge ordering. Firmware executes against the traces and the 68 sampled phase offsets are checked for premature SAFE indications. |
| [QEMU replay](../simulation/qemu/README.md) | Linux processes two virtual PCIe card swaps, reads both Identify models and preserves the first card's data. The shipping CLI rejects the TI bridge; a test executable exercises the matching route. |

Local AVR builds require PowerShell 7, AVR binutils, Rust nightly-2026-06-01 with rust-src, a stable Rust toolchain, Node.js and avr8js 0.21.0. Set `A7_AVR8JS` to the installed module path. Analog tests also require ngspice. Circuit jobs consume the firmware artifact from the same CI run and save waveform CSVs and the co-simulation JSON report for seven days. Each native software job also saves its tested CLI archive for seven days. The Linux job generates a disposable signing key for the native OpenPGP test. The Windows job exercises the pinned AVRDUDE 8.1 dry-run backend. No update credentials are needed.

The brownout case reports both rail crossing times. In the R9 model, card 3.3 V crosses the low threshold before 1.8 V under forced input collapse. At some normal eject timings, the controller misses the intermediate discharge state and leaves SAFE off. Both behaviors are recorded in the traces. New Fusion DRC, physical voltage/clock waveforms, signal integrity and enclosure compatibility require their respective tools or equipment. [R9 circuit results and assumptions](../simulation/hardware/analog.md)

## Bench enumeration

The manual bench workflow runs on the default branch on a dedicated Linux runner labelled `tomori-a7`, in the `tomori-a7-bench` environment. Register that runner only on a machine attached to the test board. Restrict its access to reviewed code and restrict deployment branches for the environment. The runner account requires read access to the complete upstream and downstream PCI configuration space. Configure its expected unique DSN and card model in the root-owned `/etc/tomori-a7/bench.json`; use JSON `null` for an empty powered-off slot. The workflow reads the selected unit, slot and optional card. It does not stage firmware or change slot power. The hosted jobs can run without any bench runner.
