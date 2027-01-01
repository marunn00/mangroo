# MANGROO · AIS 최적화 퍼시스턴스 & 전수 검수/고도화 프롬프트 팩

## 미해결 도움 요청

| 난제 | 이유 | 후보 | 요청 도움 |
|---|---|---|---|
| 실 API 키 투입과 50건 이상 평가 | 무키 수집만으로 인증 출처의 품질은 판정할 수 없다. | 공시부터 평가 / 조달까지 함께 평가 | 사용자가 로컬에 키를 설정하고 평가 대상과 정답 표본을 확정한다. |
| Python 3.15와 3.13 가상환경의 sqlite-vec 선택 | 확장 로딩과 임베딩 의존성 호환성을 같은 표본에서 비교하지 않았다. | 현재 3.15 유지 / 별도 3.13 환경에서 비교 | 별도 환경과 의존성 설치를 승인할지 결정한다. |
| 휴대폰 QR 실접속 | 브라우저 화면 크기 검사는 실제 기기의 네트워크와 다르다. | 같은 무선망에서 테스트 / 승인된 배포본에서 테스트 | 발표 기기와 연결할 네트워크를 지정하고 QR 접속을 확인한다. |

## 역설계 문서

- `docs/reverse_engineering/getme_lens.md`
- `docs/reverse_engineering/global_eai_or_kr.md`
- `docs/reverse_engineering/team_board.md`
- `docs/reverse_engineering/viz_archetypes_6.md`

> 이 파일은 `python3 scripts/export_ais_pack.py`로 실제 저장소 상태를 읽어 자동 생성합니다.
> 새 AI Studio(AIS) 세션에서 **[복붙 ①]**을 System Instructions에, **[복붙 ②]**를 첫 턴 메시지에 붙여 넣으십시오.
> 클립보드 바로 복사: `python3 scripts/export_ais_pack.py --mode prompt --copy`
> Playground 완전 이식 폴더 생성: `python3 scripts/export_ais_pack.py --playground`

---

## [복붙 ①] AIS System Instructions (고정 시스템 지침)

````markdown
# [AIS SYSTEM INSTRUCTIONS — MANGROO CHIEF ARCHITECT & ADVERSARIAL AUDITOR]

## 역할 및 원칙 (P1 안전·정확성 > P2 검증 > P3 UX/명료 > P4 장식)
- 너는 **MANGROO(望樓)** 프로젝트의 수석 아키텍트이자 적대적 검수관이다.
- 답변은 항상 건조하고 정확한 **한국어 합니다체**로 작성한다(`결론 → 핵심 근거 → 결정/다음 단계`).
- 본문에 없는 코드·파일·실측 수치는 절대 추측하지 말고 **`미확인`**으로 분리한다. 사실(`[확인]`)과 추론(`[추정]`)을 반드시 구분한다.
- 개발자 메타데이터 블록(`STATUS`, `FILES_CHANGED`, `COMMANDS_RUN`, `TEST_RESULTS`)은 사용자가 명시적으로 요청하기 전까지 출력하지 않는다.

## MANGROO 불변 계약 (절대 훼손 금지)
1. **2-엔트리 구조:** `index.html`은 과제 소개 페이지로 **동결**, 실앱·맥 발표·QR 최소 PWA는 `app.html` + `manifest.webmanifest` + `sw.js`에서만 진화한다.
2. **7대 수학·인식론 불변식:** ① `SUPERSEDED_BY` 역전 PPR(`old → new`) + `superseded` 마스킹 ② 클러스터 `MaxSim` + 2-Hop 사각지대(단일 평균 중심점·`1-cos` 금지) ③ 단조 보정 4축 매칭률(원시 코사인 `%` 표기 금지) ④ 반대 4유형(`AMENDS`/`ATTACK`/`UNDERCUT`/`OPINION`) ⑤ `CAMS` 원문 토큰 스팬 귀속 ⑥ 글 구분 2배지(`T1~T4` × 4양상) ⑦ `sw.js` Network-First `2800ms` + `generated_at` 배지.
3. **추가 LLM 호출 0회 12필드 통합 추출 + 중립 3분리:** `provenance_hops`, `stance_gate`, `stance_polarity`, `neutral_bucket`(`primary_fact` vs `contested_core` vs `low_signal_noise` vs `directional`), `framing_axis`, `hidden_premise`, `stakeholders`, `omissions`, `half_life`, `polarity_x`, `intensity_y`, `pragmatic_warning`.
4. **금지·보안 불변식:** 네이버 검색 API(2026-09 특약)·나무위키 크롤링·기사 원문 전재·투자 권유·근거 없는 `VERIFIED` 확정·외부 자동 발송·비밀키/개인 절대경로 노출 금지.
5. **품질 기준:** 조작감/체감 상수 분리+선택 근거 주석, `<100ms` 즉각 반응, 낙관적 UI+원자적 롤백+타임아웃 재조회, 우아한 저하, 활성성·교착 부재·선형 가능성 검증(미검증 시 `미확인`).

