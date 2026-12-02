# R9 제어기 펌웨어 업데이트

이 도구는 ATtiny1616(U40)을 UPDI 지그에 연결해 R9 Rust 개발용 이미지를 기록한다. 대상 기기의 서명, 일련번호, 잠금 상태, 퓨즈 프로필과 기존 플래시 해시를 확인한 같은 프로그래머 세션에서 쓰기를 시작한다. 칩 지우기, 잠금 해제 및 퓨즈 변경 명령을 요청하지 않는다. 기록 후 16 KiB 전체 플래시와 EEPROM, USERROW, 퓨즈, 잠금 상태 및 식별 정보를 다시 읽어 대조한다. 스위치 설정용 외부 EEPROM(U2)은 별도 부품이다. [ATtiny1616 데이터시트](https://www.microchip.com/content/dam/mchp/documents/MCU08/ProductDocuments/DataSheets/ATtiny1614-16-17-DataSheet-DS40002204A.pdf) · [AVRDUDE 8.1 옵션](https://avrdudes.github.io/avrdude/8.1/avrdude_4.html)

## 지그 연결

조립 전에는 20핀 VQFN용 지그에서 MCU에 3.3 V를 공급한다. 프로그래머와 공통 GND를 연결하고 3.3 V 로직의 단선 serialUPDI를 PA0에 연결한다. 한 번에 전원 하나만 사용한다. 조립한 보드는 PC와 인클로저에서 분리하고 카드를 뺀 상태에서 서비스한다. 지그 전원을 끈 상태에서 프로브를 고정한 뒤 보드의 정상 M.2 입력을 통해 3.3 V를 공급한다. 프로그래머의 타깃 전원 출력은 분리한다. UPDI 접속 시 제어기가 리셋되어 동작 중인 슬롯에 영향을 줄 수 있다. [Microchip UPDI 연결](https://onlinedocs.microchip.com/oxy/GUID-DDB0017E-84E3-4E77-AAE9-7AC4290E5E8B-en-US-4/GUID-4D88049D-94FD-427B-8C9B-FF741FEA685B_2.html) · [AVRDUDE SerialUPDI 회로](https://avrdudes.github.io/avrdude/8.1/avrdude_23.html)

R9에는 UPDI 커넥터나 테스트 패드가 없다. 후면 U40의 19번 납땜 랜드는 0.40 mm 피치이며 공칭 패키지 밖의 구리 면적은 약 0.20 × 0.40 mm다. 조립 후 현미경 프로브 접촉 가능 여부는 솔더 필릿, 마스크, 실장 위치에 따라 달라진다. 조립된 실물에서의 접촉과 기록은 미검증이다. [후면 위치도](../../hardware/A7/service/Tomori-A7-R9-UPDI.png) · [Microchip 패키지 도면](https://ww1.microchip.com/downloads/en/DeviceDoc/20L_VQFN_3x3x0_9mm_REB_C04-21380a.pdf)

## 확인, 기록 및 복구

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

R9의 `BOOTEND=0` 프로필에서는 MCU가 자신의 플래시를 다시 쓸 수 없다. 카드 쪽 NVMe 펌웨어 명령은 삽입한 카드의 컨트롤러로 전달된다. 현 보드에서 호스트 업데이트를 개발할 후보는 PI7C9X3G606GP의 EEPROM 접근 레지스터(308h/30Ch)를 통해 U2의 자동 설정 영역 밖에 이미지를 준비하는 방식이다. 이 방식에는 공장에서 별도 설치한 보호 부트로더와 애플리케이션 재배치가 필요하다. 호스트와 MCU의 접근 중재, 링크 차단 상태에서 읽기, 이미지 인증 및 쓰기 중단 후 재개는 아직 검증되지 않았다. [Microchip 플래시 구획](https://onlinedocs.microchip.com/oxy/GUID-0C3C265C-AFB6-478C-B6A9-8AC603D91B04-en-US-3/GUID-664B694E-661D-43E1-882D-EFE133CE52A3.html) · [Diodes EEPROM 제어 레지스터](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf#page=104)
