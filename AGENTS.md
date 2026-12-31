# MANGROO 에이전트 규칙

이 파일이 Claude, Codex, Cursor, Mixdog의 공용 정본이다. 다른 규칙보다 먼저 따른다.

## 협업

- `main`에 직접 push하지 않는다. `--force`와 `reset --hard`는 금지한다.
- 브랜치는 짧게 유지한다. 조장은 `lead/*`, maru는 `maru/*`만 쓴다.
- 합류는 Pull Request의 Squash & Merge만 허용한다.

## 폴더 소유

- 담당 A: `src/mangroo/storage`, `src/mangroo/engine`, `src/mangroo/collectors`, `scripts/`, `tests/`.
- 담당 B: `app.html`, `manifest.webmanifest`, `sw.js`, `index.html`(동결), `assets/`, `lenses/`, `fixtures/`, `docs/`.
- 공용 `contracts/`와 `api/server.py`는 수정 전 한 줄로 합의한다.
- `app.html`과 `index.html`은 동시에 고치지 않는다.

## 금지

- 네이버 검색 API는 2026-09 특약으로 배제한다. 호출, 키, 수집을 넣지 않는다.
- `.env`, `*.db`, `traces/`는 커밋하지 않는다.
- PR 전에 `python3 scripts/doctor_repo.py`와 `python3 -m unittest discover -s tests -v`를 통과시킨다.

## 범위

- `index.html`은 과제 소개 페이지로 동결한다. 실앱·발표·QR 최소 PWA 작업은 `docs/FRONTEND_DIRECTION.md`와 `contracts/briefing_v2.schema.json`을 따른다.
- MVP 글 대상은 공시·입찰·고시/보도자료·기사·전망 5종과 즉석 X-Ray 루머 텍스트로 제한한다(논문·상품·위키 토끼굴 제외).
- 외부 패키지 설치와 `git push`는 사람이 승인하기 전에는 하지 않는다.
