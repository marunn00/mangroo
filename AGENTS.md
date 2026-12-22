# MANGROO 에이전트 규칙

이 파일이 Claude, Codex, Cursor, Mixdog의 공용 정본이다. 다른 규칙보다 먼저 따른다.

## 협업

- `main`에 직접 push하지 않는다. `--force`와 `reset --hard`는 금지한다.
- 브랜치는 짧게 유지한다. 조장은 `lead/*`, maru는 `maru/*`만 쓴다.
- 합류는 Pull Request의 Squash & Merge만 허용한다.

## 폴더 소유

- 담당 A: `src/mangroo/storage`, `src/mangroo/engine`, `src/mangroo/collectors`, `scripts/`, `tests/`.
- 담당 B: `index.html`, `assets/`, `lenses/`, `fixtures/`, `docs/`.
- 공용 `contracts/`와 `api/server.py`는 수정 전 한 줄로 합의한다.
- `index.html`은 동시에 고치지 않는다.

## 금지

- 네이버 검색 API는 2026-09 특약으로 배제한다. 호출, 키, 수집을 넣지 않는다.
- `.env`, `*.db`, `traces/`는 커밋하지 않는다.
- PR 전에 `python3 scripts/doctor_repo.py`와 `python3 -m unittest discover -s tests -v`를 통과시킨다.

## 범위

- 새 비즈니스 기능은 넣지 않는다. 뼈대, 안정성, 2인 온보딩, 보안 마감만 한다.
- 외부 패키지 설치와 `git push`는 사람이 승인하기 전에는 하지 않는다.
