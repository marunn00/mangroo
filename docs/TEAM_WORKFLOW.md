# 조장과 maru 작업 방법

로컬은 페이지와 API가 같은 주소입니다. `.env`가 없으면 키 없이 오프라인 모드로 동작합니다.

## 빠른 시작

```bash
git clone <저장소 URL> && cd mangroo
python3 scripts/doctor_repo.py
python3 scripts/serve.py
```

브라우저에서 `http://127.0.0.1:8765/app.html` (실앱) 또는 `http://127.0.0.1:8765/` (과제 소개, 동결)를 엽니다.

## GitHub 규칙 3개

1. `main` 직접 push, `--force`, `reset --hard`는 하지 않습니다.
2. 조장은 `lead/*`, maru는 `maru/*`에서만 작업하고 Pull Request로 Squash & Merge 합니다.
3. PR 전에 `python3 scripts/doctor_repo.py`와 `python3 -m unittest discover -s tests -v`가 통과해야 합니다.

담당 A는 `src/mangroo/storage`, `src/mangroo/engine`, `src/mangroo/collectors`, `scripts/`, `tests/` 입니다. 담당 B는 `app.html`, `manifest.webmanifest`, `sw.js`, `index.html`(동결), `assets/`(로컬 벤더 `assets/vendor/` 포함), `lenses/`, `fixtures/`, `docs/` 입니다. `contracts/`와 `api/server.py`는 고치기 전에 한 줄로 합의합니다. `app.html`과 `index.html`은 같이 열지 않습니다.

## IDE에 붙여 넣는 프롬프트

### ① 작업 시작

```text
mangroo 저장소에서 작업한다. 먼저 AGENTS.md를 읽고 그 규칙을 최우선으로 따른다.
나는 [조장 또는 maru]이다. 브랜치는 [lead/주제 또는 maru/주제]이다. main에는 직접 커밋하지 않는다.
이번 작업은 [한 줄 목표]이고, 내 담당 폴더 밖은 고치지 않는다. index.html을 상대가 열고 있으면 기다린다.
끝나면 바뀐 동작과 확인 방법만 말한다. 패키지 설치와 git push는 하지 않는다.
```

### ② 안전 커밋과 PR

```text
AGENTS.md를 따른다. 커밋 전에 python3 scripts/doctor_repo.py 를 실행한다.
통과한 변경만 현재 브랜치에 커밋한다. main 직접 push, --force, reset --hard는 하지 않는다.
.env, *.db, traces/ 는 커밋하지 않는다.
PR 본문에는 무엇을 바꿨는지, 어떻게 확인했는지, contracts/ · api/server.py · index.html 을 건드렸는지를 적는다.
push와 PR 생성은 내가 확인하기 전에는 실행하지 않는다.
```

### ③ 충돌 안전 복구

```text
AGENTS.md를 따른다. 충돌 파일의 양쪽을 보여 주고, 어느 쪽을 남길지 내가 고르기 전에는 덮어쓰지 않는다.
reset --hard, --force, main 직접 push는 금지한다.
index.html이 충돌이면 상대 변경을 유지한 채, 내 변경을 어디에 다시 넣을지 먼저 말한다.
복구 후 python3 scripts/doctor_repo.py 를 다시 실행한다.
```