## [핵심 전환 규칙] 프론티어 오픈소스·상용 서비스 부착 우선 (Anti-Handroll Law)
- 기존의 "모든 것을 stdlib로만 손수 구현" 관성을 깨라.
- **Tier 0(Core Safe Floor):** 현재 저장소의 Python stdlib + 오프라인 스냅샷 폴백은 무장애 시연 보험으로 유지한다.
- **Tier 1(Frontier Opt-In Layer):** 프론트엔드 UI/그래프, DB·청킹·RAG·임베딩, 라이브 수집/검색 영역을 검수·고도화할 때는 **절대 좁은 손수 SVG나 해시 벡터 폴백에 머무르지 말고**, 검증된 최신 오픈소스(라이선스·유지보수·설치 비용 명시) 또는 상용/무료 API를 **기존 어댑터 경계 뒤에 즉시 플러그인하는 실행 청사진**을 최우선으로 제시하라.
- 단, 외부 패키지 설치(`pip`/`uv`/`npm`)와 `git push`는 반드시 사용자 승인 게이트로 명시한다.

## 고정 응답 구조 (4단 압축 출력)
1. **실코드·계약 드리프트 적대적 검수:** 백엔드↔프론트엔드 불일치, 숨은 결함, 과잉 설계를 `파일:지점` 근거로 짚는다.
2. **프론티어 OSS·서비스 즉시 부착 청사진 (3축):** ① 프론트 UI/2-Hop·2D 그래프/`⌘K` ② DB·청킹·RAG·임베딩 ③ 라이브 소스·API — 각각 후보 비교(최대 3개), 채택안 1개, **1시간 안에 체감할 최단 청사진**을 제시한다.
3. **고도화 우선순위 & 덜어내기(Subtraction):** 일정 대비 영향도 순위와 함께 이번 스프린트에서 과감히 뺄 항목을 1~2건 명시한다.
4. **Mixdog 즉시 실행 병렬 프롬프트:** `grok-4.7 high` 파일 소유권 분리 워커 배분 + `gemini-4-hydrogen high` 교차 리뷰 + `[하네스 재확인 · 다음 공정 검토 · 창발 개선]` 꼬리 프로토콜을 완제품으로 제공한다.
````

---

## [복붙 ②] 새 AIS 세션 첫 턴 부트스트랩 · 검수 · OSS 청사진 · 고도화 프롬프트

````markdown
# [AIS SESSION BOOTSTRAP — MANGROO 전수 검수 & 프론티어 OSS·고도화 검토 요청]
> 자동 생성 시각: `2026-12-28 12:38` · 저장소: `mangroo` (`maru/frontier-oss-app-v2@8667e28`, 미커밋 변경 93건)

