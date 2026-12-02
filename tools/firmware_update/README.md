# R9 제어기 펌웨어 업데이트

## 현장용 부트로더까지 손상된 보드 복구

`python tools/firmware_update/updi.py inspect --port COM7`은 MCU 플래시가 손상돼도 실리콘 일련번호와 퓨즈 프로필을 읽는다. `profile`이 `field-boot`인지 확인하고 일련번호를 해당 기기의 정비 기록과 대조한다. 이때 표시되는 `before_sha256`은 현재 읽은 플래시 해시다. 복구에 사용할 해시는 정상 백업을 만들 때 보관한 정비 기록에서 가져온다.

현장용 ATtiny1616의 부트로더와 앱이 모두 손상돼도 UPDI 서비스는 MCU 코드나 PCIe 열거 없이 시작한다. R9에서는 U40의 PA0/UPDI 19번 랜드와 GND에 접촉한다. 전원을 끄고 카드를 뺀 뒤 호스트에서 분리해 3.3 V 단일 전원으로 대상 보드를 구동한다. VTREF가 있는 서비스 커넥터에서는 VTREF를 전압 감지 입력으로 사용한다. 프로그래머의 전원 출력은 연결하지 않는다. 이 절차는 정상 저전압 UPDI 모드에서 사용한다.

정상 동작 중인 보드의 각 새 승인 릴리스에 대해 일련번호, 공장에서 보관한 7,680바이트 부트 영역 SHA-256, 해당 기기의 최신 백업을 사용한다. 백업 도구는 원본 부트 해시와 내부 EEPROM의 최신 승인 레코드를 대조하고 MCU의 키로 앱 인증을 확인한 후 16 KiB 플래시 파일을 새로 만든다. 출력한 `before_sha256`은 일련번호와 함께 신뢰할 수 있는 별도 정비 기록에 보관한다. 백업 파일에는 USERROW 키가 포함되지 않는다.

```sh
python tools/firmware_update/updi.py field-backup --port "$PORT" --serial "$MCU_SERIAL" \
    --boot-sha256 "$FACTORY_BOOT_SHA256" --out accepted-flash.bin
python tools/firmware_update/updi.py field-restore --port "$PORT" --serial "$MCU_SERIAL" \
    --image accepted-flash.bin --sha256 "$SAVED_FLASH_SHA256"
```

`field-restore`는 7,680바이트 부트 영역과 나머지 8,704바이트 앱을 함께 기록한다. 같은 UPDI 접속에서 대상 서명, 10바이트 MCU 일련번호, 잠금, 현장용 퓨즈, 최신 저널과 키 인증을 대조한 후 기록 데이터를 보낸다. 완료 시 16 KiB 전체 플래시를 공급한 이미지와 대조하고 내부 EEPROM, USERROW, 퓨즈, 잠금 및 식별 영역을 작업 전과 대조한다. 플래시 기록 도중 전원이 끊겨도 이 영역들이 유지됐으면 같은 명령으로 다시 시작할 수 있다.

정확한 승인 이미지와 신뢰할 해시가 없거나 저널·키·퓨즈가 손상됐거나 UPDI가 비활성화된 기기는 이 경로에서 기록할 수 없다. 잠긴 칩의 잠금 해제와 칩 지우기는 개별 키와 승인 이력에 영향을 주므로 별도의 제조 재프로비저닝 대상이다. 실제 프로그래머와 보드에서의 접촉 및 복구는 미검증이다. 자동 시험은 AVRDUDE 8.1 `dryrun`에서 부트와 앱을 모두 0으로 덮은 모의 칩을 복구한다.

## 개발용 단일 앱

