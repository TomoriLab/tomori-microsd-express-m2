# Tomori microSD Express M.2

microSD Express 카드를 PCIe Gen3 x1으로 연결하는 6층 M.2 2280 어댑터입니다. ORICO AAGM2-U4 인클로저와 PC 내부 M.2 슬롯을 대상으로 개발 중입니다.

## 하드웨어

Fusion Electronics에서 [A7 R6 보드](work/A7-DRC-repair/A7-DRC-R6.brd)와 [회로도](work/A7-DRC-repair/A7-DRC-R6.sch)를 같은 폴더에서 엽니다. 이 리비전의 [Fusion 검사 기록](work/A7-DRC-repair/R6-results.tsv)에는 오류 43개가 있습니다. 그중 미배선은 28개이며, 별도로 와이어 스텁 경고가 94개 있습니다. 제작 승인 전 상태입니다.

## 슬롯 제어

[제어기 소스](work/A7-routing/)는 PI7C9X3G606GP 스위치와 ATtiny1616을 대상으로 합니다. 꺼내기 버튼으로 호스트에 제거를 요청하고 슬롯 전원 차단 명령, PERST#, REFCLK 제어 상태 및 두 카드 전원 레일의 방전을 확인한 뒤 완료 LED를 켜는 설계입니다. 호스트별 핫스왑 호환성은 확인 중입니다.

[EEPROM 생성기](work/A7-routing/make_eeprom.py)가 만드는 이미지는 벤치 검증용입니다. EEPROM 포맷과 실제 스위치 로딩은 제작 전에 검증해야 합니다.

## Rust 펌웨어

[ATtiny1616 펌웨어](work/A7-routing/rust/)는 I²C 스위치 제어, 꺼내기 승인, 전압 감시, LED와 온도 경보에 따른 Gen3 ↔ Gen2 링크 재훈련을 구현합니다. 주 제어 루프와 주변장치 제어는 Rust로 작성했습니다. 칩의 보호 레지스터 쓰기, 워치독과 클록 주기 기반 지연에는 avr-libc를 사용합니다. 펌웨어는 20 MHz 발진기와 6분주 설정을 전제로 합니다.

Windows에서 ATtiny1616을 지원하는 AVR-GCC와 avr-libc를 준비한 뒤 저장소 루트에서 실행합니다.

```powershell
rustup toolchain install nightly-2026-06-01 --profile minimal --component rust-src
cargo test --locked --manifest-path work/A7-routing/rust/Cargo.toml --lib
./work/A7-routing/rust/build.ps1
```

AVR-GCC가 PATH에 없으면 빌드 스크립트에 `-AvrBin`으로 실행 파일 디렉터리를 지정합니다. 결과물은 [개발용 Intel HEX](work/A7-routing/rust/dist/tomori-a7-attiny1616.hex)입니다. 호스트 테스트와 타깃 빌드를 통과했으며 실기에서의 온도 제어와 전원 차단 타이밍은 미검증입니다.