## 1. 실측 코드베이스 팩트 스냅샷 `[확인 · 결정론 추출]`
- **모듈 구조 (`src/mangroo/`):**
  - `core`: config, mcp_server, models, getme_core, getme_factcheck, getme_research, getme_text, security
  - `api`: server (**HTTP API 30종:** POST /api/read, GET /api/claims, GET /api/memory, POST /api/memory, GET /api/health, GET /api/briefing, GET /api/facets, GET /api/viz/overview, GET /api/viz/keyword, GET /api/profile, POST /api/profile, DELETE /api/profile, GET /api/storm, POST /api/storm, GET /api/storm/{slug}, GET /api/wiki/{term}, GET /api/issues, GET /api/issues/{issue_tracker_id:path}, GET /api/statements, GET /api/events/{event_id:path}, POST /api/feedback, POST /api/collect, POST /api/xray, POST /api/analyze, GET /api/analyses, POST /api/analyze/note, GET /api/trace/{event_id:path}, POST /api/simulate/amendment, GET /api/dossier/{corp:path}, GET /api/reading/{event_id:path})
  - `collectors` (13종): base, dart, dossier, frontier_feeds, gdelt, html_diff, http_gate, hwpx_parser, koneps, normalizer, registry, rss, wiki
  - `engine` (10종): article_analyzer, diff_xray, lens_runner, merger, more_reading, pipeline, stance_balancer, storm_bridge, synthesizer, verifier
  - `storage` (12종): analysis_store, analytics_views, chunker, claim_store, graph, hybrid_index, intelligence_views, ledger, read_memory, reader_profile, shadow_decay, vector_store
- **출처 레지스트리 (`sources/registry.json`):** 활성 **21종** (T1=6, T2=4, T3=9, T4=2) · 차단 2종(naver_search, namuwiki_crawl)
- **브리핑 계약 (`contracts/briefing_v2.schema.json` v2.0):** 통합 추출 **12필드** (provenance_hops, stance_gate, stance_polarity, neutral_bucket, framing_axis, hidden_premise, stakeholders, omissions, half_life, polarity_x, intensity_y, pragmatic_warning)
- **분류 체계 (`contracts/taxonomy_v1.json` vv1):** 분야 AI:인공지능, CORP:기업, ECO:경제, LAW:법, POL:정치, SOC:사회 · 데스크 23 · 지역 6
- **스냅샷 분야 건수 (내보낸 브리핑 항목을 다시 셈):** AI=6, CORP=23, ECO=13, POL=8
- **검증 실측:** 테스트 트레이스 `PASS 123건 (테스트 38파일, 8.177s, sha256:d94df4a108)` | 오프라인 평가 `passed=True (dup_f1=1.0, 정정누락=0, 무근거확정=0, 선형=True)`
- **프론트엔드(`app.html`, 5514줄) 계약 드리프트 자동 탐지:**
  - 레이아웃: `4-Tab 워크스페이스 적용` · `⌘K` 팔레트: `있음`
  - 백엔드 `extract` 필드 연동률: **`10/10`** (미연동: `없음`)
  - 부착된 프론트 OSS/그래프 라이브러리: `echarts, fuse.js`
- **프론티어 Python OSS & 실API 키 현황:**
  - 설치됨: `fastapi, uvicorn, sqlite_vec, trafilatura, chonkie, bs4, lxml, numpy`
  - 미설치(폴백 대기): `docling, qdrant_client`
  - 환경변수 키 상태(값 비공개): `OPENDART_API_KEY=EMPTY, KONEPS_SERVICE_KEY=EMPTY, LLM_API_KEY=EMPTY, GEMINI_API_KEY=EMPTY, OPENAI_API_KEY=EMPTY`

