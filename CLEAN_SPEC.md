# CLEAN_SPEC: MANGROO Tier 1 Backend + App PWA
<!-- 35줄 이하. 모르는 칸은 `미확인`으로 둔다. -->

## 1. 계약·경계
- 입력: OpenDART·나라장터·공식 RSS·`.hwpx`·렌즈(`≤300토큰`)·API JSON  출력: Bi-Temporal 이벤트·3줄 Diff·X-Ray·2배지(`T1~T4`×`발표 사실|정정 Δ|절차 진행|전망·보류`)·4유형 반대(`AMENDS|ATTACK|UNDERCUT|OPINION`)·CAMS 원문 스팬
- 하지 않는 것: 네이버 검색 API, 원문 전재, 외부 패키지 설치, `index.html` 기능 확장(동결), 원시 코사인 % 표기
- 외부 호출: `FETCH_TIMEOUT_SEC=5`, `MAX_RETRIES=2`, 바이트 캡, SSRF 검증 · `sw.js` 스냅샷 Network-First `2800ms` + `generated_at` 배지

## 2. 상태 머신
- 상태: `active | superseded | shadow` (수집기 `ok | degraded`, 판정 `VERIFIED | CONFLICT | UNVERIFIABLE`)
- 전이: `active→superseded`(상위 `event_seq`, PPR은 `old→new` `SUPERSEDED_BY` 역전 흐름 + `superseded` 마스킹) · `active→shadow`(90일) · `shadow→active`(정정)
- 종료 상태(`superseded`)에서 `active` 복귀 없음(단조 `event_seq` 재접기로 신규 리비전이 `active`)

## 3. 조작감·안정성 상수 (값마다 이유 한 줄)
| 상수 | 값 | 이유 |
|---|---|---|
| INSTANT_FEEDBACK_MS | 100 | 이보다 늦으면 피드백 클릭이 씹힌 느낌 |
| SW_SNAPSHOT_TIMEOUT_MS | 2800 | 발표장 Wi-Fi 지연을 흡수하되 구버전 캐시 고착을 막는 Network-First 상한 |
| FETCH_TIMEOUT_SEC | 5 | 느린 1차 출처 1곳이 전체 수집을 막지 않게 절단 |
| SQLITE_BUSY_TIMEOUT_MS | 5000 | 단일 쓰기 직렬화 대기 상한으로 잠금 충돌 방지 |
| MAX_FIRE_HOPS | 2 | 근거 재조사 무한 루프와 토큰 폭주 차단 |

## 4. 낙관적 갱신·우아한 저하·영속화
- 즉시 반영: `POST /api/feedback` 가중치·상태 + `localStorage(mangroo:v1:state)`  되돌리기: `previous_state` + `client_seq` 멱등 복원 및 `R` 데모 리셋
- 저하: 출처별 `SourceReceipt(status="degraded")`, `app.html` 3단 캐스케이드(`LIVE → SNAPSHOT Network-First → Golden`)

## 5. 정확성 (증거 없으면 `미확인`)
- 활성성: 테스트·수집·SW 타임아웃 상한 — 근거: `mangroo/traces/` (실 API 키·실제 모바일 QR 네트워크는 `미확인`)
- 교착 부재: `RLock` + SQLite `WAL` + `BEGIN IMMEDIATE` + `busy_timeout=5000ms` — 근거: `mangroo/traces/`
- 선형 가능성: `event_seq` 단조 재접기(`[B,A]==[A,B]`) — 근거: `mangroo/traces/`

## 6. 검증 (실행 가능한 명령)
- VerifyCmd: `python3 -m unittest discover -s tests -v` · `python3 scripts/doctor_repo.py`
- 부딪치면 정확성이 체감 속도보다 앞선다.
