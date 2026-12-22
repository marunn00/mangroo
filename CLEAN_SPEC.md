# CLEAN_SPEC: MANGROO Tier 1 Backend
<!-- 35줄 이하. 모르는 칸은 `미확인`으로 둔다. -->

## 1. 계약·경계
- 입력: OpenDART·나라장터·공식 RSS·`.hwpx`·렌즈(`≤300토큰`)·API JSON  출력: Bi-Temporal 이벤트·3줄 Diff·X-Ray·3값 판정(`VERIFIED|CONFLICT|UNVERIFIABLE`)
- 하지 않는 것: 네이버 검색 API 연동, 원문 전재, 외부 패키지 설치, 투자 권유
- 외부 호출마다: `FETCH_TIMEOUT_SEC=5`, `MAX_RETRIES=2`, 응답 바이트 캡, SSRF 검증

## 2. 상태 머신
- 상태: `active | superseded | shadow` (수집기는 `ok | degraded`, 판정은 `VERIFIED | CONFLICT | UNVERIFIABLE`)
- 전이: `active→superseded`(상위 `event_seq` 도착) · `active→shadow`(90일 무변화) · `shadow→active`(정정 공시 각성)
- 종료 상태(`superseded`)에서 `active`로 돌아오는 길: 없음(단조 `event_seq` 재접기로 신규 리비전이 `active`)

## 3. 조작감·안정성 상수 (값마다 이유 한 줄)
| 상수 | 값 | 이유 |
|---|---|---|
| INSTANT_FEEDBACK_MS | 100 | 이보다 늦으면 피드백 클릭이 씹힌 느낌 |
| FETCH_TIMEOUT_SEC | 5 | 느린 1차 출처 1곳이 전체 수집을 막지 않게 절단 |
| SQLITE_BUSY_TIMEOUT_MS | 5000 | 단일 쓰기 직렬화 대기 상한으로 잠금 충돌 방지 |
| MAX_FIRE_HOPS | 2 | 근거 재조사 무한 루프와 토큰 폭주 차단 |

## 4. 낙관적 갱신·우아한 저하
- 즉시 반영하는 것: `POST /api/feedback` 가중치·상태  되돌리는 길: 응답 `previous_state` 보관 + `client_seq` 멱등 복원
- 느리거나 실패하면: 출처별 `SourceReceipt(status="degraded")` 반환, LLM 키 부재·40콜 초과 시 결정론 오프라인 폴백

## 5. 정확성 (증거 없으면 `미확인`)
- 활성성: 테스트·수집 루프 상한(`FETCH_TIMEOUT_SEC=5`, `MAX_FIRE_HOPS=2`) — 근거: `mangroo/traces/` (실 API 키 응답은 `미확인`)
- 교착 부재: `RLock` + SQLite `WAL` + `BEGIN IMMEDIATE` + `busy_timeout=5000ms` — 근거: `mangroo/traces/`
- 선형 가능성: `event_seq` 단조 재접기(`[B,A]==[A,B]`) — 근거: `mangroo/traces/`

## 6. 검증 (실행 가능한 명령)
- VerifyCmd: `python3 -m unittest discover -s tests -v`
- 부딪치면 정확성이 체감 속도보다 앞선다.