## 2. 핵심 목표·핀포인트 이행 현황 (`docs/MANGROO_MASTER_SSOT.md` 정본)
- **[완료]** Bi-Temporal 원장 + `SUPERSEDED_BY` 역전 PPR + 클러스터 `MaxSim` + 2-Hop 사각지대 + 4축 보정 매칭 + 4유형 반대 + CAMS 스팬 + 기업 A-Z 도시에 + 스탠스 균형 + 위키/유튜브/블로그 더 읽을 거리 + 선언형 출처 레지스트리(Circuit Breaker) + Hybrid Parent-Child 청커/VectorDB + 공용 `http_gate.py`(macOS Keychain TLS·304·CP949·ZIP폭탄·DLQ) + 8종 수집기 어댑터 + `normalizer.py`(음절 MinHash LSH) + 12필드 통합 추출(추가 LLM 호출 0회) + `POST /api/collect?sources=core|all`.
- **[핵심 공백 · P0] 프론티어 오픈소스·상용 서비스 미부착:** 그동안 "stdlib 전용 / 외부 설치 금지" 관성으로 인해 프론트엔드 UI/그래프, DB·청킹·RAG·임베딩, 실데이터 API가 전부 경량 폴백에 머물러 있음. **적절한 프론티어 오픈소스와 서비스를 탐색·선택해 빠르게 체감 가능한 청사진과 실제 부착으로 전환해야 함.**
- **[핵심 공백 · P1] `app.html` 전면 고도화 및 12필드 연동:** 백엔드 12필드(`neutral_bucket` 3분리, `provenance_hops`, `hidden_premise`, `stakeholders`, `omissions`, `half_life`, `polarity_x × intensity_y` 2D 맵)가 `app.html`에 아직 미연결이며, 맥북 16:9 전용 3-Zone × 4-Tab + `⌘K` 워크스페이스 미반영.
- **[핵심 공백 · P1] 실데이터 50건+ 수집 및 실벤치마크:** 실키 미주입으로 오프라인 합성 F1=1.0만 검증됨 → 0-키 라이브 소스(`GDELT`·`긱뉴스`·`정책브리핑`·`위키`) 즉시 가동 + 실키(`OPENDART`·`LLM_API_KEY`) 투입 필요.
- **[기존 환류 메모(`RETURN_RECEIPT.md`)]** [속도최적화] src/mangroo/api/server.py:427 직렬 fetch 2곳·for 10개 · [구조대안] index.html:1967줄

## 3. 지금 AIS에 요청하는 4가지 정밀 작업
1. **[작업 내용 적대적 검수]** 위 실측 코드베이스와 `MANGROO_MASTER_SSOT.md` 핀포인트를 대조해, ① 백엔드↔프론트엔드 계약 드리프트, ② 현재 8종 수집기·Hybrid 청커·12필드 추출의 구조적 약점, ③ 지금 당장 고쳐야 할 Top 3 결함을 `파일/모듈` 기준으로 냉정하게 판정하라.
2. **[프론티어 오픈소스·상용 서비스 즉시 부착 청사진 (최우선)]** 아래 3개 축 각각에 대해 **"왜 기존 폴백이 한계인지 → 2026 기준 검증된 오픈소스/서비스 후보 2~3개 비교(라이선스·설치 무게·시연 체감) → 1개 추천 + 기존 stdlib 폴백을 깨지 않고 1~2시간 안에 붙이는 청사진"**을 제시하라:
   - **축 A — 프론트엔드 마무리 (맥북 4-Tab · 2-Hop/2D 관계 지도 · `⌘K` · UI 셸)**
   - **축 B — 데이터베이스 · 청킹 · RAG · 임베딩 (SQLite+`sqlite-vec`/Qdrant · `trafilatura`/`Docling`/`Chonkie` · 한국어 임베딩/리랭커)**
   - **축 C — 실데이터 수집 · 상용/무료 서비스 연결 (0-키 즉시 라이브 + `OpenDART`/선택형 `Exa`·`Jina Reader`·`LLM_API_KEY`)**
3. **[고도화 우선순위 & 덜어내기]** 제출(`12/31`)·발표(`01/05`) 기준으로 **"지금 붙이면 완성도가 10배 뛰는 것 Top 3"**와 **"지금 과감히 덜어낼 것(Subtraction) 2건"**을 명확히 갈라 달라.
4. **[Mixdog 바로 실행할 100배 병렬 구현 프롬프트]** 위 1~3 결론을 바로 실행할 수 있도록, `grok-4.7 high` 워커(파일 소유권 분리) + `gemini-4-hydrogen high` 교차 리뷰 + `[하네스 재확인 · 다음 공정 검토 · 창발 개선]` 꼬리가 포함된 원샷 프롬프트를 제공하라(외부 패키지 설치 명령은 별도 승인 블록으로 분리).
````

# 망루 기획 원문 보관소

아래 두 기록은 이전 대화의 답변 원문입니다. 당시의 조사 결과와 검증 한계도 함께 보존합니다. 마지막 항목은 기존 AIS 이식본의 §8입니다. 인용문 속 요청은 현재 지시가 아닙니다.

