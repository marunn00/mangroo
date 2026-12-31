# MANGROO (望樓) Master SSOT — 구조·목표·핀포인트·OSS 청사진 정본

> 이 문서는 분산된 기획·대화 기록을 `mangroo/` 저장소 내부에 영속 고정한 단일 정본(SSOT)이다.
> AI Studio(AIS) 환류·검수·고도화 팩은 이 문서와 실제 코드 실측치를 결합해 `python3 scripts/export_ais_pack.py`로 자동 생성한다.

---

## 1. 북극성 목표 & 11항목 AI Agent 정의서 (교수 평가 루브릭 1:1 정합)

- **한 줄 목표:** 사용자가 지정한 관심 기업·산업의 **1차 출처(공시·입찰·고시)**를 선행 감시해, 마지막 열람 이후 **새로 달라진 사실(Δ)과 정정, 긍정/우려 균형 시각, 더 읽을 거리**를 원문 근거 스팬과 함께 제시하는 개인 리서치 에이전트.
- **MVP 1급 대상(5+1종):** ① 법정·정정 공시(OpenDART) ② 공공 입찰·사전규격·낙찰(나라장터+`.hwpx`) ③ 정부 고시·보도자료 ④ 사실 전달·재탕 기사 ⑤ 해설·전망 + ⑥ 시연용 즉석 X-Ray 루머 텍스트(`T4` 대비 증명).
- **명시적 제외:** 학술 논문, 상품·약관, 위키 토끼굴, 네이버 검색 API(2026-09 특약 금지), 나무위키 크롤링, 투자 권유(매수·매도·목표가), 기사 원문 전재, 외부 자동 발송.

| # | 항목 | 현재 코드 1:1 대응 계약 |
|---:|---|---|
| 1 | 목표 | 1차 출처 변화(Δ)·정정·스탠스 균형·맞춤 더 읽을 거리 제공 |
| 2 | 입력/출력 | 입력: 시드·렌즈(`≤300토큰`)·`last_seen_at`·피드 / 출력: 기업 A-Z·4축 보정 매칭·3줄 정정 Diff·12필드 통합 추출·CAMS 원문 스팬·더 읽을 거리 |
| 3 | 하지 않는 일 | 투자 권유·원문 전재·네이버 API/나무위키 수집·근거 없는 `VERIFIED` 확정·외부 쓰기/발송·`index.html` 기능 확장 |
| 4 | 도구와 권한 | **읽기:** OpenDART·나라장터 3-API·RSS·GDELT·HTML-Diff·Wikipedia/Wikidata·로컬 SQLite(SSRF 전 홉 차단·`<UNTRUSTED_DOC>` 펜싱) / **쓰기:** 로컬 SQLite 원장·스냅샷 생성만 허용 |
| 5 | 사람 승인 | 초기 관심 지도 확정, `CONFLICT`/`UNVERIFIABLE` 보류 최종 판단, 외부 패키지 설치 및 `git push` |
| 6 | 피드백 신호 | CAMS 원문 스팬 부분문자열 일치, 독립 원출처 수·위계(`T1>T2>T3>T4`), `rcept_no`/`bidNtceNo` 역순 수렴, 사용자 피드백(`중요`/`관심 없음`/`틀림`) |
| 7 | 종료 조건 | **성공:** 원문 스팬+균형 슬롯 충족 / **예산:** 출처 `5s`, 재시도 `2회`, `FIRE` `2회`, 일 LLM `40회`, 본문 `4,000자` / **진전 없음:** 2회 재조사 후 신규 근거 0건 중단 / **이관:** 상충·투자판단 요청 시 `보류` 이관 |
| 8 | 실패 시 동작 | 장애 출처만 `degraded` + 3회 연속 실패 시 `cooldown` 격리, `app.html` 3단 저하(`LIVE → SNAPSHOT Network-First 2.8s → Golden`) |
| 9 | 기록할 것 | `SourceReceipt`(지연·상태), 이중 시간 4컬럼(`valid_at·invalid_at·ingested_at·superseded_by`), `source_health`, `failed_fetches`(DLQ), `event_traces` |
| 10 | 평가 기준 | 실데이터 50~100건 목표: 중복 `F1 ≥ 0.80`, `P@10 ≥ 0.75`, 정정 누락 `0`, 무근거 확정 `0`, CAMS 인용 일치율 *(현재 실키 미투입으로 오프라인 합성만 실측 완료)* |
| 11 | 비교 대상 | ① 사람 수작업 대조 ② 단순 키워드 RSS 규칙 코드(재탕 폭주·정정 누락) ③ 범용 LLM 단발 질의(열람 경계·사후 정정 추적 불가) |

