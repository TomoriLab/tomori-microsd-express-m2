# Tomori microSD Express M.2 표시 이름

## 제품 CLI

`tomorisdctl`은 실행할 때마다 PCIe 장치 트리를 읽는다. 어댑터는 `Tomori microSD Express M.2`로 표시하고 카드는 그 아래 NVMe 컨트롤러가 보고한 모델로 표시한다. 출력에 찍힌 연결 위치는 해당 실행에서 발견한 값이다. 개인 프로젝트용 PCI ID나 호스트별 사전 등록이 필요하지 않다.

```sh
cargo build --release --locked --manifest-path tools/tomorisdctl/Cargo.toml
tomorisdctl list
tomorisdctl list --json
tomorisdctl firmware inspect update.t7u
tomorisdctl firmware simulate update.t7u --eeprom factory-switch.bin --out staged.bin
```

실행 파일은 `tools/tomorisdctl/target/release/`에 생성된다. 빈 슬롯은 JSON 배열 `"models":[]`로 표시한다. 카드가 연결되어 있지만 모델을 읽을 수 없으면 배열에 `null`을 넣는다. 같은 포트 구성을 구현한 타사 제품도 일치할 수 있어 JSON에 `"identification":"layout"`을 표시한다. 실물 기록에는 별도의 기기별 검증을 적용한다. [업데이트 절차](../tools/field_update/README.md)

| 호스트 | 확인하는 값 |
|---|---|
| Linux | sysfs의 업스트림과 다운스트림 포트 번호, 링크 기능, P1 슬롯 기능, P1 아래 NVMe 컨트롤러의 모델. PCI 설정 공간을 읽을 권한이 필요할 수 있다. |
| Windows | Configuration Manager의 브리지 역할과 부모·자식 관계, 최대 링크 속도와 폭, 직결된 디스크의 NVMe Identify 응답. 이 경로에서 물리 포트 번호와 관리형 슬롯 비트는 확인할 수 없어 식별 범위가 더 넓다. |
| macOS | IORegistry의 PCI 기능과 링크·슬롯 속성, P1 아래 NVMe 컨트롤러 또는 저장장치가 게시한 제품명. PCIe 터널이 필요한 속성을 공개해야 한다. |

아래 표는 운영체제 자체의 이름 표시 방법을 비교한다. 현재 제품명은 CLI에서 제공한다.

R9의 기본 디스크 모델명은 삽입한 카드가 NVMe Identify Controller 응답의 MN 필드에 쓰는 40바이트 ASCII 값이다. ATtiny1616은 이 응답을 생성하거나 전달하는 장치가 아니다. PCIe 데이터 경로에 있는 PI7C9X3G606GP는 투명 브리지로 동작한다. 사용자가 임의의 SD Express 카드를 꽂는 제품에서 디스크 목록의 모델명을 펌웨어만으로 통일하기는 어렵다. [NVM Express Base Specification](https://nvmexpress.org/wp-content/uploads/NVMe-NVM-Express-2.0a-2021.07.26-Ratified.pdf#page=150)

| 표시 대상 | 적용 가능한 방법 | 적용 범위 |
|---|---|---|
| 어댑터의 PCIe 브리지 | 제품에 정식으로 할당받은 SSVID/SSID를 업스트림 포트 A8h에 설정하고 읽어서 검증한다. | 숫자 식별자는 호스트에 전달된다. 제품명 표시에는 호스트 쪽 이름 매핑이 필요하다. |
| Linux의 PCI 장치 조회 | 어댑터의 고유 서브시스템 ID를 `pci.ids`에 매핑한다. `lspci -v`의 Subsystem 줄에서 확인한다. | 해당 데이터베이스를 쓰는 조회 도구에 적용된다. `nvme list`의 카드 모델은 카드에서 읽는다. |
| Windows 장치 관리자 | 보드별 하드웨어 ID를 대상으로 하는 확장 INF에서 브리지의 FriendlyName을 지정한다. | 설치된 Windows 호스트의 그 장치 인스턴스에 적용된다. 장치가 보고하는 하드웨어 ID, 서명 패키지 설치 및 기본 드라이버와의 결합을 검증해야 한다. |
| macOS 관리 화면 | 보드별 PCI 식별자를 읽어 자체 관리 화면에서 이름을 매핑한다. | 해당 화면의 표시를 제어할 수 있다. 시스템 정보와 디스크 유틸리티에 같은 표기를 강제하는 R9 펌웨어 경로는 확인되지 않았다. |
| 운영체제의 NVMe 디스크 모델 | NVMe 컨트롤러 제조사가 카드의 MN을 설정한 전용 카드를 공급하거나 자체 NVMe 엔드포인트로 제품을 재설계한다. | 전용 카드는 해당 카드에서만 적용된다. 자체 엔드포인트 방식은 현재의 투명 스위치 구조를 바꾸는 하드웨어 설계다. |

Diodes의 투명 브리지 레지스터 표에서 A4h는 서브시스템 ID 기능을 알린다. A8h 하위·상위 16비트는 기본값이 각각 `12d8`과 `c008`이다. 같은 칩을 사용한 다른 제품에도 이 값이 나올 수 있다. 제품용 SSVID/SSID가 정해질 때까지 이 기본값에 제품명을 전역 매핑하면 오인식이 발생한다. R9 데이터시트에서 PCI VPD 제품 문자열을 제공하는 기능은 확인되지 않았다. [Diodes DS43484 Rev 5-2, §§9.3.60–62](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf#page=89) · [PCI ID Repository](https://pci-ids.ucw.cz/)

QEMU Linux 게스트에서 테스트 전용 이름 사전을 지정하자 `lspci`가 가상 TI 브리지에 제품명을 표시했다. 같은 시점에 NVMe 모델 조회는 `QEMU NVMe Ctrl`을 반환했다. 가상 브리지의 서브시스템 ID는 0으로 고정되어 실험에서는 테스트 사본의 기본 장치 항목을 사용했다. 실제품에는 고유 보드 ID를 적용해야 하며, Linux는 PCI 브리지의 서브시스템 식별자를 전용 PCI 기능에서 읽는다. [게스트의 실제 출력](../simulation/qemu/linux-hotplug.txt) · [Linux PCI 브리지 열거](https://github.com/torvalds/linux/blob/master/drivers/pci/probe.c) · [Windows 확장 INF](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/using-an-extension-inf-file)

ORICO AAGM2-U4를 사용할 때는 인클로저가 부모 장치로 추가될 수 있다. 내부 어댑터의 설정으로 ORICO가 제공하는 제품 식별 문자열을 바꿀 수는 없다. 이 제품의 권장 표시 대상은 어댑터의 **PCIe 브리지**다. Linux와 Windows에서는 할당받은 보드 ID를 대상으로 이름을 매핑하고, 디스크 모델에는 실제 카드를 표시하는 구성이 적합하다. [Windows PCI 장치 식별자](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/identifiers-for-pci-devices) · [Windows FriendlyName](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/devpkey-device-friendlyname) · [Apple I/O Kit 장치 매칭](https://developer.apple.com/library/archive/documentation/DeviceDrivers/Conceptual/IOKitFundamentals/Matching/Matching.html) · [pciutils lspci 설명서](https://github.com/pciutils/pciutils/blob/master/lspci.man)
