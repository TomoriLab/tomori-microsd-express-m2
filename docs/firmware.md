# ATtiny1616 펌웨어와 시뮬레이션

슬롯 제어기는 ATtiny1616에서 실행되는 Rust 펌웨어다. 리셋·인터럽트 벡터, I²C, ADC, 제거 완료 LED, 워치독, 온도 경보에 따른 PCIe Gen3 ↔ Gen2 전환을 구현한다. 리셋 시 레지스터 초기화, 예기치 않은 인터럽트 처리, 워치독의 `WDR` 명령에는 Rust 인라인 어셈블리를 사용한다. 클록은 20 MHz 발진기를 6분주한다. 온도 제어와 전원 차단 타이밍은 실물 검증 항목이다. [펌웨어 디렉터리](../work/A7-routing/rust/) · [제어기 소스](../work/A7-routing/rust/src/)

R11에서 카드 제거 요청이 대기 중일 때 호스트의 전원 ON 판독값과 이후 ADC 전압이 어긋나면 펌웨어가 명령과 전압을 한 번 다시 읽는다. 3.3 V 차단은 슬롯 회로가 수행한다. 펌웨어는 PERST#과 REFCLK가 차단되고 1.8 V가 먼저 방전됐는지 확인한다. 이후 두 레일이 모두 방전 기준(ADC 코드 8 미만, 공칭 약 39 mV)을 8회 연속 충족해야 한다. 첫 점등 직전에 호스트 슬롯 상태와 전압을 다시 읽고 제거 완료 LED를 켠다. [슬롯 회로](hardware.md#카드-제거-순서) · [LED 판정 코드](../work/A7-routing/rust/src/logic.rs) · [제거 시뮬레이션](testing.md#user-removal-and-reinsertion)

## Windows에서 빌드

PowerShell 7과 AVR GNU Binutils의 `avr-ld`, `avr-objcopy`, `avr-nm`, `avr-size`를 준비하고 저장소 루트에서 실행한다.

```powershell
rustup toolchain install nightly-2026-06-01 --profile minimal --component rust-src
cargo test --locked --manifest-path work/A7-routing/rust/Cargo.toml
./work/A7-routing/rust/build.ps1
```

Binutils가 `PATH`에 없으면 빌드 스크립트의 `-AvrBin` 인수로 실행 파일 디렉터리를 지정한다. 스크립트는 Rust 오브젝트와 Rust 컴파일러 내장 라이브러리를 직접 링크하고 링크 입력과 미해결 심볼을 검사한다. 생성한 Intel HEX의 모든 플래시 바이트를 ELF와 대조한다. [개발용 Intel HEX](../work/A7-routing/rust/dist/tomori-a7-attiny1616.hex)

## 업데이트와 복구

지그 없는 현장 업데이트를 사용하려면 제조 시 Rust 부트로더와 기기별 키를 넣어야 한다. Linux 전송기는 카드 슬롯이 비었는지 확인한 뒤 보드의 SPI EEPROM에 이미지를 기록한다. 사용자가 전면 꺼내기 버튼을 누른 채 전원을 다시 인가하면 부트로더가 이미지를 인증하고 앱을 설치한다. 실물 기기에 쓰려면 스위치 EEPROM 접근 방식과 기기 식별자를 확인한 공장 검증 기록이 필요하다. CLI는 패키지 형식을 검증한 뒤 Linux 장치와 파일 기반 EEPROM 모델에 같은 기록·재판독 절차를 사용한다. [현장 업데이트 절차](../tools/field_update/README.md) · [패키지 검증](../tools/tomorisdctl/src/firmware/package.rs) · [EEPROM 모델](../tools/tomorisdctl/src/firmware/image.rs) · [기록·재판독 구현](../tools/tomorisdctl/src/firmware.rs)

기존 단일 앱을 탑재한 R9의 UPDI 서비스 도구는 대상 칩과 현재 플래시를 확인하고 원본을 백업한 뒤 쓰기 결과를 대조한다. R9 조립 후에는 U40의 PA0/UPDI가 후면 19번 납땜 랜드에 있어 현미경 프로브가 필요하다. 실물 접촉성은 미검증이다. [R9 UPDI 서비스 도구](../tools/firmware_update/README.md) · [R10 서비스 패드](../hardware/A7/service/R10-UPDI.md)

## 회귀 시험과 시뮬레이션

Node.js와 avr8js 0.21.0을 준비하고 `A7_AVR8JS`에 설치된 패키지 경로를 지정하거나 Node의 모듈 검색 경로에 둔다. 다음 시험은 실제 Rust 빌드의 HEX로 리셋과 인터럽트 벡터 31개, 지연 시간, I²C 클록 지연 중 열 제어 및 완료 LED 동작을 검사한다. [HEX 시험 소스](../work/A7-routing/rust/src/tests/watchdog_timing.cjs)

```powershell
node work/A7-routing/rust/src/tests/watchdog_timing.cjs work/A7-routing/rust/dist/tomori-a7-attiny1616.hex work/A7-routing/a7_eeprom_bench_only.bin
```

ngspice 전원 모델은 기판 파일에서 읽은 회로와 부품값에 부하·고장 조건을 적용한다. 저장소 루트에서 다음 명령으로 R11 파형을 생성한다. [기판값 추출](../simulation/hardware/board_model.py) · [부하·고장 조건](../simulation/hardware/scenarios.py)

```powershell
python simulation/hardware/run.py outputs/r11/waveforms
```

과거 R9 회로·펌웨어 연동 시험에서는 정상 제거 중 제어기가 두 레일 사이의 방전 상태를 놓치면 완료 LED가 켜지지 않았다. 입력 급락 시에는 두 레일의 방전 순서가 역전됐다. R11의 보드 파형 및 실제 HEX로 재현한 제거 시험은 검증 문서에서 확인할 수 있다. [전원 모델과 리비전별 결과](../simulation/hardware/analog.md) · [R11 시험 결과](testing.md#user-removal-and-reinsertion)

Linux/QEMU 시험에서 게스트는 각 제거 요청 전에 쓰기를 동기화하고 ext4 마운트를 해제한 뒤 블록 버퍼를 플러시한다. 그다음 하네스가 가상 꺼내기 버튼 이벤트를 발생시키면 Linux가 슬롯 전원을 차단한다. 원래 카드를 다시 삽입하면 게스트가 읽기 전용으로 마운트해 파일의 SHA-256을 대조한다. 보드의 LED와 전원 파형은 별도의 회로·펌웨어 시뮬레이션에서 검증한다. [Linux/QEMU 실험](../simulation/qemu/README.md) · [게스트 실행 절차](../simulation/qemu/guest-init.sh)

GitHub Actions에서는 Ubuntu 26.04, Windows, macOS의 CLI·펌웨어 검사와 회로도·PCB 연결 비교, AVR 명령어 실행, 전원 파형 시험도 수행한다. [운영체제별 모델명 식별](pci-device-name.md) · [CI와 로컬 시험](testing.md)
