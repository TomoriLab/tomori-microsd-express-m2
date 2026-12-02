# Linux에서 NVMe 카드 교체와 어댑터 이름 검증

Linux 게스트에서 두 카드를 차례로 교체하고, 카드가 빠진 동안에도 어댑터가 같은 위치에 표시되는지 확인한다. QEMU 11.1.3의 두 가상 NVMe 컨트롤러에 각기 다른 모델명·일련번호와 독립적인 32 MiB ext4 이미지를 지정했다. 게스트 커널은 Debian의 `6.12.118+deb13-cloud-amd64`이며 `pciehp`와 `nvme` 드라이버를 내장한다. [QEMU NVMe 컨트롤러 문서](https://www.qemu.org/docs/master/system/devices/nvme.html)

| 게스트의 슬롯 1 상태 | 커널에 전달된 NVMe Identify 모델명 | 테스트용 Rust CLI의 어댑터 목록 |
|---|---|---|
| A 삽입 | `QEMU SD Express Alpha` | `Tomori microSD Express M.2` 1개, 카드 Alpha |
| A 제거 | — | 같은 위치의 어댑터 1개, 빈 카드 목록 |
| B 삽입 | `QEMU SD Express Beta` | 같은 위치의 어댑터 1개, 카드 Beta |
| B 제거 | — | 같은 위치의 어댑터 1개, 빈 카드 목록 |
| A 재삽입 | `QEMU SD Express Alpha` | 같은 위치의 어댑터 1개, 카드 Alpha |

`nvme id-ctrl`로 컨트롤러의 Identify 데이터 4,096바이트를 읽어 모델명과 일련번호를 추출했다. 두 모델명은 커널 sysfs 값과 일치했고 일련번호는 각각 `QEMU-SDX-FIXTURE-A`, `QEMU-SDX-FIXTURE-B`였다. 게스트는 각 제거 전 쓰기를 완료하고 ext4 마운트 해제와 블록 캐시 플러시를 수행했다. A 재삽입 후 기록 파일의 SHA-256이 일치했고 B에는 A의 파일이 없었다. [Linux 게스트 및 PCI 설정 쓰기 기록](linux-hotplug.txt)

두 번 모두 QMP 제거 요청이 슬롯 1의 Attention Button 이벤트를 발생시켰다. Linux가 Slot Control의 Power Controller Control 비트를 설정해 슬롯을 껐고, QEMU가 실제 설정 레지스터 쓰기를 기록했다. 게스트는 슬롯 전원 0과 설정 비트 1을 모두 확인한 뒤 재삽입을 허용했다. 재삽입 때 슬롯 전원은 1, 설정 비트는 0이었다. 이 실행에서 PCIe Capability는 `0x90`, Slot Control은 `0xa8`이었다. [QEMU PCIe 슬롯 구현](https://github.com/qemu/qemu/blob/master/hw/pci/pcie.c)

각 카드의 `HOST-FLUSHED`는 게스트가 파일시스템 동기화, 마운트 해제, 블록 버퍼 플러시를 마친 시점에 출력한다. 호스트 하네스는 NVMe 네임스페이스 소멸, 같은 슬롯의 전원 차단 레지스터와 sysfs 값, QEMU의 `DEVICE_DELETED` 이벤트를 확인한 뒤 `HOST-REMOVAL-COMPLETE` JSON을 기록하고 다음 카드를 연결한다. 커널에서 장치가 사라진 뒤에도 슬롯 전원이 잠시 켜져 있을 수 있다. 이 기록은 가상 PCIe 슬롯에서의 호스트 측 제거 완료를 나타낸다. 기판의 LED와 레일 방전은 별도 회로 시뮬레이션에서 관측하며 두 실험의 시간축은 독립적이다.

## Rust CLI가 확인한 장치

실행 파일 `tomorisdctl`은 두 TI XIO3130 스위치가 연결된 실제 게스트 sysfs에서 `{"adapters":[]}`를 반환했다. 배포용 리눅스 백엔드는 Diodes 스위치와 A7 포트 구성을 요구한다. 게스트의 기본 `lspci` 출력에도 두 TI 브리지의 원래 이름과 ID가 남는다. [Linux 탐색 코드](../../tools/tomorisdctl/src/linux.rs)

별도 실행 파일 `tomorisdctl-qemu`는 동일한 명령 파서·탐색기·출력 코드를 사용한다. 테스트 실행 파일은 빌드 시 전용 Rust 설정으로 QEMU 탐색 프로필을 선택한다. 그 프로필은 TI의 업·다운스트림 ID, 실제 읽은 LinkCap·SlotCap 값을 사용하고 PCIe 포트 번호·장치 트리 검사도 수행한다. 다섯 포트 P1·P4·P5·P6·P7을 가진 스위치 하나만 결과에 남았고, 다른 루트 포트에 연결한 동일 TI 칩의 단일 다운스트림 구성은 다섯 번 모두 제외됐다. [프로필 선택](fixture-linux.rs) · [실행 결과 검사](replay.py)

## 재실행

CI는 Rust 1.100.1, 잠긴 Cargo 의존성, Debian 컨테이너 다이제스트와 2026-12-02 00:00 UTC의 서명된 Debian APT 스냅샷을 사용한다. 준비 단계에만 네트워크 연결이 필요하다. 게스트에서는 각 실행의 임시 파일과 가상 PCIe 장치만 사용한다. [GitHub Actions 워크플로](../../.github/workflows/qemu.yml) · [고정 패키지 설치](ci-debian.sh) · [Debian 스냅샷](https://snapshot.debian.org/)

동일한 Debian 13 amd64 또는 WSL 환경에 Rust의 `x86_64-unknown-linux-musl` 표준 라이브러리, Cargo, Python 3, QEMU 11.1.3, SeaBIOS, e2fsprogs, APT, dpkg-deb, cpio, gzip이 있으면 다음으로 재실행한다.

```sh
cache="$HOME/.cache/tomori-qemu-guest"
host=$(rustc -vV | sed -n 's/^host: //p')
linker="$(rustc --print sysroot)/lib/rustlib/$host/bin/rust-lld"
export RUSTFLAGS="-C linker=$linker -C linker-flavor=ld.lld -C link-self-contained=yes"
python3 simulation/qemu/build_cli.py "$cache"
sh simulation/qemu/prepare.sh "$cache"
python3 simulation/qemu/replay.py "$cache" \
  --log "$cache/hotplug.txt" --trace "$cache/pci-writes.trace"
```

성공 시 `A7-PASS`, `HOST-PASS`, `RUST-PASS`가 기록된다. 실험 범위는 Linux 소프트웨어의 슬롯 전원 명령과 NVMe 재열거까지다. 실제 PI7C9X3G606GP, 카드 전원 방전과 REFCLK, ORICO 터널·내장 M.2 호스트의 펌웨어, Windows와 macOS의 동작은 각각 별도 검증이 필요하다.