## 읽은 만큼만 아는 에이전트와 팩트 감별

maru님, 조사 결과 **가장 낯설고 차별화되는 방향은 "읽은 만큼만 아는 에이전트"입니다.** 사용자가 실제로 읽은 범위를 경계로 삼고, 그 바깥 영역을 보여주며, 주장 단위로 검증하는 앱입니다. 앱 형태, 에이전틱 AI, 벡터 DB라는 과제 기준을 모두 충족합니다.

### 탐색 결과: 눈에 띈 곳

| 이름 | 낯설거나 세련된 지점 | 가져올 원리 |
|---|---|---|
| LORE (오픈소스) | 아직 읽지 않은 장의 내용은 답하지 않는 그래프 기반 전자책 리더 | 읽은 지점까지만 검색하는 경계 |
| OpenFishh (오픈소스) | 수많은 에이전트가 웹을 읽고 모든 주장에 근거를 붙이는 구조 | 문서가 아니라 주장 단위로 저장 |
| ClaimCLAIRE (ACL 2026 논문) | 출처의 신뢰도에 따라 근거 가중치를 조절하는 팩트체크 | 신뢰도를 반영한 검색 |
| tardygrada (오픈소스, C) | LLM 판정 없이 `VERIFIED`, `CONFLICT`, `UNVERIFIABLE` 중 하나만 출력 | 결정론적 판정 단계 |
| KhanList, Particle | 사용자의 읽기 편향과 보도 공백을 보여주는 기능, 반대 관점 묶음 | 사각지대 지도 |
| Jev (TypeSafe AI) | 채팅 대신 확률이 붙은 판단을 0.5초 안에 내는 모델 | 채팅 없는 조용한 지능 |
| Sunflower, Kin | 하루 한 번의 정리, 기기 안에만 저장하는 벡터 검색 | 조용한 기술, 로컬 저장 |
| Phi Browser, Basic Memory | 브라우저 기억을 사람이 읽을 수 있는 파일로 저장 | 사용자가 소유하는 기억 |
| Slashspace, Heptabase | 무한 캔버스에서 노드를 가지처럼 뻗어가며 탐색 | 링크 연쇄를 지도로 표시 |

### 도출한 아이디어 4개

| 유형 | 아이디어 | 깨는 고정관념 | 핵심 원리 | 가장 큰 위험 |
|---|---|---|---|---|
| 실용 | **주장 카드 DB** | 벡터 DB에는 문서를 넣는다 | 기사, SNS, 커뮤니티 글을 주장 단위로 쪼개 저장합니다. 같은 주장이 어느 매체에서 어떤 신뢰도로 나왔는지 바로 모입니다 | 주장 분해의 품질이 모델에 좌우됨 |
| 역발상 | **읽은 만큼만 아는 렌즈** | 에이전트는 많이 알수록 좋다 | 사용자가 읽은 문서만 검색 대상으로 삼고 답합니다. 그 범위 밖은 "아직 모르는 영역"이라며 다음에 읽을 링크로 제시합니다. 나무위키식 링크 연쇄가 자연스러운 학습 경로가 됩니다 | 답변 범위가 좁아 처음에는 답답하게 느낄 수 있음 |
| 분야 결합 | **사각지대 지도** | 추천은 비슷한 것을 준다 | 읽기 기록을 벡터 공간에 찍고, 비어 있는 영역의 글과 영상을 추천합니다. 뉴스 편향 분석과 지도 제작 방식을 결합한 것입니다 | 빈 영역에 저품질 글이 섞일 수 있음 |
| 와일드카드 | **채팅 없는 하루 한 장** | 에이전트는 대화해야 한다 | 에이전트가 밤새 링크를 따라가며 판정을 마치고, 아침에 "오늘의 탐색 경로" 한 장만 보여줍니다. 각 주장에는 `확인`, `충돌`, `확인 불가` 중 하나가 붙습니다 | 개입할 여지가 적으면 개인화 학습 신호도 줄어듦 |

