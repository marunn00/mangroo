# MANGROO

망루 v2는 기사와 공시를 대조하고 가설의 전제와 반대 근거를 검토하는 개인 리서치 앱입니다. 저장된 분석을 바탕으로 STORM 보고서를 만듭니다.

## 로컬 실행

저장소 루트의 `.venv313`에 Python 3.13과 `v2/requirements.txt`의 패키지를 준비합니다. `v2/web/dist`가 없으면 이미 설치된 `v2/web/node_modules`를 사용해 `npm run build`를 실행합니다. 패키지는 자동 설치하지 않습니다.

```bash
python3 scripts/launch_mangroo.py
```

브라우저에서 [로컬 망루](http://127.0.0.1:8766)를 엽니다. 포트가 사용 중이면 명령 끝에 `--port 8767`을 붙이고 해당 포트로 접속합니다. 다른 폴더에서는 스크립트의 절대 경로를 사용하세요.

실행기는 가상환경을 선택하고 선택 사항인 루트 `.env`에서 허용된 키를 읽습니다. 기존 환경 변수가 우선합니다. 서버 시작 시 `v2/runtime/v2.sqlite3`의 분석·서재 테이블만 준비하고 기존 원장 DB는 열지 않습니다.

처음 준비할 때는 설치 승인 후 Python 3.13으로 `.venv313`을 만들고 해당 환경에 `v2/requirements.txt`를 설치합니다. Node.js 20 이상으로 `v2/web`에서 `npm ci` 후 `npm run build`를 실행합니다. 모델 키 없이도 저장된 예시를 볼 수 있습니다. 실시간 조회·분석과 주기적 갱신은 외부 서비스를 사용할 수 있습니다. 키와 로컬 DB는 공유하지 마세요.

## pizza-bot MCP

v2 서버를 켠 채로 MCP 클라이언트의 표준 입출력(stdio) 실행 명령을 다음과 같이 설정합니다. 클라이언트의 작업 폴더가 다르면 두 경로 모두 절대 경로로 지정합니다.

```bash
.venv313/bin/python scripts/run_mcp.py --v2
```

서버 포트를 바꾸었다면 MCP 명령에도 같은 `--port 8767`을 붙입니다. 기존 도구 6개에 아래 3개를 추가합니다. 기존 도구를 처음 호출할 때만 원장을 엽니다. `--v2`를 빼면 기존 도구만 제공합니다.

| 도구 | 입력 | 기능 |
| --- | --- | --- |
| `v2_analyze` | `input` | 기사 URL이나 본문 분석 |
| `v2_interrogate` | `input` | 가설의 논리 심문(`claim`) |
| `v2_storm` | `topic`, `id` | 저장된 분석의 `id`로 심층 보고서 작성 |

분석 입력은 최대 30,000자, 보고서 주제는 최대 180자입니다. MCP는 `127.0.0.1`의 지정 포트에만 v2 요청을 보내며 리디렉션을 따르지 않습니다. 서버에서 외부 자료를 조회하거나 모델을 호출하면 비용이 발생할 수 있습니다.

## 격리 기동 검사

제출 전에는 `.venv313/bin/python -B scripts/audit_convergence.py`를 실행합니다. 기존 서버와 별도 포트에서 공개 자료와 임시 DB로 검증합니다. 실행기의 `--smoke`는 환경 파일 로드, 웹 빌드, 주기적 갱신만 생략합니다. 이 옵션만으로는 데이터가 격리되지 않습니다.

기존 공개 색인이 있다면 `v2/`에서 `../.venv313/bin/python -B -m backend.journal_index --vault-only`로 네 역할 사본을 발행합니다. 원본과 같은 세대의 사본이 없으면 기본 검색을 유지합니다. 새 공개 자료를 수집하는 `--full`은 외부 조회가 필요하며 검수에 포함되지 않습니다.

실시간 기사 분석에서 ‘내가 읽은 판본만 보기’를 열면 `memory/read_log.md`의 문서와 판본이 모두 맞는 출처만 보입니다. `GET /api/v2/reading/{분석 ID}?scope=all`로 로컬에서 식별자를 확인할 수 있습니다. 사람이 관리하는 기록에 `event_id`, `doc_id`, `version`, `read_at`, `exposure_kind`가 필요합니다. `event`만 전체 읽음으로 인정합니다. 앱이 기록을 대신 쓰지 않습니다.

## 원장 관리

수집만 돌릴 때:

```bash
python3 scripts/run_collect.py --offline
```

AI Studio(AIS) 전수 검수·고도화 영속 팩을 최신 코드 기준으로 다시 뽑을 때:

```bash
python3 scripts/export_ais_pack.py
```

## 검사

```bash
python3 -m unittest discover -s tests -v
python3 scripts/doctor_repo.py
python3 scripts/validate_sources.py
```

v2 실행 환경과 선택 키는 [v2 안내](v2/README.md)를 참조하세요.
