# 망루 v2 실행 안내

## 1. 내려받기

```bash
git clone -b maru/zero-base-v2 https://github.com/Doniserver/mangroo.git
cd mangroo
```

## 2. 준비된 환경에서 한 번에 실행

루트 `.venv313`을 준비하고 저장소 루트에서 다음 명령을 사용합니다. `v2/web/dist`가 없으면 설치된 웹 의존성으로 빌드합니다. 기본 주소는 `http://127.0.0.1:8766`이며 `--port 8767`로 포트를 바꿀 수 있습니다. 준비 방법과 pizza-bot MCP 연결은 [루트 안내](../README.md)를 참조하세요.

```bash
python3 scripts/launch_mangroo.py
```

### 별도 환경 자동 설치 방식(설치 승인 후)

```bash
./v2/run.sh
```

실행 후 브라우저에서 `http://127.0.0.1:8766`을 열면 됩니다.

- 첫 실행 시 `v2/.venv` 생성, 백엔드 패키지 설치, 프론트엔드 빌드를 자동으로 진행합니다.
- 사전 준비: Python 3.11 이상(3.12 또는 3.13 권장), Node.js 20 이상.
- 포트 변경: `PORT=8767 ./v2/run.sh`
- 프론트엔드 다시 빌드: `./v2/run.sh --rebuild`

## 3. 선택 환경 변수

API 키가 없어도 기본 스냅샷과 발췌 모드를 사용할 수 있습니다. 실시간 모델·공시 조회를 쓰려면 저장소 루트에 `.env`를 두고 아래 키를 설정합니다. 별도 설치 방식인 `run.sh`는 `v2/`의 `.env`도 읽습니다.

- `GEMINI_API_KEY`
- `OPENDART_API_KEY`
- `EXA_API_KEY`