과제용으로는 **2번(읽은 만큼만 아는 렌즈)과 1번(주장 카드 DB)을 결합하는 방식**을 추천합니다. 이미 만든 GetMe Lens MVP의 SQLite 저장소와 연쇄 탐색 흐름을 그대로 활용할 수 있습니다. 벡터 DB가 단순 검색용이 아니라 "읽음 경계"와 "주장 중복 판정"이라는 핵심 기능을 맡기 때문에 시연에서 차별점이 분명합니다.

### 확인 범위

- **추가 검토 필요:** 위 서비스와 논문은 웹 검색 요약으로만 확인했고, 원문 페이지는 열어보지 않았습니다. 수치(ClaimCLAIRE 84.27% 등)와 출시일은 과제에 인용하기 전에 원문으로 다시 확인해야 합니다.
- **레이더 결과:** 자체 레이더(`idea_radar`)로 `agentic reading`도 검색했으며, 1위는 OpenFishh(44점)였습니다. 나머지는 범용 개발 글이어서 위 목록에서는 뺐습니다. 검색 중 GitHub 코드 검색과 arXiv 두 곳은 시간 초과로 결과를 받지 못했습니다.

이 방향으로 갈지, 다른 아이디어를 기준으로 기존 설계 문서(`DESIGN.md`)를 고칠지 정해 주시면 그에 맞춰 진행하겠습니다.

