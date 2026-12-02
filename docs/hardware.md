# A7 하드웨어

A7은 microSD Express 카드의 NVMe 컨트롤러를 PCIe Gen3 x1으로 연결하는 6층 M.2 2280 어댑터다. PI7C9X3G606GP가 호스트와 카드 사이의 PCIe 스위치로 동작하고 ATtiny1616은 관리용 I²C에 연결된다. ORICO AAGM2-U4 인클로저와 PC 내부 M.2 슬롯에서의 호스트별 핫스왑 호환성은 실물 검증 항목이다. [검증 범위](testing.md)

## R11 설계 파일

같은 리비전의 보드와 회로도 파일을 한 폴더에 두고 Fusion Electronics에서 연다. R11의 회로도와 PCB에서는 부품 177개와 접점 연결 650개가 일치한다. [보드](../hardware/A7/Tomori-A7-R11.brd) · [회로도](../hardware/A7/Tomori-A7-R11.sch)

| R11 미리보기 | 앞면 | 뒷면 |
|---|---|---|
| 실장 전 | [앞면 PNG](../hardware/A7/previews/Tomori-A7-R11-bare-front.png) | [뒷면 PNG](../hardware/A7/previews/Tomori-A7-R11-bare-back.png) |
| 실장 후 | [앞면 PNG](../hardware/A7/previews/Tomori-A7-R11-assembled-front.png) | [뒷면 PNG](../hardware/A7/previews/Tomori-A7-R11-assembled-back.png) |

