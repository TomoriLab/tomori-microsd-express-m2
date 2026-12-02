# Tomori microSD Express M.2

microSD Express 카드를 PCIe Gen3 x1으로 연결하는 6층 M.2 2280 어댑터입니다. ORICO AAGM2-U4 인클로저와 PC 내부 M.2 슬롯을 대상으로 개발 중입니다.

## 하드웨어

Fusion Electronics에서 [R9 보드](hardware/A7/Tomori-A7-R9.brd)와 [R9 회로도](hardware/A7/Tomori-A7-R9.sch)를 같은 폴더에 두고 엽니다. 부품 157개와 넷에 할당한 단자 593개가 일치합니다. [실장 전·후 앞뒷면 PNG](hardware/A7/previews/)는 동일한 보드에서 생성했습니다.

| Fusion 전체 DRC | 오류 합계 | 그중 미배선 | 경고 |
|---|---:|---:|---:|
| [R6 기준 설계](work/A7-DRC-repair/R6-results.tsv) | 43 | 28 | 94 |
| [R7 중간 검토본](hardware/A7/Tomori-A7-R7.drc.tsv) | 10 | 2 | 102 |
| [R9 배선 검토본](hardware/A7/Tomori-A7-R9.drc.tsv) | 0 | 0 | 0 |

R7의 나머지 오류 8개는 카드 소켓의 비아 금지 영역에서 발생했습니다. 경고 102개는 와이어 스텁입니다.

R9에서 Fusion 2706.1.17 전체 DRC를 두 번 실행했습니다. 승인 처리한 위반은 0개입니다. `CARD_TX`, `SW_TX0`, `P0_TX`의 쌍내 평면 배선 길이 차이는 각각 0.001 mm 미만입니다. 이 값은 패키지와 비아 배럴의 전파 지연을 제외합니다. 임피던스와 Gen3 신호 품질은 제작 적층과 튜닝 구간을 포함한 별도 검증이 필요합니다.

Fusion의 Preferences → General → API에서 로컬 MCP 서버를 켠 뒤 같은 검사를 재현할 수 있습니다.

```powershell
python tools/fusion_drc.py hardware/A7/Tomori-A7-R9.brd hardware/A7/Tomori-A7-R9.drc.tsv
```

## 슬롯 제어

[제어기 소스](work/A7-routing/)는 PI7C9X3G606GP 스위치와 ATtiny1616을 대상으로 합니다. 꺼내기 버튼으로 호스트에 제거를 요청하고 슬롯 전원 차단 명령, PERST#, REFCLK 제어 상태 및 두 카드 전원 레일의 방전을 확인한 뒤 완료 LED를 켜는 설계입니다. 호스트별 핫스왑 호환성은 확인 중입니다.

[EEPROM 생성기](work/A7-routing/make_eeprom.py)는 16 KiB 벤치용 이미지를 만듭니다. `PORTCFG = 101`로 선택된 P0·P1·P4·P5·P6·P7의 링크 기능 레지스터에 ASPM 지원값 `00b`를 기록하며, 카드가 연결된 P1에만 슬롯 기능을 설정합니다. 데이터시트 표 5-9는 16비트 서명과 레코드의 하위·상위 워드 순서를 정의합니다. 워드 안의 바이트 순서, 헤더를 포함한 60바이트 길이 해석, EEPROM 레지스터 주소의 DWORD 단위 인코딩은 제조사 검증 이미지 또는 실제 칩 자동 로드와 레지스터 판독으로 확인해야 합니다. [Diodes DS43484 Rev 5-2, §§5.1·5.3·9.3.45](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf)

## Rust 펌웨어

[ATtiny1616 펌웨어](work/A7-routing/rust/)는 I²C 스위치 제어, 꺼내기 승인, 전압 감시, LED와 온도 경보에 따른 Gen3 ↔ Gen2 링크 재훈련을 구현합니다. 주 제어 루프와 주변장치 제어는 Rust로 작성했습니다. 칩의 보호 레지스터 쓰기, 워치독과 클록 주기 기반 지연에는 avr-libc를 사용합니다. 펌웨어는 20 MHz 발진기와 6분주 설정을 전제로 합니다.

Windows에서 ATtiny1616을 지원하는 AVR-GCC와 avr-libc를 준비한 뒤 저장소 루트에서 실행합니다.

```powershell
rustup toolchain install nightly-2026-06-01 --profile minimal --component rust-src
cargo test --locked --manifest-path work/A7-routing/rust/Cargo.toml --lib
./work/A7-routing/rust/build.ps1
```

AVR-GCC가 PATH에 없으면 빌드 스크립트에 `-AvrBin`으로 실행 파일 디렉터리를 지정합니다. 결과물은 [개발용 Intel HEX](work/A7-routing/rust/dist/tomori-a7-attiny1616.hex)입니다. 호스트 테스트와 타깃 빌드를 통과했으며 실기에서의 온도 제어와 전원 차단 타이밍은 미검증입니다.

U40의 PA0/UPDI(19번 패드)는 이 설계에서 외부로 배선되지 않았습니다. 조립 전 ATtiny1616에 펌웨어를 기록해야 합니다.

[워치독 회귀 테스트](work/A7-routing/rust/src/tests/watchdog_timing.cjs)는 실제 HEX 명령을 avr8js 0.21.0으로 실행합니다. 로컬 모델에서 각 I²C 클록 에지에 8회의 추가 대기가 발생하면 설정에 약 270 ms가 걸렸습니다. 설정 중에는 완료한 트랜잭션마다 워치독을 갱신합니다. 주소 NACK 또는 SCL 고정 시에는 링크가 닫힌 상태로 재시도합니다.
