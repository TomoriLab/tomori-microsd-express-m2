# A7 제어기 현장 업데이트

현장 업데이트용으로 출하한 보드는 UPDI 지그 없이 ATtiny1616 앱을 교체할 수 있도록 설계했다. PCIe 업스트림 브리지를 통해 보드의 SPI EEPROM(U2)에 업데이트 파일을 저장한다. 콜드 부팅 시 Rust 부트로더가 파일을 검증하고 MCU 플래시에 기록한다. microSD Express 카드에는 이미지를 쓰지 않는다.

기존 R9용 단일 앱은 `BOOTEND=0`이며 자체 플래시 기록을 지원하지 않는다. 새 구성을 사용하려면 제조 과정에서 부트로더, 재배치한 앱, 기기별 USERROW 키, 내부 EEPROM 초기 레코드 및 퓨즈를 한 번 준비해야 한다. 기존 보드를 이 구성으로 바꾸는 첫 작업에는 칩에 물리적으로 접근해야 한다. [Microchip ATtiny1616 데이터시트의 NVMCTRL 및 FUSE 절](https://www.microchip.com/content/dam/mchp/documents/MCU08/ProductDocuments/DataSheets/ATtiny1614-16-17-DataSheet-DS40002204A.pdf)

## 사용자가 수행하는 업데이트

아래는 제조 검증을 마친 보드의 Linux 절차다. 호스트에는 제조사의 검증용 공개키와 해당 보드의 서명된 프로필이 필요하다. 저장장치가 사용 중이면 OS에서 안전하게 제거하고 카드를 꺼낸다.

```sh
sudo tomorisdctl list
tomorisdctl firmware inspect update.t7u
sudo tomorisdctl firmware update update.t7u
```

어댑터가 여러 대면 업데이트 명령에 `--device 0000:bb:dd.f` 형식으로 업스트림 BDF를 지정한다. 기본 서브시스템 ID를 사용하는 보드는 공장에서 고유 DSN을 기록하고 같은 기기의 증거 자료를 검증한 뒤 서명 프로필에 `"identity_scheme":"unit-dsn-v1"`을 지정해야 한다. 기본 DSN으로는 기록할 수 없다. 패키지의 SHA-256 조회와 파일 모의 기록은 세 운영체제에서 가능하다.

도구는 브리지와 빈 슬롯을 확인한 뒤 새 이미지와 인증 태그를 EEPROM에 기록하고 다시 읽는다. 이 명령의 성공은 전송 완료를 뜻한다. 이후 보드의 공급 전원을 완전히 끈다. 카드를 뺀 상태에서 전면 꺼내기 버튼을 누른 채 전원을 다시 인가한다. 부트로더가 헤더와 전체 앱의 기기별 인증 태그를 확인한 후 플래시 페이지를 기록하고 다시 읽는다. 업데이트가 끝나면 수락한 버전을 MCU 내부 EEPROM에 기록하고 검증된 앱을 실행한다. 앱이 시작되면 PCIe 링크가 열린다. 제거 완료 LED는 펌웨어 업데이트 표시로 사용하지 않는다.

ORICO에서 이 경로를 사용하려면 PCIe 터널을 통해 내부 브리지 구성 공간에 접근할 수 있고 버튼을 누를 수 있어야 한다. 내부 M.2에서는 실제 슬롯 전원이 꺼져야 한다. 단순 재시작만으로 보조 전원이 꺼지는지는 메인보드에 따라 다르다. ORICO와 내부 슬롯의 정확한 열거 시간 및 실제 전원 재인가 동작은 미검증이다. Windows 장치 관리자와 macOS에서 실행할 기본 업데이트 도구는 이번 구현에 포함되지 않는다.

실제 부트 HEX의 명령어 시뮬레이션에서는 정상 부팅 때 앱 벡터로 넘어가기까지 1.57초가 걸렸다. 이 시간에 스위치 설정과 PCIe 링크 훈련 시간이 추가된다. 호스트가 먼저 슬롯을 조회하면 보드를 발견하지 못할 수 있다. Linux에서 해당 슬롯의 부모 브리지가 살아 있다면 아래처럼 그 브리지의 하위 버스를 다시 검색할 수 있다. `PARENT_BDF`와 `CHILD_BUS`는 실제 시스템에서 확인한 부모 브리지 주소와 하위 버스 주소다. 브리지 재발견은 새 펌웨어 버전 확인과 별개다. [Linux PCI sysfs rescan 정의](https://www.kernel.org/doc/Documentation/ABI/testing/sysfs-bus-pci)

```sh
printf '1\n' | sudo tee "/sys/bus/pci/devices/$PARENT_BDF/pci_bus/$CHILD_BUS/rescan"
```

## 제조 및 배포

출하 전 단위 기기마다 난수 키 하나와 고유 PCI 식별자를 마련한다. 32바이트 키는 해당 MCU의 USERROW와 제조 시스템에만 둔다. 고객에게 배포하는 `.t7u`에는 키를 넣지 않는다. 현장에서는 앱만 바뀌고 부트로더 및 퓨즈는 쓰지 않는다. 서로 다른 두 이미지에 같은 기기의 동일한 릴리스 번호를 사용하지 않는다. [BLAKE2s 키 인증 방식](https://www.rfc-editor.org/rfc/rfc7693)

ATtiny1616의 바이트 주소 0x0000–0x1DFF는 부트 영역(7,680바이트), 0x1E00–0x3FFF는 앱 영역(8,704바이트)이다. 제조 프로필은 `BOOTEND=0x1E`, `APPEND=0x00`, `BODCFG=0x44`, 기본 20 MHz 발진기 설정과 소프트웨어 제어 워치독을 사용한다. BOD는 Active/Idle에서 연속 모드이며 이 레벨의 검출 전압은 대표값 2.6 V, 규격 범위 2.4–2.9 V다. 전원 차단 직전의 쓰기 중단은 부트 복구 경로에서 처리한다. [Microchip ATtiny1616 전기적 특성](https://ww1.microchip.com/downloads/en/DeviceDoc/ATtiny1614-16-17-DataSheet-DS40002204A.pdf#page=510)

저장소 루트에서 아래 명령을 실행한다. `field-boot/build.ps1`은 AVR 타깃용 Rust 툴체인과 GNU AVR binutils를 사용한다. 제조용 명령은 하드웨어를 직접 기록하지 않는다.

```powershell
./work/A7-routing/rust/field-boot/build.ps1
$fw = "work/A7-routing/rust/field-boot/dist"
python tools/field_update/field_image.py new-key --out unit.key
python tools/field_update/field_image.py factory --key-file unit.key --boot "$fw/boot.hex" --app "$fw/app.hex" --release 1 --out baseline.zip
python tools/field_update/field_image.py pack --key-file unit.key --app "$fw/app.hex" --release 2 --out update.t7u
python tools/field_update/field_image.py verify --key-file unit.key update.t7u
```

기본 `factory` 출력은 MCU 플래시와 초기 내부 EEPROM을 포함한다. 공장 검증 기록이 없으면 SPI 주소 프로필을 활성화하지 않는다. 실기 검증을 통과한 단위 기기에는 Linux 제조 환경에서 `factory`에 `--qualified-dsn`과 `--switch-template`를 추가한다. 이때 서명한 프로필과 부트로더 해시, 보존할 자동설정 구간 해시가 일치해야 한다. 기존 16 KiB 스위치 템플릿의 예약 공간에는 주소 검증용 패턴을 설정한다. 검증된 프로필과 정식 보드 식별자는 이 저장소에서 배포하지 않는다. [Linux 호스트 접근 및 제조 검증 절차](host-transport.md)

스위치 데이터시트 §5.3과 §9.3.123–124의 대화형 EEPROM 레지스터 주소 및 주소 폭 표기가 다르다. 잘못된 주소를 사용하면 업데이트 데이터를 스위치 자동 설정 위치에 덮어쓸 수 있다. 이 때문에 호스트에서 실제 PCI 레지스터에 쓰기 전에 제조 검증 결과를 확인한다. MCU에서도 등록된 프로필과 EEPROM의 상·하위 주소 패턴을 확인한다. [Diodes DS43484 §5.3](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf#page=44) · [레지스터 표](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf#page=104)

## 전원 중단 및 복구

**앱 손상 시 강제 복구.** 공장 검증을 거친 보드의 `switch-eeprom.bin`에는 출고 앱 전체와 기기별 BLAKE2s 인증 태그가 들어간다. 카드를 빼고 전원을 완전히 끈다. 전면 꺼내기 버튼을 누른 상태에서 전원을 인가하면 상주 부트로더가 앱을 실행하기 전에 복구 사본을 확인한다. 안정적인 전원과 호스트 리셋 해제가 필요하다. 내부 저널에 수락된 릴리스와 정확히 일치하는 복구 사본이면 손상된 페이지만 다시 기록하고 앱 전체를 재인증한다. 이때 수락 릴리스와 기기 키는 보존된다. 더 높은 릴리스의 유효한 사본이면 정상 업데이트 절차를 따른다.

U2에는 앱 한 벌을 저장하므로 다음 현장 업데이트를 스테이징하면 복구 사본도 교체된다. 기기별 인증을 통과하더라도 수락 버전보다 낮은 패키지로 되돌릴 수 없다. 복구 사본과 앱이 함께 손상됐거나 부트로더·키·저널을 읽을 수 없으면 기기별 제조 백업을 사용하는 서비스 복구가 필요하다. 실행 중에 멈추지만 앱 바이트가 온전한 결함은 같은 릴리스로 복원해도 남는다. 초기 검증 없이 만든 개발용 공장 아카이브에는 SPI 복구 사본이 없다.

호스트는 외부 EEPROM에 쓰는 동안 기존 업데이트 헤더를 무효화하고 새 이미지의 읽기 검증이 끝나면 마지막에 헤더를 확정한다. MCU는 개별 키로 전체 앱을 인증한 뒤에만 첫 페이지를 지운다. 쓰기가 끊겼다면 다음 부팅에서 온전한 스테이징 이미지와 이전 내부 레코드를 사용해 재개할 수 있다. 완료 시에는 두 내부 레코드 중 오래된 쪽을 갱신하고 마지막에 한 바이트의 완료 표시를 쓴다. 검증되지 않은 앱은 실행하지 않는다. 동작 가능한 앱과 외부 복구 이미지가 동시에 유실되면 USB4 또는 M.2 링크만으로 복구할 수 있다는 보장은 없다.

## 재현 시험

실기 키와 PCI 장치 없이 파일 모델로 호스트 전송 및 MCU의 인증·기록·재부팅을 시험한다. 두 릴리스는 동일한 제어기 소스를 GNU AVR 링크 최적화(relaxation) 설정을 달리해 빌드한다. 단위 시험은 잘못된 기기 키, 변조, 버전 되돌리기, 페이지·레코드 기록 중단과 손상된 읽기 결과를 포함한다.

```powershell
./work/A7-routing/rust/field-boot/build.ps1 -ValidationBaseline
cargo test --locked --release --manifest-path work/A7-routing/rust/field-boot/Cargo.toml
python -m unittest discover -v -s tools/field_update
python simulation/field_update/replay.py
```

명령어 수준 시험은 Node.js와 avr8js 0.21.0을 사용한다. `A7_AVR8JS`에 패키지 경로를 지정한 뒤 아래 명령을 실행한다. `PYTHON`은 Python 3 실행 파일 경로로 지정할 수 있다.

```sh
node work/A7-routing/rust/field-boot/tests/target.cjs normal bad-app blank-key alias low-supply update resume real-update
```

실제 AVR HEX 두 개를 비교한 시험에서는 앱 117페이지가 바뀌었다. 정상 기록과 중간 페이지에서의 전원 차단 후 재시도에서 플래시 전체가 목표 이미지와 일치했다. 부트로더 영역과 스위치 자동 설정은 보존됐다. avr8js 0.21.0에 스위치·NVM 동작을 모델링한 명령어 시험에서는 기록, 내부 EEPROM 확정, 새 앱 벡터 진입까지 약 210초가 걸렸다. 이는 클록 스트레칭과 실제 NVM 지연을 제외한 시뮬레이션 시간이다. [두 릴리스의 기록·재개 결과](../../simulation/field_update/replay-result.json) · [AVR 명령어 실행 기록](../../simulation/field_update/avr-results.jsonl)
