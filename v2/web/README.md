# 망루 v2 | AI Studio 인수인계

기사 URL이나 본문을 받아 주장과 출처를 대조하고, 수치 가정과 반론을 검토한 뒤 다음 행동을 정하는 도구입니다. 슬라이더 결과는 가정에 따른 계산이지 실제 실적이나 확정 예측이 아닙니다.

## AI Studio 첫 메시지

PR의 소스 브랜치 `maru/frontier-oss-app-v2` 전체를 제공하세요. 링크로 코드를 읽지 못하면 해당 브랜치의 소스 압축본을 사용하세요. 로컬 작업 폴더나 비밀키는 올리지 마세요.

> 망루 v2를 인수인계받아 주세요. 먼저 AGENTS.md와 v2/web/README.md를 읽고 실제로 열 수 있는 파일을 확인하세요. 수정하지 말고 기사 한 건이 입력에서 출처, 시각화, 반론, 행동 제안으로 이어지는 경로를 파일과 함수 근거로 설명하세요. 저장 예시와 실시간 응답을 구별하고, 서버나 키가 없을 때 어떤 기능이 남는지 알려 주세요. 아래 검증 절차 중 가능한 것만 실행하고 통과, 실패, 미확인을 구분하세요. 외부 API 호출과 백필은 하지 마세요. 변경 제안은 v2/ 안으로 제한하세요.

## 읽는 순서

1. `v2/web/src/App.tsx`와 `api.ts`: 입력, 취소, 기록, 서버 이벤트 스트림 처리. 분석 실패 시 입력이나 URL이 일치해야 `public/snapshot_v2.json`의 저장 예시를 사용할 수 있습니다.
2. `v2/backend/api.py`: `POST /api/v2/analyze/stream`의 입력은 `{"input":"기사 본문"}`입니다. `hydrate.py`는 원문을 확보하고 `research.py`는 비교 근거를 찾습니다. 일부 예시는 저장소 루트의 `assets/live_snapshot.json`도 참조합니다.
3. `synthesize.py`와 `viz.py`: 주장, 인용, 시나리오 계산과 차트 데이터를 만듭니다. `alternatives.py`와 화면의 `BetterAlternatives`에서 과거 예측 대조, 파급 경로, 원문, 반론을 확인합니다. `ActionAndPreMortem`은 행동과 실패 가능성을 보여 줍니다.
4. 공시 수치는 `financial.py`, 과거 자료 적재는 `backfill.py`, 유사 기사 검색은 `vectors.py`에서 확인합니다. `v2/runtime/`의 SQLite 기록, 공시 파일, 로컬 모델 캐시는 배포본에 없습니다. 빈 기록은 오류가 아닙니다.

## 실행과 검증

저장소 루트에서 실행합니다. Python 3.13과 Node.js 24 기준입니다. `.venv313`이 없을 때만 `uv venv --python 3.13 .venv313`으로 만드세요.

```sh
uv pip install --python .venv313/bin/python fastapi uvicorn pydantic python-dotenv requests urllib3 lxml trafilatura httpx httpx2 sqlite-vec
npm --prefix v2/web ci
npm --prefix v2/web run build
.venv313/bin/python -B -m unittest discover -s v2/backend/tests -v
.venv313/bin/python -m uvicorn v2.backend.server:app --host 127.0.0.1 --port 8770
```

빌드 후 서버를 시작해야 `/`에서 화면을 제공합니다. 다른 터미널에서 `curl -i http://127.0.0.1:8770/api/v2/history`로 200과 JSON 배열을 확인하세요. 브라우저에서 `http://127.0.0.1:8770/`을 엽니다. 개발 모드에서는 Vite가 `/api`를 8766으로 전달하므로 위 서버 대신 `.venv313/bin/python -m v2.backend.api`와 `npm --prefix v2/web run dev`를 각각 실행합니다.

**Node만 가능한 환경:** 위 npm 두 단계 후 `npm --prefix v2/web run preview`로 정적 화면을 확인하세요. 서버 없이 저장 예시 `https://www.yna.co.kr/view/AKR20261228061100003`를 입력해 확인합니다. 임의 기사 분석, 서버 기록, 후속 질문, STORM 보고서가 작동한다는 증거는 아닙니다. 실행 환경이 없다면 예시 JSON과 코드를 대조하세요.

**실시간 기능:** 별도 승인 후 서버 환경에만 `GEMINI_API_KEY`(생성), `OPENDART_API_KEY`(공시), `EXA_API_KEY`(검색)를 설정합니다. 브라우저 코드에 넣지 마세요. STORM은 `knowledge-storm`, `litellm`, `scikit-learn`을 별도로 사용합니다. 벡터 검색은 `fastembed`, `sqlite-vec`와 사전 저장된 다국어 MiniLM 모델이 필요합니다. 백필은 외부 요청과 DB 쓰기를 수행하므로 시작 절차에 포함하지 않습니다.
