# 기여 안내

Tomori Lab은 AI를 사용한 기여에도 같은 품질, 정확성, 유지보수성, 라이선스 기준을 적용한다. 기여자는 제출할 변경을 이해하고 직접 검토·시험한다. 필요한 부분은 고치고 출처나 사용 권한을 설명할 수 없는 자료는 제외한다. 어느 작업에 AI를 썼는지 밝히는 것을 권장한다. 이슈나 패치를 대량으로 제출하거나 작업을 광범위하게 자동화하려면 범위를 먼저 유지관리자와 합의하고 사람이 결과를 검토한다. [TomoriLab LLM 사용 정책](https://github.com/TomoriLab/.github/blob/main/profile/README.md#llm-usage-policy)

회로 변경을 제안할 때는 보드 리비전과 시험 조건을 적는다. 펌웨어나 호스트 도구를 고쳤다면 문제를 재현한 명령과 수정 후 결과를 함께 적는다. [하드웨어](hardware.md) · [시험 방법](testing.md)

## 비공개 자료와 보안 제보

명시적인 승인 없이 비공개 코드, 미공개 취약점, 자격 증명, 개인 정보나 사적인 대화를 외부 AI 서비스에 보내지 않는다. 승인을 받았을 때도 프로젝트 보안·개인정보 정책을 따른다. [TomoriLab LLM 사용 정책](https://github.com/TomoriLab/.github/blob/main/profile/README.md#llm-usage-policy)

취약점은 저장소의 **Security → Report a vulnerability**에서 비공개로 제보한다. 이 메뉴가 없으면 `escha@zeroday0619.dev`로 보낸다. 메일 제목은 `[Security] <repository or service>: <short summary>` 형식을 쓴다. 영향받는 버전과 재현 조건을 적고 로그에서 비밀값을 지운다. [TomoriLab 보안 제보 절차](https://github.com/TomoriLab/.github/blob/main/SECURITY.md)