이 도구는 ATtiny1616(U40)을 UPDI 지그에 연결해 R9 Rust 개발용 이미지를 기록한다. 대상 기기의 서명, 일련번호, 잠금 상태, 퓨즈 프로필과 기존 플래시 해시를 확인한 같은 프로그래머 세션에서 쓰기를 시작한다. 칩 지우기, 잠금 해제 및 퓨즈 변경 명령을 요청하지 않는다. 기록 후 16 KiB 전체 플래시와 EEPROM, USERROW, 퓨즈, 잠금 상태 및 식별 정보를 다시 읽어 대조한다. 스위치 설정용 외부 EEPROM(U2)은 별도 부품이다. [ATtiny1616 데이터시트](https://www.microchip.com/content/dam/mchp/documents/MCU08/ProductDocuments/DataSheets/ATtiny1614-16-17-DataSheet-DS40002204A.pdf) · [AVRDUDE 8.1 옵션](https://avrdudes.github.io/avrdude/8.1/avrdude_4.html)

## 지그 연결

R10은 앞면에 JDBG 포고 패드가 있다. 1번은 타깃 전압 감지(VTREF), 2번은 GND, 3번은 UPDI다. VTREF는 R79(10 kΩ)를 통해 연결된다. 정비 전원은 기판의 M.2 입력으로 공급한다. [R10 앞면 패드 위치](../../hardware/A7/service/Tomori-A7-R10-UPDI.png)

조립 전에는 20핀 VQFN용 지그에서 MCU에 3.3 V를 공급한다. 프로그래머와 공통 GND를 연결하고 3.3 V 로직의 단선 serialUPDI를 PA0에 연결한다. 한 번에 전원 하나만 사용한다. 조립한 보드는 PC와 인클로저에서 분리하고 카드를 뺀 상태에서 서비스한다. 지그 전원을 끈 상태에서 프로브를 고정한 뒤 보드의 정상 M.2 입력을 통해 3.3 V를 공급한다. 프로그래머의 타깃 전원 출력은 분리한다. UPDI 접속 시 제어기가 리셋되어 동작 중인 슬롯에 영향을 줄 수 있다. [Microchip UPDI 연결](https://onlinedocs.microchip.com/oxy/GUID-DDB0017E-84E3-4E77-AAE9-7AC4290E5E8B-en-US-4/GUID-4D88049D-94FD-427B-8C9B-FF741FEA685B_2.html) · [AVRDUDE SerialUPDI 회로](https://avrdudes.github.io/avrdude/8.1/avrdude_23.html)

R9에는 UPDI 커넥터나 테스트 패드가 없다. 후면 U40의 19번 납땜 랜드는 0.40 mm 피치이며 공칭 패키지 밖의 구리 면적은 약 0.20 × 0.40 mm다. 조립 후 현미경 프로브 접촉 가능 여부는 솔더 필릿, 마스크, 실장 위치에 따라 달라진다. 조립된 실물에서의 접촉과 기록은 미검증이다. [후면 위치도](../../hardware/A7/service/Tomori-A7-R9-UPDI.png) · [Microchip 패키지 도면](https://ww1.microchip.com/downloads/en/DeviceDoc/20L_VQFN_3x3x0_9mm_REB_C04-21380a.pdf)

## 확인, 기록 및 복구

기존 단일 앱 보드의 `program`과 `recover`에는 정비 기록의 해시와 일치하는 [R9 고정 이미지](images/r9-standalone.hex)를 사용한다. 현장용 부트로더 보드 복구에는 기기별로 인증한 백업을 사용한다.

저장소 루트에서 Python 3와 AVRDUDE 8.1을 사용한다. 아래 PowerShell에서 COM7을 지그의 실제 포트로 바꾼다. Linux와 macOS는 `/dev/tty…` 또는 `/dev/cu.…` 포트를 사용할 수 있다. `--avrdude`를 지정할 때는 하위 명령 앞에 둔다.

```powershell
python tools/firmware_update/updi.py check
python tools/firmware_update/updi.py inspect --port COM7
```

`inspect`가 출력한 `serial`과 `before_sha256`을 확인한다. 기록할 때 이 두 값을 지정하고 MCU별로 아직 존재하지 않는 백업 디렉터리를 선택한다. 다음 예시는 PowerShell에서 해당 값을 입력받는다.

```powershell
$chipSerial = Read-Host 'ATtiny1616 serial from inspect'
$oldFlash = Read-Host 'Original full flash SHA-256 from inspect'
$backupDir = "R9-backup-$chipSerial"
python tools/firmware_update/updi.py program --port COM7 --serial $chipSerial --from-sha256 $oldFlash --backup $backupDir
```

원본 플래시는 16 KiB이며 백업에는 기기별 사용자 메모리도 포함된다. 작업 결과의 `verified_flash_sha256`이 다음 값과 일치하면 전체 플래시 읽기 검증까지 성공한 것이다. 이 해시는 7,608바이트 프로그램의 뒤를 지워진 값 `0xff`로 채운 전체 16 KiB의 SHA-256이다.

```text
6f4d6b50790d507ec82b0e661ac2b208cdde5946e2f377361e8729713772fdb2
```

기록 중 전원이나 접촉이 끊긴 경우 전원과 지그를 복구한 뒤 동일한 칩과 원래 백업으로 재시도한다. `recover`는 백업 메타데이터 및 기기별 비플래시 영역을 확인하고 현재 버전을 다시 기록한다. 이전 버전으로 되돌리는 명령은 제공하지 않는다. 이 프로필은 제조 기본 퓨즈 중 정의된 비트를 검사하며 BOD는 꺼져 있다. UPDI에 다시 접속할 수 있어야 복구할 수 있다.

```powershell
python tools/firmware_update/updi.py recover --port COM7 --serial $chipSerial --backup $backupDir
```

## 검증 범위

AVRDUDE 8.1의 `dryrun`과 Python 단위 시험에서 정상 기록, 손상된 중간 상태에서 재기록, 일련번호·기존 해시·퓨즈·백업 불일치 차단, EEPROM과 USERROW 보존을 검사한다. 지그의 직렬 파형, 전원 중단 순간의 실리콘 동작, 실제 PC 또는 ORICO를 통한 업데이트는 시험하지 않았다.

```powershell
$env:A7_AVRDUDE = (Get-Command avrdude).Source
python -m unittest discover -v -s tools/firmware_update
```

기존 R9의 `BOOTEND=0` 프로필에서는 MCU가 자신의 플래시를 다시 쓸 수 없다. 카드 쪽 NVMe 펌웨어 명령은 삽입한 카드의 컨트롤러로 전달된다. [현장 업데이트용 구성](../field_update/README.md)은 공장에서 별도 Rust 부트로더를 설치하고 앱을 재배치한다. 두 프로필의 플래시 배치와 퓨즈가 다르므로 이 UPDI 도구는 현장 업데이트 프로필로 설정된 칩의 기록을 거부한다. [Microchip ATtiny1616 데이터시트](https://www.microchip.com/content/dam/mchp/documents/MCU08/ProductDocuments/DataSheets/ATtiny1614-16-17-DataSheet-DS40002204A.pdf) · [Diodes EEPROM 제어 레지스터](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf#page=104)