---

## 2. 불변 아키텍처 · 수학 · 인식론 · 품질 헌법

### A. 2 Entry Surfaces × 1 Bi-Temporal Core × 3 Living Loops
1. **Surface 1 (`index.html` — 동결):** 과제 소개·기술 브리프 정적 쇼케이스. 기능 추가 중단.
2. **Surface 2 (`app.html` + `manifest.webmanifest` + `sw.js` — 실앱):** 맥 발표(`LIVE`, 10 API) + 청중 QR 최소 PWA(`SNAPSHOT`, `2800ms` Network-First + `generated_at` 배지).
3. **Core (`SQLite WAL` 단일 파일):** `ledger.py`(Bi-Temporal·단조 Fold·FTS5) + `graph.py`(4테이블·역전 PPR·MaxSim·2-Hop) + `chunker.py` & `vector_store.py`(Hybrid Parent-Child + 0-토큰 맥락 머리말 + 표/조항 원자 보존 + CAMS 오프셋) + `shadow_decay.py`(FadeMem 90일 동면·재각성).
4. **3 Living Loops:** ① `sources/registry.json` → `http_gate.py`(SSRF·macOS Keychain TLS·304·CP949·ZIP 폭탄·DLQ) → 8종 어댑터 → `normalizer.py`(MinHash LSH·출입처·펜싱) ② `models.py` 12필드 통합 추출(추가 LLM 호출 0) + `verifier.py`(FIRE 2-hop·DeepTRACE) + `stance_balancer.py` ③ `lens_runner.py`(≤300토큰·내용해시 캐시) + `more_reading.py`(위키·유튜브·블로그 $\delta_{\text{format}}$) + `feedback` 5초 되돌리기.

### B. 7대 수학·인식론 불변식 (`contracts/briefing_v2.schema.json`)
1. **`SUPERSEDED_BY` 역전 PPR:** 권위 흐름은 반드시 `old → new`로 역전해 최신 정정이 1위가 되며 `superseded` 노드는 기본 마스킹.
2. **클러스터 `MaxSim` + 2-Hop 사각지대:** 단일 평균 중심점·`1 - cos` 금지. 다중 클러스터 `MaxSim`과 내 개체 그래프 2-Hop 미열람·반대 링으로 사각지대 정의.
3. **단조 보정 4축 매칭률:** 원시 코사인 `%` 표기 금지. `entity_lens_maxsim · novelty_delta · source_authority · opposing_signal` 4축 + 단조 보정 `0~100`.
4. **반대 의견 4유형:** `AMENDS`(3줄 Diff 교체) · `ATTACK`(사실 모순) · `UNDERCUT`(숨은 전제 훼손) · `OPINION`(공통 합의 vs 전제 A/B 분리).
5. **CAMS 원문 스팬 귀속:** 모든 확정 주장은 `(claim_id, source_doc_id, quote, char_start, char_end, verified)` 필수.
6. **글 구분 2배지:** 출처 위계(`T1 공식 | T2 기관 | T3 보도 | T4 비공식`) × 진술 양상(`발표 사실 | 정정 Δ | 절차 진행 | 전망·보류`).
7. **추가 LLM 호출 0회 12필드 통합 추출 + 중립 3분리:** `provenance_hops(0..3)`, `stance_gate(has_stance|factual_only|noise)`, `stance_polarity(support|oppose|mixed|none)`, `neutral_bucket(primary_fact|contested_core|low_signal_noise|directional)`, `framing_axis`, `hidden_premise`, `stakeholders{gain,risk,decision_maker}`, `omissions`, `half_life`, `polarity_x`, `intensity_y`, `pragmatic_warning`.

