# Tomori microSD Express M.2

microSD Express 카드를 PCIe Gen3 x1으로 연결하는 6층 M.2 2280 어댑터입니다. ORICO AAGM2-U4 인클로저와 PC 내부 M.2 슬롯을 대상으로 개발 중입니다.

## 하드웨어

Fusion Electronics에서 [A7 R6 보드](work/A7-DRC-repair/A7-DRC-R6.brd)와 [회로도](work/A7-DRC-repair/A7-DRC-R6.sch)를 같은 폴더에서 엽니다. 이 리비전의 [Fusion 검사 기록](work/A7-DRC-repair/R6-results.tsv)에는 오류 43개가 있습니다. 그중 미배선은 28개이며, 별도로 와이어 스텁 경고가 94개 있습니다. 제작 승인 전 상태입니다.

## 슬롯 제어

[제어기 소스](work/A7-routing/)는 PI7C9X3G606GP 스위치와 ATtiny1616을 대상으로 합니다. 꺼내기 버튼으로 호스트에 제거를 요청하고 슬롯 전원 차단 명령, PERST#, REFCLK 제어 상태 및 두 카드 전원 레일의 방전을 확인한 뒤 완료 LED를 켜는 설계입니다. 호스트별 핫스왑 호환성은 확인 중입니다.

[EEPROM 생성기](work/A7-routing/make_eeprom.py)가 만드는 이미지는 벤치 검증용입니다. EEPROM 포맷과 실제 스위치 로딩은 제작 전에 검증해야 합니다.
