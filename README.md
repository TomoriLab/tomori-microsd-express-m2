# Tomori microSD Express M.2

![Tomori microSD Express M.2 — Designed by Tomori Lab. 오른쪽은 기판 앞면, 왼쪽 아래는 뒷면.](docs/assets/project-banner.png)

뒷면 나침반 도안 ©BanG Dream! Project. 프로젝트 라이선스는 이 도안을 제외한다. [원작 공식 사이트](https://anime.bang-dream.com/mygo/) · [부시로드의 이용 지침](https://bang-dream.com/bdp-guideline/)

microSD Express 카드를 NVMe 디스크로 연결하는 6층 M.2 2280 어댑터다. 카드와 호스트는 PCIe Gen3 x1으로 통신한다. PC 내부 M.2 슬롯과 ORICO AAGM2-U4 인클로저에서 쓸 수 있도록 설계했다.

꺼내기 버튼을 누르면 어댑터가 호스트에 카드 제거를 요청한다. 호스트가 슬롯 전원 차단을 승인하고 카드의 1.8 V와 3.3 V 전원이 모두 방전되면 앞면의 제거 완료 LED가 켜진다. `tomorisdctl list`에서 어댑터 이름과 삽입한 카드의 모델명을 확인할 수 있다.

A7 R11의 Fusion DRC 기록은 오류·경고·미배선 모두 0개다. 카드 교체 시뮬레이션에서는 부하와 제거 명령 시점을 바꿔 시험한 68개 조합이 모두 통과했다. 두 장착 환경의 실물 핫스왑 호환성은 아직 확인되지 않았다.

[설계 파일과 기판 미리보기](docs/hardware.md) · [펌웨어 빌드와 업데이트](docs/firmware.md) · [CLI 사용법](docs/pci-device-name.md) · [시험 결과](docs/testing.md) · [기여 안내](docs/contributing.md) · [라이선스](LICENSE.md)

## AI-Generated Code Notice

Parts of this project were created with assistance from AI tools (e.g. large language models). All AI-assisted contributions were reviewed and adapted by maintainers before inclusion. If you need provenance for specific changes, please refer to the Git history and commit messages.
