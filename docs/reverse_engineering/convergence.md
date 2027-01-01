# 제출 전 수렴 판정표

저장소 루트 기준이다. 상태는 연결 전 기준이다. 연결 뒤 결과는 `.forge/submission_receipt.json`에서 확인한다.

| 기능 | 상태 | 결정 | 확인 근거와 경계 |
|---|---|---|---|
| 기사·가설·후속 질문·STORM·보관함 | LIVE | WIRE_NOW | `v2/backend/api.py`, `library.py`의 스트림과 저장 규격 유지 |
| 기사 검색·수집·벡터·아침 배달 | LIVE | WIRE_NOW | `dispatch.py`, `press_vectors.py`, `vectors.py`, `library.py`의 수집과 조회 분리 |
| 연표·정정 가중·역전 PageRank | LIVE | WIRE_NOW | `journal_search.py:48`에서 과거에서 미래로만 전이. 실제 인용 관계는 아님 |
| 공시 3개년·손익·반론·렌즈·인용 열기 | LIVE | WIRE_NOW | `financial.py:99`, `alternatives.py`, `FocusEdition.tsx`, `EvidenceDesk.tsx` |
| 후보 4역할·본문 공유·압축·8비트 검색 | DORMANT | WIRE_NOW | `v2/docs/RFC_LEAN_4ROLE_VAULT.md:104`. 운영 색인을 대체하지 않는 별도 세대 |
| 마크다운 설명서·레드라인·LORE | DORMANT | WIRE_NOW | `storage/read_memory.py:98`의 단방향 부분만 사용. 전체 문서와 주장 노출 구분 |
| CAMS 원문·인용 위치 | DRIFT | WIRE_NOW | `storage/chunker.py:59`는 해시까지 검증. 기존 v2 인용은 위치만 보유 |
| 화자의 입장 변화 | DORMANT | WIRE_NOW | `api/server.py:1168`의 동일 화자·쟁점·시간 순서 유지 |
| HWPX 본문·표 | DORMANT | WIRE_NOW | `collectors/hwpx_parser.py:22`의 압축 전후 한도 적용 |
| 오프라인 공개 예시 | DRIFT | WIRE_NOW | `refresh_snapshot.py`의 직접 덮어쓰기를 원자 교체로 전환 |
| MCP·기동 | DRIFT | WIRE_NOW | `src/mangroo/mcp_server.py:120`과 `v2/run.sh`. v2 도구 추가와 3.13 진입점 |
| 구형 원장·정정 이력·그래프·벡터·분석 저장·감쇠 | DORMANT | KEEP_ISOLATED | `src/mangroo/storage/` 전체 이관 금지. 구형 원장과 v2의 ID가 다름 |
| 입찰·고시·공시·RSS·GDELT·위키·HTML 차이 수집 | DORMANT | KEEP_ISOLATED | `src/mangroo/collectors/`의 기존 수집기. 중복 수집·비용 증가 방지 |
| 12필드·중립 분리·2축 지도·4개 렌즈·근거 병합·추가 읽기 | DRIFT | KEEP_ISOLATED | `contracts/`, `lenses/`, `src/mangroo/engine/`과 v2의 결과 자료형이 다름 |
| 기존 발표 셸·QR·2.8초 전환 | DRIFT | KEEP_ISOLATED | `docs/MANGROO_MASTER_SSOT.md:34`는 예전 셸 기준. v2 서비스 워커와 혼합 금지 |
| 설명서·레드라인 이외 낯섦 조절, 전문가 충돌, 관심사 변화, 지문, 번역, 실패 재사용, 개념 연결 | DORMANT | KEEP_ISOLATED | `docs/DECISION_LOG_VERBATIM.md:58`의 연구 또는 구형 기능. 자동 개인화 근거 부족 |
| 해외 공시·실물통계·시점별 개정·전재·국외 반론·평가·기검증 주장·첨부 변환 | DORMANT | KEEP_ISOLATED | `docs/RESEARCH_FRONTIER_ATLAS_2026.md:15`의 여덟 연구군. 이용권·독립성 확인 전 공급자 추가 금지 |
| 제출 스킬·실측 영수증 | MISSING | WIRE_NOW | 기존 `.forge/ledger.json`은 이번 제출의 검증 결과가 아님 |
| MANGROO_A_TO_Z_GUIDE.md·deck/ | MISSING | KEEP_ISOLATED | 현재 저장소 탐색에서 찾지 못함. 내용 미확인 |

## 설계 대조의 여섯 축

1. 독자와 과업: 독자는 기사·가설의 근거를 추적한다. 제출자는 실제 연결 여부를 재현한다.
2. 정보 구조: 기존 분석·보관함을 유지한다. 저널 대조와 사람의 기억은 별도 경로다.
3. 자료 단위: 기사 판본, 주장, 원문 위치, 공개 색인 행을 구분한다. 출처 없는 발췌를 청크로 승격하지 않는다.
4. 편집과 집계: 동일 본문만 공유한다. 검색 후보 수는 확정 근거 수가 아니다.
5. 상호작용: 분석에서 관련 근거와 빈 역할을 확인한다. 기억 조회는 로컬에서만 명시적으로 수행한다.
6. 검증과 운영: 실제 공개 자료와 임시 원장을 구분한다. 실패한 새 세대는 기존 조회를 중단시키지 않는다.