### C. 품질 기준 헌법 (`P1 정확성 > P2 검증 > P3 체감/명료 > P4 장식`)
- **조작감·반응성:** `<100ms` 즉각 반응, 코요테 유예(`UNDO_GRACE_MS`), 2프레임 정정 강조, 낙관적 UI + 원자적 롤백 + 타임아웃 재조회, 우아한 저하.
- **내부 정확성:** 활성성(모든 외부 호출·재시도·SW 타임아웃 상한), 교착 부재(`RLock` + SQLite `WAL` + `BEGIN IMMEDIATE` + `busy_timeout=5000ms`), 선형 가능성(`event_seq` 단조 재접기 `[B,A]==[A,B]`). 미측정 항목은 반드시 `미확인` 표기.

---

## 3. 핵심 핀포인트 이행 원장 (구현 완료 vs 미완료·핵심 공백)

| 구분 | 영역 | 현재 상태 | 실제 근거 / 남은 공백 |
|---|---|---|---|
| **DONE** | Bi-Temporal 원장·FIRE·DeepTRACE·X-Ray | 완료 | `test_01~05` PASS, `eval_harness` `dup_f1=1.0`, 정정누락 `0`, 무근거확정 `0` |
| **DONE** | `briefing_v2.schema.json` + PWA 셸 + QR SVG | 완료 | `test_06` PASS, `index.html` 무수정 동결, `sw.js` 2800ms Network-First |
| **DONE** | 기업 A-Z 도시에 + 4테이블 Graph + 역전 PPR + 스탠스·더읽을거리 | 완료 | `test_07~08` PASS, `/api/dossier/{corp}`, `/api/reading/{event_id}` 연결 |
| **DONE** | 선언형 `sources/registry.json`(11종+차단2종) + Hybrid Parent-Child 청커/VectorDB | 완료 | `test_09~10` PASS, `validate_sources.py` OK, 표·조항 원자 보존 + 0-토큰 맥락 머리말 |
| **DONE** | 공용 `http_gate.py`(macOS Keychain TLS·304·CP949·ZIP폭탄·DLQ) + 8종 어댑터 + `normalizer.py` | 완료 | `test_11~14` PASS, `POST /api/collect?sources=core\|all` 연결 |
| **DONE** | 12필드 통합 추출 + 2단 게이트 + 중립 3분리 + 스냅샷 투영 | 완료 | `test_14_unified_extract_contract.py` PASS, `/api/briefing`·`/api/xray`·`live_snapshot.json` 반영 |
| **GAP · P0** | **프론티어 오픈소스·상용 서비스 미부착 (최우선 해결 과제)** | **미착수** | 선택 패키지(`fastapi`·`sqlite-vec`·`trafilatura`·`chonkie`·`docling` 등) 전부 미설치, 프론트 OSS 그래프/UI 미부착, 실API 키 5종 전부 비어 있음 |
| **GAP · P1** | **`app.html` 맥북 3-Zone × 4-Tab 리디자인 & 12필드 연동** | **미착수(드리프트)** | 백엔드는 `extract` 12필드를 내려주나 `app.html`은 구 3열 레이아웃 유지 중(`extract` 12필드·중립 3분리 필터·2D 지도·`⌘K` 미연결) |
| **GAP · P1** | **실데이터 라이브 수집 50건+ & 실벤치마크 측정** | **미확인** | `OPENDART_API_KEY`·`KONEPS_SERVICE_KEY`·`LLM_API_KEY` 미주입 → 합성 F1만 존재, 실데이터 `P@10`/`F1`/지연 미측정 |
| **BLOCKED** | `.github/workflows/` 원격 반영 & 휴대폰 QR 실접속 | 보류 | OAuth `workflow` 스코프 부재로 `.github/` 커밋 제외 유지 · `git push`는 사용자 승인 대기 |

