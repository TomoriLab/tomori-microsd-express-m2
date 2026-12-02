# Linux PCIe 슬롯 제거·재삽입 실험

q35 루트 포트와 TI XIO3130 가상 PCIe 스위치 아래에 QEMU NVMe 컨트롤러 한 개를 연결한다. 게스트는 Debian Linux의 `pciehp`, `nvme` 및 ext4를 실행한다. QMP의 제거 요청은 스위치 다운스트림 포트의 Attention Button 이벤트를 발생시킨다. [QEMU PCIe 슬롯 구현](https://github.com/qemu/qemu/blob/v10.0.0/hw/pci/pcie.c)

## 관측 결과

| 확인 내용 | Linux 및 QEMU에서 읽은 값 |
|---|---|
| 장치 인식 | 스위치 업스트림 `104c:8232`, 다운스트림 `104c:8233`, NVMe 컨트롤러 `1b36:0010`. NVMe transport는 `pcie` |
| 버튼 이벤트 | Linux가 슬롯 3의 버튼과 5초 후 전원 차단 예고를 기록 |
| 호스트 전원 명령 | 게스트가 PCIe Capability 위치를 탐색해 Slot Control을 읽었다. 제거 완료 때 `0x06f1`의 bit 10이 1이고 sysfs 슬롯 전원은 0이었다. QEMU가 해당 설정 레지스터 쓰기도 별도로 기록했다. |
| 재삽입 | 같은 가상 슬롯에 컨트롤러를 재삽입하자 게스트에서 NVMe 네임스페이스가 다시 생성됐다. 슬롯 전원은 1, Slot Control의 bit 10은 0이었다. |
| 저장 데이터 | 제거 전에 ext4 파일을 기록하고 동기화·마운트 해제·블록 캐시 플러시를 수행했다. 재삽입 후 읽기 전용으로 마운트해 파일 SHA-256 일치를 확인했다. |
| 제품명 표시 | 게스트의 `lspci -i`에 테스트용 사본을 지정했을 때만 다운스트림 브리지에 `Tomori microSD Express M.2 (display fixture)`가 나타났다. 숫자 ID는 `104c:8233`이고 카드 모델은 `QEMU NVMe Ctrl`이었다. |

[전체 실행 기록과 PCI 설정 쓰기](linux-hotplug.txt) · [실제품 식별자 검토](../../docs/pci-device-name.md)

게스트는 쓰기 작업을 끝낸 뒤 버튼을 눌렀다. 사용 중인 파일시스템에 버튼만 눌러도 운영체제가 플러시나 마운트 해제를 보장하는지는 이 실험의 검증 범위 밖이다. A7에서는 물리 스위치의 전원 차단 명령과 카드 양 전압의 실제 방전을 별도로 판정해야 한다. 여기서 조회한 QEMU 슬롯 레지스터 절대 주소는 `0xa8`이다. R9 칩에서는 자체 데이터시트의 PCIe Capability 위치와 해당 레지스터를 사용한다.

이 실험의 하드웨어 모델은 QEMU XIO3130이다. 실물 PI7C9X3G606GP의 EEPROM과 직렬 핫플러그 I/O, ATtiny1616, SD Express 카드 전압, REFCLK 차단, Gen3 x1 신호 품질, ORICO의 PCIe 터널, 각 PC의 펌웨어 설정은 모델에 포함되지 않는다. Windows와 macOS 실행 결과는 없다. 이름 표시는 게스트 RAM에 만든 PCI 이름 사전 사본으로 실험했다. QEMU의 XIO3130 모델은 서브시스템 ID가 0으로 고정되어 있어 이 실험에서는 TI의 기본 장치 코드를 조회했다. 실제품의 서브시스템 ID 할당과 이름 배포는 별도 단계다. [QEMU XIO3130 모델](https://github.com/qemu/qemu/blob/v10.0.0/hw/pci-bridge/xio3130_downstream.c) · [pciutils 매뉴얼](https://github.com/pciutils/pciutils/blob/master/lspci.man)

## 재실행

Debian 13 amd64 또는 같은 환경의 WSL에서 실행한다. 준비 도구는 APT, dpkg-deb, cpio, gzip, coreutils다. 실행에는 Python 3, QEMU x86 시스템 에뮬레이터, SeaBIOS와 e2fsprogs의 mke2fs가 필요하다.

```sh
cache="$HOME/.cache/tomori-qemu-guest"
sh simulation/qemu/prepare.sh "$cache"
python3 simulation/qemu/replay.py "$cache" \
  --log "$cache/hotplug.txt" --trace "$cache/pci-writes.trace"
```

준비 스크립트는 서명된 Debian APT 인덱스에 있는 패키지의 SHA-256을 확인한 뒤 커널과 initramfs를 캐시에 만든다. 기록된 커널 버전이 미러에서 빠진 경우 해당 Debian 스냅샷을 쓰거나 `KERNEL_PACKAGE`와 `BUSYBOX_PACKAGE`를 사용 가능한 버전으로 지정한다. 다른 커널로 실행하면 그 버전과 해시가 새 결과에 기록된다. QEMU가 별도 경로에 있을 때는 `--qemu`, `--firmware-dir`, `--bios`를 사용할 수 있다.

매번 임시 폴더에 32 MiB ext4 이미지를 생성하고 종료 시 정리한다. 카드 백엔드는 그 파일로 제한하고 게스트 NIC는 생성하지 않는다. 성공 로그는 게스트의 `A7-PASS`와 호스트의 `HOST-PASS`를 모두 포함한다.
