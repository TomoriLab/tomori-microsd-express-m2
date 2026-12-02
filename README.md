# Tomori microSD Express M.2

Rust CLI `tomorisdctl list`는 연결된 PCIe 스위치의 포트 구성을 검사해 어댑터 이름 **Tomori microSD Express M.2**와 삽입한 카드 모델을 표시한다. 경로를 미리 등록할 필요가 없다. [CLI 사용법과 운영체제별 식별 범위](docs/pci-device-name.md)

PR마다 Ubuntu 26.04, Windows, macOS에서 CLI와 펌웨어를 시험한다. 회로도·PCB 연결 비교, AVR 명령어 실행, 전원 파형 시뮬레이션과 QEMU 카드 교체도 GitHub Actions에서 실행한다. [시험 항목과 로컬 실행 방법](docs/testing.md)

microSD Express 카드를 PCIe Gen3 x1으로 연결하는 6층 M.2 2280 어댑터입니다. ORICO AAGM2-U4 인클로저와 PC 내부 M.2 슬롯을 대상으로 개발 중입니다.

PCIe 장치 목록에는 PI7C9X3G606GP 브리지와 카드의 NVMe 컨트롤러가 각각 열거됩니다. ATtiny1616은 관리용 I²C에 연결됩니다. 디스크 모델 문자열은 카드가 제공하는 NVMe Identify Controller의 MN 필드에서 옵니다. 브리지의 A8h는 숫자형 서브시스템 식별자를 담습니다. 현재 하드웨어에서 펌웨어만으로 운영체제의 기본 디스크 이름을 `Tomori microSD Express M.2`로 설정하는 경로는 없습니다. 어댑터 이름을 호스트에서 매핑하려면 정식으로 사용할 수 있는 서브시스템 ID와 운영체제별 매핑이 필요합니다. [NVMe Identify Controller](https://nvmexpress.org/wp-content/uploads/NVMe-NVM-Express-2.0a-2021.07.26-Ratified.pdf#page=150) · [Windows PCI 식별자](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/identifiers-for-pci-devices)

## 하드웨어

R11은 호스트가 슬롯 전원과 클록을 차단하면 3.3 V를 잠시 유지해 ATtiny1616이 1.8 V 방전을 먼저 관측할 시간을 확보합니다. 호스트가 다시 전원을 요청하면 Q45가 앞면의 제거 완료 LED를 소등합니다. 입력 급락 시에는 별도 방전 경로가 1.8 V 레일을 방전합니다. [R11 보드](hardware/A7/Tomori-A7-R11.brd) · [R11 회로도](hardware/A7/Tomori-A7-R11.sch) · [시험 조건](docs/testing.md#user-removal-and-reinsertion)

제거 시뮬레이션에서는 68개 시간 조건에서 R11이 모두 교체를 완료했습니다. R10의 기존 펌웨어와 회로를 함께 시험했을 때는 같은 68개 조건 중 15개에서 완료했습니다. R10의 Fusion DRC는 오류·경고·미배선 모두 0개였습니다. [R10 Fusion DRC 기록](hardware/A7/Tomori-A7-R10.drc.tsv) · [서비스 패드 위치](hardware/A7/service/Tomori-A7-R10-UPDI.png)

Fusion Electronics에서는 같은 리비전의 보드와 회로도를 한 폴더에서 엽니다. R11의 회로도와 PCB에서 부품 177개와 연결된 단자 650개가 일치합니다. [실장 전 앞면](hardware/A7/previews/Tomori-A7-R11-bare-front.png) · [실장 전 뒷면](hardware/A7/previews/Tomori-A7-R11-bare-back.png) · [실장 후 앞면](hardware/A7/previews/Tomori-A7-R11-assembled-front.png) · [실장 후 뒷면](hardware/A7/previews/Tomori-A7-R11-assembled-back.png)

| Fusion 전체 DRC | 오류 합계 | 그중 미배선 | 경고 |
|---|---:|---:|---:|
| [R6 기준 설계](work/A7-DRC-repair/R6-results.tsv) | 43 | 28 | 94 |
| [R7 중간 검토본](hardware/A7/Tomori-A7-R7.drc.tsv) | 10 | 2 | 102 |
| [R9 배선 검토본](hardware/A7/Tomori-A7-R9.drc.tsv) | 0 | 0 | 0 |
| [R10 서비스 포트 검토본](hardware/A7/Tomori-A7-R10.drc.tsv) | 0 | 0 | 0 |
| [R11 전원·제거 회로 검토본](hardware/A7/Tomori-A7-R11.drc.tsv) | 0 | 0 | 0 |

R7의 나머지 오류 8개는 카드 소켓의 비아 금지 영역에서 발생했습니다. 경고 102개는 와이어 스텁입니다.

R9에서 Fusion 2706.1.17 전체 DRC를 두 번 실행했습니다. 승인 처리한 위반은 0개입니다. `CARD_TX`, `SW_TX0`, `P0_TX`의 쌍내 평면 배선 길이 차이는 각각 0.001 mm 미만입니다. 이 값은 패키지와 비아 배럴의 전파 지연을 제외합니다. 임피던스와 Gen3 신호 품질은 제작 적층과 튜닝 구간을 포함한 별도 검증이 필요합니다.

Fusion에서 검사할 2D 보드를 열고 Preferences → General → API에서 로컬 MCP 서버를 켭니다. 검사 도구는 현재 열린 보드를 내보내 입력 XML과 대조합니다. 종료 코드는 통과 시 0, 위반 발견 시 1, 입력 확인이나 검사 실패 시 2입니다.

```powershell
python tools/fusion_drc.py hardware/A7/Tomori-A7-R11.brd hardware/A7/Tomori-A7-R11.drc.tsv
```

## 슬롯 제어

[제어기 소스](work/A7-routing/rust/src/)는 PI7C9X3G606GP 스위치와 ATtiny1616을 대상으로 합니다. 꺼내기 버튼으로 호스트에 제거를 요청하고 슬롯 전원 차단 명령, PERST#, REFCLK 제어 상태 및 두 카드 전원 레일의 방전을 확인한 뒤 완료 LED를 켜는 설계입니다. 호스트별 핫스왑 호환성은 확인 중입니다.

R11에서는 호스트 슬롯 명령을 읽는 사이 전압이 떨어지면 펌웨어가 명령과 전압을 한 번 다시 읽습니다. 호스트의 차단 승인, 리셋과 클록 차단, 1.8 V의 선행 방전 및 두 전압의 연속 방전 판정을 거쳐 LED를 켭니다. 전원이 다시 인가될 때의 경합 시험은 사용자가 카드를 뽑는 시점까지 LED를 확인한다고 가정합니다. ORICO AAGM2-U4와 PC 내부 슬롯에서 운영체제가 승인하는 시점과 실제 카드에 대한 호환성은 실물 검증 항목입니다. [시뮬레이션과 실물 시험 범위](docs/testing.md)

[EEPROM 생성기](work/A7-routing/make_eeprom.py)는 16 KiB 벤치용 이미지를 만듭니다. `PORTCFG = 101`로 선택된 P0·P1·P4·P5·P6·P7의 링크 기능 레지스터에 ASPM 지원값 `00b`를 기록하며, 카드가 연결된 P1에만 슬롯 기능을 설정합니다. 데이터시트 표 5-9는 16비트 서명과 레코드의 하위·상위 워드 순서를 정의합니다. 워드 안의 바이트 순서, 헤더를 포함한 60바이트 길이 해석, EEPROM 레지스터 주소의 DWORD 단위 인코딩은 제조사 검증 이미지 또는 실제 칩 자동 로드와 레지스터 판독으로 확인해야 합니다. [Diodes DS43484 Rev 5-2, §§5.1·5.3·9.3.45](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf)

## Rust 펌웨어

[ATtiny1616 펌웨어](work/A7-routing/rust/)의 전체 실행 소스는 Rust입니다. 리셋과 인터럽트 벡터부터 I²C, ADC, LED, 워치독, 온도 경보에 따른 Gen3 ↔ Gen2 전환까지 포함합니다. 리셋 시 레지스터 초기화, 예기치 않은 인터럽트 처리 및 워치독의 `WDR` 명령에는 Rust 인라인 어셈블리를 사용합니다. 클록 설정은 20 MHz 발진기와 6분주입니다.

Windows에서 AVR GNU Binutils의 `avr-ld`, `avr-objcopy`, `avr-nm`, `avr-size`를 준비한 뒤 저장소 루트에서 실행합니다. 바이너리는 Rust 오브젝트와 Rust 컴파일러 내장 라이브러리를 직접 링크합니다.

```powershell
rustup toolchain install nightly-2026-06-01 --profile minimal --component rust-src
cargo test --locked --manifest-path work/A7-routing/rust/Cargo.toml
./work/A7-routing/rust/build.ps1
```

Binutils가 PATH에 없으면 빌드 스크립트에 `-AvrBin`으로 실행 파일 디렉터리를 지정합니다. 스크립트는 링크 입력과 미해결 심볼을 확인하고 [개발용 Intel HEX](work/A7-routing/rust/dist/tomori-a7-attiny1616.hex)의 모든 플래시 바이트를 ELF와 대조합니다. 실기에서의 온도 제어와 전원 차단 타이밍은 미검증입니다.

기존 단일 앱을 탑재한 R9의 [UPDI 서비스 도구](tools/firmware_update/README.md)는 대상 칩과 기존 플래시를 확인한 뒤 원본을 백업하고 쓰기 결과를 대조합니다. 조립 후에는 U40의 PA0/UPDI가 후면 19번 납땜 랜드에만 있어 현미경 프로브 접촉이 필요하며 실물 접촉성은 미검증입니다.

[지그 없는 현장 업데이트](tools/field_update/README.md)는 제조 때 별도 Rust 부트로더와 기기별 키를 넣는 구성입니다. Linux 전송기가 빈 보드의 SPI EEPROM에 이미지를 저장하면 다음 콜드 부팅에서 제어기가 인증하고 앱을 기록합니다. 실물 쓰기를 허용하려면 스위치 EEPROM 접근 방식과 기기 식별자를 확인한 공장 검증 기록이 필요합니다.

[HEX 회귀 테스트](work/A7-routing/rust/src/tests/watchdog_timing.cjs)는 Node.js와 avr8js 0.21.0을 사용합니다. `A7_AVR8JS`에 설치된 패키지 경로를 지정하거나 Node의 일반 모듈 경로에 패키지를 둡니다. 리셋과 인터럽트 벡터 31개, 지연 시간, I²C 클록 지연 중 열 제어 및 완료 LED 동작을 검사합니다.

```powershell
node work/A7-routing/rust/src/tests/watchdog_timing.cjs work/A7-routing/rust/dist/tomori-a7-attiny1616.hex work/A7-routing/a7_eeprom_bench_only.bin
```

## 호스트 및 전원 시뮬레이션

CLI의 업데이트 패키지 형식은 [package.rs](tools/tomorisdctl/src/firmware/package.rs)에서 검증한다. 실제 Linux 장치와 [파일 기반 EEPROM 모델](tools/tomorisdctl/src/firmware/image.rs)은 같은 [기록·재판독 절차](tools/tomorisdctl/src/firmware.rs)를 사용한다. 전원 시뮬레이션은 [기판에서 읽은 회로와 부품값](simulation/hardware/board_model.py)에 [부하·고장 조건](simulation/hardware/scenarios.py)을 적용한다. R11 전원 파형은 `python simulation/hardware/run.py outputs/r11/waveforms`로 생성한다.

[Linux/QEMU 실험](simulation/qemu/README.md)에서 사용이 끝난 파일시스템을 마운트 해제한 뒤 버튼 이벤트, 슬롯 전원 차단 명령, 재삽입 및 데이터 해시 일치를 확인했습니다. [어댑터 제품명 검토](docs/pci-device-name.md)는 세 운영체제에서 표시할 수 있는 이름과 Linux 게스트에서 재현한 범위를 설명합니다.

[회로·펌웨어 연동 실험](simulation/hardware/analog.md)에서는 R9 배선과 부품값으로 만든 ngspice 파형을 실제 Rust 빌드의 AVR 명령어 모델에 입력했습니다. 정상 제거에서도 제어기가 중간 방전 상태를 놓치면 완료 LED가 꺼진 채 남습니다. 입력 전원 급락 조건에서는 두 레일의 방전 순서가 역전됐습니다.