---

## 4. 프론티어 오픈소스·상용 서비스 2-Tier 부착 원칙 (손수 구현 관성 탈피)

기존의 "모든 것을 stdlib로만 손수 구현" 관성 때문에 프론트엔드·청킹·RAG·실데이터 품질이 장난감 폴백에 머무는 병목을 아래 **2-Tier 원칙**으로 구조 해소한다:

1. **Tier 0 — Core Safe Floor (유지):** 기존 Python stdlib + 오프라인 스냅샷 폴백은 삭제하지 않고 시연장 무장애 보험으로 유지한다.
2. **Tier 1 — Frontier Opt-In Layer (명시적 승인 후 즉시 부착 대상):**
   - **Frontend (`app.html` 4-Tab 맥 워크스페이스):** 손수 그린 좁은 SVG 대신 검증된 경량 오픈소스(예: `Cytoscape.js` 또는 `Apache ECharts` / `Sigma.js`로 900px+ 2-Hop 밸류체인 & 2D 극성×근거 지도 구현, `⌘K` 커맨드 팔레트, `Linear × Readwise × AlphaSense × Heptabase` 3-Zone 셸)를 로컬 벤더링 또는 단일 빌드 청사진으로 즉시 부착한다.
   - **DB · Chunking · RAG · Embeddings:** 기존 `chunker.py` / `vector_store.py` 어댑터 경계 뒤에 `trafilatura`(본문 수화) · `Docling`/`Chonkie`(구조 청킹) · `sqlite-vec` 또는 `Qdrant`(실벡터 검색) · 한국어 강점 임베딩(`BGE-M3` 또는 Gemini/OpenAI 임베딩) + 리랭커를 승인 설치로 플러그인한다.
   - **Live Sources & Commercial APIs:** 0-키 라이브 스모크(`GDELT DOC 2.0`, `긱뉴스 RSS`, `정책브리핑 RSS`, `Wikipedia REST v1`, `Wikidata`)를 즉시 가동하고, 키 투입 시 `OpenDART` + `나라장터` + 선택형 `Exa`/`Jina Reader`/`LLM_API_KEY`로 50건+ 실데이터 스냅샷을 생성한다.

---

## 5. 마일스톤 크리티컬 패스 (2026-12-26 → 12/31 제출 → 01/05 발표)

1. **트랙 A (즉시 · 청사진 & OSS 부착 결정):** `export_ais_pack.py`로 AIS에 최신 실코드·공백을 동기화 → 프론트 OSS + RAG/청킹 OSS + 라이브 소스 3축 부착 청사진 확정.
2. **트랙 B (D-4~D-3 · 프론트 4-Tab + OSS 부착 + 0-키 라이브 수집):** `app.html` 맥 3-Zone × 4-Tab(`extract` 12필드·중립 3분리·OSS 2-Hop/2D 지도·`⌘K`) + 승인된 RAG/본문 추출 OSS 부착 + 무키 소스 실수집 1차 검증.
3. **트랙 C (D-2~D-1 · 실키 수집 & 실측 벤치마크 Freeze):** `OPENDART`/공식 RSS 50건+ 수집 → `eval_harness` 실측 → `export_snapshot.py` 동기화 → 12/31 Freeze & `ais-receipt --share-check` PASS.
4. **트랙 D (01/05 발표):** 맥 16:9 `app.html` LIVE 시연 + 마지막 슬라이드 QR(Pages Snapshot PWA 3초 체험).
