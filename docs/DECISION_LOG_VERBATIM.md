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

## [2026-12-29 프론티어 리소스·오픈소스 아틀라스 확정]

1. [2026 프론티어 리소스 아틀라스](RESEARCH_FRONTIER_ATLAS_2026.md)에 여덟 공백별 전담 리소스와 공통 보조 수단 두 묶음을 기록했다.
2. 발표 원문과 기관 비교 자료를 구분하고, 같은 발표를 인용한 여러 기사를 독립 근거로 중복 집계하지 않는다.
3. 예측은 당시 공개값·최초 실적·개정값을 나눠 대조하고, 개발사 자체 평가와 외부 측정도 구분한다.
4. 첨부 표와 파급 경로는 원문까지 추적한다. 무료 조회가 장기 보관·재배포·모델 입력까지 허용한다는 가정은 배제한다.
5. 기존 검색과 오프라인 예시는 유지한다. NewsAPI 무료 등급, OpenBB 전체 스택, 네이버 검색 API·나무위키·전재 미러는 제외한다.
