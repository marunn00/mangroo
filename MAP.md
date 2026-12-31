# MAP: mangroo (실앱 PWA + Tier 1 백엔드 + AIS 영속 동기화, 단일 출처)

## Entry Points
- `app.html`: 맥 발표(`LIVE`) + 청중 QR 최소 PWA(`SNAPSHOT`) 단일 실앱(`manifest.webmanifest`·`sw.js` 연동)
- `index.html`: 과제 소개·기술 브리프 정적 페이지(동결). GitHub Pages 루트와 기존 계약 테스트 호환
- `scripts/serve.py`: 원장이 비어 있으면 오프라인 스냅샷을 넣고 `http://127.0.0.1:8765/app.html` 을 안내한다
- `scripts/run_collect.py`: 오프라인(`--offline`)·실시간 1차 출처 수집 + 병합·접기·검증 CLI
- `scripts/validate_sources.py`: `sources/registry.json` 스키마·금지 도메인·SSRF 사전 검증 CLI
- `scripts/eval_harness.py`: 중복 F1·정정 누락·무근거 확정·역순 선형성 자동 채점 CLI
- `scripts/export_ais_pack.py`: 실코드·계약 드리프트·OSS/키 실측을 결합해 `docs/AIS_PERSISTENCE_PROMPT.md` 자동 생성 CLI
- `src/mangroo/api/server.py`: 10종 HTTP API(`/health`, `/briefing`, `/events`, `/feedback`, `/collect?sources=core|all`, `/xray`, `/trace`, `/simulate/amendment`, `/dossier/{corp}`, `/reading/{event_id}`) + 정적 화이트리스트 서빙

## Module Graph
- `src/mangroo/config.py` · `models.py` · `security.py`: 상수(근거 주석)·12필드 통합 추출(중립 3분리)·SSRF/펜싱
- `src/mangroo/storage/`: `ledger.py`(SQLite WAL·Bi-Temporal·FTS5), `graph.py`(4테이블·역전 PPR·MaxSim·2-Hop), `chunker.py` & `vector_store.py`(Hybrid Parent-Child·0-토큰 맥락 머리말·CAMS), `hybrid_index.py`, `shadow_decay.py`(FadeMem)
- `src/mangroo/collectors/`: `http_gate.py`(macOS Keychain TLS·304·CP949·ZIP폭탄·DLQ), `registry.py`(Circuit Breaker), `normalizer.py`(MinHash LSH·출입처), `dart.py`, `koneps.py`, `hwpx_parser.py`, `rss.py`, `gdelt.py`, `html_diff.py`, `wiki.py`, `frontier_feeds.py`, `dossier.py`
- `src/mangroo/engine/`: `pipeline.py`, `merger.py`, `diff_xray.py`, `verifier.py`(FIRE 2-hop·DeepTRACE), `lens_runner.py`(≤300토큰·캐시), `stance_balancer.py`, `more_reading.py`

## Dependencies & Tiering
- Core Safe Floor: Python 3 표준 라이브러리 전용(외부 패키지 0건 · 시연 무장애 보험)
- Frontier Opt-In Layer: `fastapi`, `uvicorn`, `sqlite-vec`, `trafilatura`, 프론트 OSS 그래프/RAG(사용자 승인 설치 시 자동 활성화)

## Prohibitions
- 네이버 검색 API(2026-09 특약)·나무위키 크롤링·원문 전재·근거 미일치 `VERIFIED` 확정 금지
- `pip`/`brew` 자동 설치 및 `git push` 자동 실행 금지 · `allowed_globs`: `mangroo/**` · `forbidden_globs`: `.env*`(예시 제외), `*.db`, 키 파일

## Contracts & Persistence SSOT
- `docs/MANGROO_MASTER_SSOT.md`: 전체 구조·11항목 에이전트 정의서·핀포인트 이행 원장·OSS 부착 청사진 정본
- `docs/AIS_PERSISTENCE_PROMPT.md`: `export_ais_pack.py`가 생성하는 AIS System Instructions + 전수 검수/고도화 부트스트랩 팩
- `docs/FRONTEND_DIRECTION.md` · `contracts/*.schema.json` · `sources/registry.json` · `lenses/*.md` · `fixtures/`

## VerifyCmd
- `python3 -m unittest discover -s tests -v`
- `python3 scripts/doctor_repo.py && python3 scripts/validate_sources.py`
- `python3 scripts/export_ais_pack.py && ais-receipt --share-check --project .`
