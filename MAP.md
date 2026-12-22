# MAP: mangroo (페이지 + Tier 1 백엔드, 단일 출처)

## Entry Points
- `index.html`: GitHub Pages와 로컬 서버가 같이 쓰는 화면. 로컬에서는 `/api`가 같은 출처
- `scripts/serve.py`: 원장이 비어 있으면 오프라인 스냅샷을 넣고 `http://127.0.0.1:8765/` 를 연다
- `scripts/run_collect.py`: 오프라인(`--offline`)·실시간 1차 출처 수집 + 병합·접기·검증 CLI
- `scripts/eval_harness.py`: 중복 F1·정정 누락·무근거 확정·역순 선형성 자동 채점 CLI
- `src/mangroo/api/server.py`: 5종 HTTP API + `/`·`/assets` 정적 서빙(경로 탈출·`.env`·`src/`·DB는 403)

## Module Graph
- `src/mangroo/config.py`: 감각·안정성·보안 상수(값별 선택 근거 주석 필수)
- `src/mangroo/security.py`: SSRF 차단, 응답 바이트 캡, Cc/Cf 제거 및 `<UNTRUSTED_DOC>` 펜싱
- `src/mangroo/storage/`: `ledger.py`(SQLite WAL·Bi-Temporal·단조 Fold·FTS5), `hybrid_index.py`(BM25+Vec RRF), `shadow_decay.py`(FadeMem 감쇠·90일 동면·재각성)
- `src/mangroo/collectors/`: `base.py`(`SourceReceipt`), `dart.py`, `koneps.py`(7일 청크·3-API 조인), `hwpx_parser.py`(40줄 stdlib 파서), `rss.py`
- `src/mangroo/engine/`: `pipeline.py`(출처 3개 병렬·원장 기록은 메인 스레드 1트랜잭션), `merger.py`, `diff_xray.py`, `verifier.py`(FIRE 2-hop·DeepTRACE·3값 판정), `lens_runner.py`(≤300토큰·40콜 상한·응답 캐시)

## Dependencies
- Runtime: Python 3 표준 라이브러리 전용(외부 패키지 0건)
- Optional fallback: `fastapi`, `uvicorn`, `sqlite-vec` (설치 시 자동 활성화)

## Prohibitions
- 네이버 검색 API(2026-09 특약 개정: AI 요약·DB 축적 금지) 코드·설정 완전 배제
- 원문 전재 금지(RSS는 요약+링크만 저장), 원문 미일치 인용구의 `VERIFIED` 확정 금지
- `pip`/`brew` 자동 설치 및 `git push` 자동 실행 금지
- `allowed_globs`: `mangroo/**` · `forbidden_globs`: `.env*`(예시 제외), `*.db`, 키 파일, lockfile

## Contracts & Data
- `contracts/*.schema.json`: CanonicalDoc · EventRevision · LensCartridge JSON Schema
- `lenses/*.md`: 4종 렌즈 카트리지(각 ≤300토큰 검증)
- `fixtures/`: 역순 DART, 3단계 나라장터, 재탕 5+2 RSS 픽스처

## VerifyCmd
- `python3 -m unittest discover -s tests -v`
- `python3 scripts/serve.py`
- `python3 ~/.llm-harness/bin/quality_bar_eval.py audit src --trace <log>`
