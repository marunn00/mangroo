---
name: mangroo-convergence-audit
description: 망루 저장소를 열거나 v2 연결, 저장·검색 최적화, 화면 회귀, 제출 준비를 검수할 때 사용한다. 원본을 건드리지 않고 다섯 게이트를 실측한다.
---

# 망루 수렴 검수

저장소 루트에서 실행한다. 열기만 한 세션에서는 읽기 전용 `--inventory`만 사용한다.
사람의 메모, 운영 DB, 환경 파일, 동결한 설명 페이지는 열지 않는다. 패키지 설치·수집·배포·커밋은 별도다.

```sh
.venv313/bin/python -B scripts/audit_convergence.py --inventory
```

통합·제출 검수에서는 아래 명령을 실행한다. 로컬 모델과 공개 색인, 웹 의존성, Playwright Chromium이 필요하다.
설치된 브라우저의 위치가 다르면 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`로 실행 파일을 지정한다.

```sh
.venv313/bin/python -B scripts/audit_convergence.py
```

1. G1 INVENTORY: `docs/reverse_engineering/convergence.md`의 판정과 현재 모듈·API·화면 호출을 대조한다.
   자동 탐지는 후보 목록이다. LIVE, DORMANT, DRIFT, MISSING과 WIRE_NOW, KEEP_ISOLATED를 구분한다.
   동적 호출은 실제 동작으로 확인한다. G4의 죽은 컨트롤 판정을 합친다.
2. G2 PERSISTENCE: 임시 WAL DB에 분석을 저장하고 프로세스를 재기동해 다시 읽는다.
   공개 스냅샷은 600,000바이트 미만이며 교체 실패 시 이전 파일과 같아야 한다.
   임시 마크다운을 바꿔 판본·주장별 읽음 경계를 검증한다. `.forge/ledger.json`은 읽기만 한다.
3. G3 TRUTH & SECURITY: 근거 없는 VERIFIED와 사실 판정, 금지 도메인, 유출 건수가 모두 0이어야 한다.
   인용 원문·위치·해시, 주소 변경 때마다 DNS 재검사와 고정 IP 연결을 검사한다.
4. G4 VISUAL & UX: 1440×900과 900×900의 밝은 화면·어두운 화면에서 실제 예시를 조작한다.
   삭제 문구·겹친 헤더·빈 패널·콘솔 오류 0건, 글자 대비 4.5 이상과 오프라인 복원을 확인한다.
   수치가 통과해도 저장된 캡처에서 제목·연표·도표가 가려지지 않았는지 확인한다.
5. G5 RELEASE: 빌드, v2 전체 및 관련 구형 회귀, 표준 입출력 MCP, 공개 코퍼스 실측을 확인한다.
   같은 입력의 복원 결과와 같은 필드의 크기를 비교한다. 속도는 예열과 측정 경로를 함께 적는다.

결과는 `.forge/submission_receipt.json`에 남긴다. 원문·개인 경로·키·로그를 넣지 않는다.
실패하면 원인을 고치고 최대 두 번 재검증한다. 실패 사실과 미확인 범위를 보존한다.
누락된 실측이나 독립 교차 감사가 있으면 승인 요청을 멈춘다. 자동 통과와 최종 승인은 별개다.