뒷면 나침반 도안의 저작권 표기는 ©BanG Dream! Project다. 프로젝트 라이선스는 실크에 전사한 도안과 미리보기 속 나침반을 제외한다. [도안 출처](https://anime.bang-dream.com/mygo/) · [권리와 이용 지침](licensing.md#나침반-도안)

## 카드 제거 순서

1. 사용자가 꺼내기 버튼을 누르면 제어기가 호스트에 카드 제거를 요청한다.
2. 호스트가 슬롯 전원 차단을 명령하면 회로가 PERST#을 Low로 내리고 REFCLK를 차단한 뒤 카드의 1.8 V 레일을 방전한다.
3. U15 비교기가 1.8 V 레일을 감시한다. U16은 비교기 출력, 1.8 V 활성 신호, 3.3 V 유지 신호가 모두 Low가 되면 U4를 꺼서 카드의 3.3 V 레일을 방전한다. U15의 공칭 임계값은 21.7 mV다. R86·C87은 정상 제거 시 3.3 V 유지 시간을 늘려 ATtiny1616이 1.8 V 선행 방전을 관측할 시간을 확보한다. [R11 전원 회로 모델](../simulation/hardware/analog.md#running-the-r11-revision)
4. ATtiny1616은 두 레일의 방전 순서를 ADC로 확인한다. 첫 점등 직전에 슬롯 전원 차단 명령, 카드 존재, 고장 여부, 전압과 리셋·클록 상태를 다시 확인하고 앞면의 제거 완료 LED를 켠다.

카드가 꽂힌 상태에서 호스트가 다시 전원을 요청하면 Q45가 LED를 소등한다. 입력 전압이 급락할 때는 능동 방전 회로가 1.8 V를 방전한다. 카드 교체 시뮬레이션은 같은 68개 타이밍 조건에서 R10이 15회, R11이 68회 완료됐다. 승인 철회 시험은 사용자가 카드를 빼는 순간까지 LED를 확인한다고 가정한다. 운영체제의 승인 시점과 실제 카드를 사용한 결과는 실물 시험에서 확인해야 한다. [시험 조건과 결과](testing.md#user-removal-and-reinsertion) · [펌웨어](firmware.md)

## PCIe 장치 식별과 EEPROM

운영체제는 스위치의 PCIe 브리지와 카드의 NVMe 컨트롤러를 각각 열거한다. 디스크 모델명은 카드가 NVMe Identify Controller의 MN 필드에 기록한 값이다. 브리지의 A8h에는 숫자형 서브시스템 식별자가 들어간다. 운영체제에서 브리지 이름을 등록하려면 사용 권한이 있는 서브시스템 ID와 운영체제별 매핑이 필요하다. 프로젝트 CLI는 스위치 포트 구성을 검사해 사전 경로 등록 없이 어댑터 이름과 실제 카드 모델을 표시한다. [CLI 식별 방법](pci-device-name.md) · [NVMe Identify Controller](https://nvmexpress.org/wp-content/uploads/NVMe-NVM-Express-2.0a-2021.07.26-Ratified.pdf#page=150) · [Windows PCI 식별자](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/identifiers-for-pci-devices)

EEPROM 생성기는 16 KiB 벤치용 이미지를 만든다. `PORTCFG = 101`로 선택한 P0·P1·P4·P5·P6·P7의 링크 기능 레지스터에 ASPM 지원값 `00b`를 기록하고 카드가 연결된 P1에 슬롯 기능을 설정한다. 데이터시트 표 5-9는 16비트 서명과 레코드의 하위·상위 워드 순서를 정의한다. 워드 안의 바이트 순서, 헤더를 포함한 60바이트 길이의 해석, 레지스터 주소의 DWORD 단위 인코딩은 제조사 검증 이미지 또는 실제 칩의 자동 로드와 레지스터 판독으로 확인해야 한다. [EEPROM 생성기](../work/A7-routing/make_eeprom.py) · [Diodes DS43484 Rev 5-2, §§5.1·5.3·9.3.45](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf)

## Fusion DRC와 배선 이력

Fusion에서 검사할 2D 보드를 열고 Preferences → General → API에서 로컬 MCP 서버를 켠다. 다음 명령은 저장소 루트에서 실행한다. 검사 도구는 현재 열린 보드를 내보내 입력 XML과 대조한다.

```powershell
python tools/fusion_drc.py hardware/A7/Tomori-A7-R11.brd hardware/A7/Tomori-A7-R11.drc.tsv
```

종료 코드 0은 통과, 1은 위반 발견, 2는 입력 확인 또는 검사 실패를 뜻한다. 아래 표의 오류 합계에는 미배선이 포함된다.

| 설계 및 DRC 기록 | 오류 합계 | 그중 미배선 | 경고 |
|---|---:|---:|---:|
| [R6 기준 설계](../work/A7-DRC-repair/R6-results.tsv) | 43 | 28 | 94 |
| [R7 중간 검토본](../hardware/A7/Tomori-A7-R7.drc.tsv) | 10 | 2 | 102 |
| [R9 배선 검토본](../hardware/A7/Tomori-A7-R9.drc.tsv) | 0 | 0 | 0 |
| [R10 서비스 포트 검토본](../hardware/A7/Tomori-A7-R10.drc.tsv) | 0 | 0 | 0 |
| [R11 전원·제거 회로 검토본](../hardware/A7/Tomori-A7-R11.drc.tsv) | 0 | 0 | 0 |

R7의 나머지 오류 8개는 카드 소켓의 비아 금지 영역에서 발생했다. 경고 102개는 와이어 스텁이었다. R9에서는 Fusion 2706.1.17로 전체 DRC를 두 번 실행했고 승인 처리한 위반은 0개였다. `CARD_TX`, `SW_TX0`, `P0_TX`의 쌍내 평면 배선 길이 차이는 각각 0.001 mm 미만이다. 이 수치는 패키지와 비아 배럴의 전파 지연을 제외한 값이다. 임피던스와 Gen3 신호 품질은 제작 적층과 길이 튜닝 구간을 포함해 별도 검증이 필요하다.

R10에서 추가한 앞면 포고 패드의 위치와 신호는 서비스 도면에 표시돼 있다. [R10 서비스 패드 위치](../hardware/A7/service/Tomori-A7-R10-UPDI.png)
