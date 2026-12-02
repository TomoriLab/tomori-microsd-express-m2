# 라이선스와 저작권

| 프로젝트가 작성한 자료 | 적용 라이선스 |
|---|---|
| 회로도, PCB, 제작·조립에 필요한 설계 자료 | [CERN-OHL-W-2.0](../LICENSES/CERN-OHL-W-2.0.txt) |
| Rust 펌웨어·부트로더, `tomorisdctl`, EEPROM 생성기, 빌드·시험·시뮬레이션 도구 | [Apache-2.0](../LICENSES/Apache-2.0.txt) |
| 사용·개발 문서, 기판 미리보기, 설명용 도해와 시험 보고서 | [CC-BY-4.0](../LICENSES/CC-BY-4.0.txt) |

파일에 여러 종류의 자료가 담길 수 있다. 예를 들어 뒷면 PNG에는 기판 설계, 렌더링, 제3자의 나침반 도안이 함께 보인다. 각 부분의 권리와 적용 범위는 [저장소 라이선스](../LICENSE.md)에 명시했다.

## 나침반 도안

기판 실크의 나침반은 애니메이션 *BanG Dream! It's MyGO!!!!!* 공식 사이트의 도안을 전사한 것이다. 공식 저작권 표기는 **©BanG Dream! Project**다. 부시로드의 이용 지침은 로고를 포함한 콘텐츠의 권리가 주식회사 부시로드 또는 부시로드에 권리를 허여한 제3자에게 있다고 명시한다. [공식 사이트](https://anime.bang-dream.com/mygo/) · [부시로드의 저작물 이용 지침](https://bang-dream.com/bdp-guideline/)

프로젝트의 세 라이선스는 CAD에 전사한 나침반과 PNG에 보이는 나침반을 모두 제외한다. 공식 지침은 새 창작성을 더하지 않은 복사와 트레이싱을 금지한다. 로고를 포함한 CAD나 PNG를 공개하려면 해당 용도의 허락을 확인해야 한다. 허락 없이 공개할 때는 공개할 파일과 Git 이력에서도 해당 도안을 제거한 판본을 사용한다. [이용 지침의 금지 사항](https://bang-dream.com/bdp-guideline/)

## 라이선스를 선택한 이유

**기판.** CERN-OHL-W는 상업적 제작과 판매를 허용한다. 제품을 받은 사람이 그 버전을 만드는 데 필요한 설계 자료도 직접 받거나 내려받을 수 있어야 한다. 이 기판에서는 편집 가능한 Fusion 회로도와 PCB, 필요한 조립 정보가 해당된다. 전용 파일 형식을 쓴다면 설계 도구에서 내보낼 수 있는 경우 오픈소스 도구로 열람할 수 있는 형식도 제공한다. P형은 수정 설계를 구매자에게 제공하지 않는 판매까지 허용하고 S형은 결합 설계의 더 넓은 범위에 공유 조건을 둔다. [CERN 세 유형 비교](https://ohwr.org/licences/) · [W형 §§1, 3–4](https://opensource.org/license/CERN-OHL-W-2.0)

**소프트웨어.** Apache-2.0은 기여자의 해당 특허에 대한 허여 범위를 명시한다. 재배포 시 라이선스와 해당 고지를 보존하고 수정 파일에는 변경 사실을 표시한다. 펌웨어 HEX와 [벤치용 EEPROM 이미지](../work/A7-routing/a7_eeprom_bench_only.bin)에도 프로젝트가 작성한 부분에는 같은 조건이 적용된다. [Apache License 2.0 §§3–4](https://www.apache.org/licenses/LICENSE-2.0.html) · [MIT와 비교](https://opensource.org/license/mit)

**문서.** 설명서와 도해는 저자와 출처, 라이선스를 표시하고 변경 사실을 밝히면 번역·개작·상업적 재배포가 가능하다. 저자 표기는 `Tomori microSD Express M.2 contributors`를 사용한다. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

## 외부 자료와 배포물

- CAD의 외부 풋프린트, 부품 데이터시트와 표준 문서는 각 발행처의 조건을 따른다. SD Express 제품 제작·판매에는 사양, 특허, 표장에 관한 별도 조건이 적용될 수 있다. [SD Association 제품 라이선스](https://www.sdcard.org/developers/use-and-licensing/) · [스위치 데이터시트](https://www.diodes.com/datasheet/download/PI7C9X3G606GP.pdf)
- 바이너리를 배포할 때는 실제 포함된 코드의 고지문도 함께 제공한다. 현재 CI의 CLI 압축 파일에는 실행 파일만 들어 있다. 펌웨어에는 Rust 런타임 코드가 들어간다. CLI가 사용하는 외부 크레이트마다 조건이 다르며 `unicode-ident`에는 Unicode-3.0 조건도 있다. [CI 패키징](../.github/workflows/verify.yml) · [CLI 잠금 파일](../tools/tomorisdctl/Cargo.lock) · [unicode-ident 라이선스](https://docs.rs/crate/unicode-ident/1.0.27)
- QEMU 시험 이미지를 배포할 때는 이미지에 들어간 Linux 커널과 BusyBox 등 외부 패키지의 배포 조건도 확인한다. [시험 이미지 구성](../simulation/qemu/prepare.sh)