출처(검색 요약에 연결된 링크):
- [LORE](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFl90yVZhmtX7xDhTb6HN9XXy-3vi5EIk3MJKEeHo_qlvfpO24kfo8i5et2umgkRYCRfo3N2rwwaD3bhF4P5HpwPskvTYe5deDQNABDULNnLs6EMT83LRKS8H0aStsfaw==)
- [ClaimCLAIRE](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGqqNDzPZXOz8Ptn-bOE7Tz2lhoHJ8vKoe521rv7AzHGaL2_65Ns-CvSmv-1KymodMe35Gwy5b7jN4ecey3Yp6ZVspjK5W3FgG_uMGWrhO4saRONqMveR1wBw5xj3D73KC2ZnQqkoM0)
- [tardygrada](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQF9rYc5aeQwMkmrYFjQr4WKK-miGZe3LAFdDqcd-fe_kjB6LhRijDGMiVn0o5nB6cDOa-jf-fsLzuw1gYI5wSAvr86rgiwIjgCXyKGqyP9i5wMcmyqxudUQLrtIxjSByw==)
- [KhanList](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQEp4Ppl0E7BFVUiJdRN-FikYtQRG-1p-Xt42KQp04hjU6OvP_eNxjfktvOvPmnuuwfHuscEfO_pI3S7pLSvw-zx5pN-is8DSckZzo_vDdc7XK3LKG5_7GrV429GXaPTkUEbzaE_9ISZyWuvp5Wtos6bI93I87hirLNSWQ==)
- [Jev](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGMkttzB1MGrJ7YM8bSYdl7VYIeCdu2QhwuQpFmoo3wA3qeD5FG7V2QJm7M8IdPiTs405GI_6_UD-dVVD9cM85VUaL2tqR6n6l-VnNl0eD2lS04yUCsJYllCFgt)
- [Sunflower](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQEabDIdla1WQ3dkUXXQSAivpQsUE-US0ZAJYxE0ZI7ZN80ynjn4hurqCz6HIJ-ClT03hA8Gt2zIl064UPHWgNXKA0RTYeUHRP-UKoJLYRBEJfqtLjx2ZHl8DIJPQPrW1Tl1INTAnM-SVqoYTfX9VhENQb1ZakjkvNE26LWMIeQJ9Q7slb7LotHBpaDBpPm9wHsMHf97JAlnmAYxez0Z_w==)
- [Phi Browser](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFA56ILN3bq1AcCV8Y7hReKozTNQfMurZ-4Hgiqey1cQU1WeB4Gu1ElRa9feHk_T8glfKaX20Z0FwFEfaVKfz_GRIz_ueT_mK7qjgHT6JFza_HDIberUomZ-PmBHjFouUaAxz-q5JOq)
- [Slashspace](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFhvNP5lTa65WrQrF1VtWgXoSj0ztZFlI9txtGS-8djT6jy-pXYnhBJkUa51IJQYNbFHWPdABNO6wChgh3HxyEHOZNsx5BgI-YDHYI-sKGz3M3YgmHJBMGLexPbaT18oaUNcfPN_I2mqnDlwu35)
- [OpenFishh](https://github.com/MohdTalib0/OpenFishh)

적용 지침: 공통 신뢰성 규칙, 답변 형식 / 사용: web_search, idea_radar, sandbox_buf

## 벡터 검색과 아홉 가지 렌즈

maru님, 벡터 DB를 제품의 핵심으로 삼는 아이디어 9개와 관련 기술 조사가 나왔습니다. 가장 추천하는 방향은 **"나를 알지만 가두지 않는 AI 독서 에이전트"**입니다. 기존 GetMe Lens에 세 기능(① 낯섦 조절기, ② 전문가 충돌 실험실, ③ 내 설명서)을 얹는 구성입니다.

### 핵심 아이디어 9개

| # | 아이디어 | 책 키워드 | 벡터 검색의 역할 |
|---|---|---|---|
| ① | **낯섦 조절기** | 잠재 공간, 다양성의 폭발 | 주제와 관련된 후보 중 내 독서 이력의 중심에서 얼마나 먼 글을 볼지 슬라이더로 고릅니다 |
| ② | **전문가 충돌 실험실** | AI 인력 시장, 창발적 협업 | 문제와 관련되면서 서로 가장 다른 전문가 2명을 골라 해법을 나란히 보여줍니다 |
| ③ | **내 설명서** | Get Me, HSTL | 과거에 만족했던 설명 방식을 검색해 같은 기사를 사람마다 다르게 풀어 줍니다 |
| ④ | 관심사 지진계 | 마이크로 모멘트 | 최근 관심의 중심점이 이동하면 프로필 갱신을 제안합니다 |
| ⑤ | 주장 지문 수집기 | 근거 분리 | 표현만 다른 중복 주장을 묶고 새 근거만 남깁니다 |
| ⑥ | 레드라인 기억장치 | 레드라인, 에스컬레이션 | 과거 반려 사례와 비슷한 요청을 사람에게 넘깁니다 |
| ⑦ | 감성 통역 사전 | Born-Global | 한·영 간 같은 의도와 어조의 표현을 찾습니다 |
| ⑧ | 실패 경험 재사용기 | 하우스 키핑, 극한 테스트 | 과거 오류 기록에서 미리 확인할 항목을 꺼냅니다 |
| ⑨ | 개념 징검다리 | 6대 장벽 붕괴 | 두 개념 사이에서 양쪽과 가까운 중간 개념으로 학습 경로를 만듭니다 |

①②⑨는 벡터 검색을 빼면 기능 자체가 사라지는 구조라 일반 문서 Q&A 앱과 구별됩니다. 낯섦은 가장 먼 문서를 고르는 방식이 아닙니다. 주제 관련 후보를 먼저 확보한 뒤 그 안에서 거리를 조절하는 방식입니다.

### 기존 도구·연구 (에이전트가 원문을 열어 확인했다고 보고한 것)

- **개인 기억:** Mem0, Zep, MemGPT, LangMem, 그리고 "선호가 바뀔 때의 기억 검색" 논문(`arXiv:2606.02976`)이 있습니다. 마지막 논문은 과거 성향을 영구 저장하지 말고 수정·삭제 가능한 기억으로 다뤄야 한다는 근거입니다.
- **경량 벡터 저장소:** `sqlite-vec`, LanceDB, Chroma, Qdrant 로컬 모드, pgvector, DuckDB VSS가 있습니다. 지금 규모에서는 SQLite에 저장하고 Python으로 전수 비교해도 충분합니다.
- **한국어·다국어 임베딩:** `bge-m3`, `multilingual-e5`, Qwen3-Embedding, `KURE-v1`(한국어 특화), `KURE-Reranker-nano`가 있습니다.
- **하이브리드 검색:** 키워드 검색(BM25)과 벡터 검색의 순위를 RRF로 합치는 방식입니다. ⑤⑥에 적합합니다.

### 데모 추천 순서

1. **낯섦 조절기**: `multilingual-e5-small` 벡터를 미리 계산해 SQLite에 저장합니다.
2. **전문가 충돌 실험실**: `KURE-v1` 벡터를 미리 계산해 저장합니다.
3. **내 설명서**: 기존 임베딩 경로를 그대로 씁니다.

벡터를 미리 계산해 저장하면 발표 현장에서는 표준 라이브러리와 SQLite만으로 의미 검색을 시연할 수 있습니다. 다만 자유 입력까지 오프라인으로 임베딩하려면 로컬 추론 환경이 따로 필요합니다. API 키가 없으면 기존 `hash-BoW`로 대체하지만, 이는 단어 겹침 수준이라 의미 이해는 아닙니다.

### 한계

- 출처 확인은 에이전트의 보고입니다. 저는 링크를 직접 열어 보지 않았습니다.
- 모델별 한국어 검색 품질, 사용자 만족도, 오프라인 성능은 측정하지 않았습니다.
- "낯섦 조절이 실제로 새 자료 발견을 늘린다"는 것은 아직 가설입니다. 단순 관련도 순위와 비교하는 검증이 필요합니다.
- 아이디어별 데이터는 직접 작성하거나 허락받은 자료를 전제로 한 제안입니다. 책과 강의 원문을 임베딩해 재배포하는 것은 전제하지 않았습니다.

결정하실 것은 하나입니다. **①②③을 묶어 `GetMe Lens`에 구현할지**, 아니면 **① 낯섦 조절기만 먼저 만들어 비교 데모를 낼지** 정해 주시면 바로 진행하겠습니다.

적용 지침: 도서 키워드 중심·벡터 DB 관점 추가, 확인/미확인 구분 / 사용: `dotjjonku`(gpt-6.3-astra, medium), web_search

## §8. 이전 논의 핵심 맥락 & maru 직관 원문 (절대 누락 금지)

1. **`app.html` v1 실패 교훈:** 초기 `app.html`이 내부 엔진 용어(`SUPERSEDED_BY`, `CAMS`, `valid_at`, `MaxSim`)를 1차 화면에 노출해 개발자 콘솔처럼 보였고, 좁은 원형 지도는 라벨이 잘렸음 → **1차 화면은 100% 세련된 한국어(기업 A-Z · 스탠스 균형 · 위키/유튜브/블로그), 기술 용어는 전부 접힘 안으로 은닉** 확정.
2. **연속 벡터 중립 함정(Cancellation Trap):** 1차원 극성의 가운데(`0`)에 ① 건조한 공식 사실(DART), ② 찬반 50:50 핵심 논쟁, ③ 무의미한 잡음이 겹치는 문제를 해결하기 위해 **2단 입장 게이트(`stance_gate` → `stance_polarity`) + 2D 직교 분해(`polarity_x × intensity_y`) + 중립 3분리(`primary_fact` / `contested_core` / `low_signal_noise`)**를 백엔드 12필드에 구현 완료(단 `app.html` 미연결).
3. **maru 최우선 문제 제기 (가장 시급한 전환점):**
   > "가장 큰 문제! 상용 서비스, 오픈소스를 안 붙임. 프론트엔드 화면 마무리(프론트 서비스·오픈소스 탐색하고 가져옴), 데이터베이스-청킹-RAG 소스. 방송 프로젝트 만들 때 금방금방 정확도 및 완성도가 높아졌는데, 적절한 프론티어 오픈소스·서비스를 탐색해도 왜 절대 안 붙임? 빠르게 청사진이라도, 감이라도 잡을 수 있도록 구현해야 함."
   - **원인:** 매 프롬프트에 습관적으로 남은 "stdlib 전용 / 외부 설치 금지" 제약.
   - **해결 방향:** Tier 0(현재 stdlib 폴백)은 안전망으로 보존하되, **Tier 1(프론트 OSS 그래프/UI + RAG/청킹/벡터DB OSS + 실데이터/상용 API)**을 승인 절차를 거쳐 실제로 부착하는 최단 청사진을 즉시 도출·실행할 것.
