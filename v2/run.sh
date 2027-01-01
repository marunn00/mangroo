#!/usr/bin/env bash
set -euo pipefail

V2_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$V2_DIR/.." && pwd)"
VENV_DIR="$V2_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
REQ_FILE="$V2_DIR/requirements.txt"
REQ_STAMP="$VENV_DIR/.req.sha256"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8766}"
REBUILD=0

for arg in "$@"; do
  case "$arg" in
    --rebuild) REBUILD=1 ;;
    *)
      echo "알 수 없는 옵션: $arg" >&2
      echo "사용법: ./v2/run.sh [--rebuild]" >&2
      exit 2
      ;;
  esac
done

pick_python() {
  if [ -n "${PYTHON:-}" ]; then
    echo "$PYTHON"
    return
  fi
  for cand in python3.13 python3.12 python3.11 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      echo "$cand"
      return
    fi
  done
  echo "Python 3.11 이상이 필요합니다." >&2
  exit 1
}

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "Node.js와 npm이 필요합니다." >&2
  exit 1
fi

PY_BIN="$(pick_python)"

if [ ! -x "$VENV_PY" ]; then
  echo "Python 가상환경 생성 중 ($PY_BIN)..."
  "$PY_BIN" -m venv "$VENV_DIR"
fi

REQ_HASH="$("$VENV_PY" -c 'import hashlib, pathlib, sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$REQ_FILE")"
if [ ! -f "$REQ_STAMP" ] || [ "$(cat "$REQ_STAMP")" != "$REQ_HASH" ]; then
  echo "백엔드 패키지 설치 중..."
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$VENV_PY" -r "$REQ_FILE"
  else
    "$VENV_PY" -m pip install --upgrade pip
    "$VENV_PY" -m pip install -r "$REQ_FILE"
  fi
  printf '%s\n' "$REQ_HASH" > "$REQ_STAMP"
fi

if [ "$REBUILD" -eq 1 ] || [ ! -f "$V2_DIR/web/dist/index.html" ]; then
  echo "프론트엔드 빌드 중..."
  (
    cd "$V2_DIR/web"
    if [ ! -d node_modules ]; then
      npm ci
    fi
    npm run build
  )
fi

for env_file in "$REPO_ROOT/.env" "$V2_DIR/.env"; do
  if [ -f "$env_file" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$env_file"
    set +a
  fi
done

echo "망루 v2 실행: http://${HOST}:${PORT}"
cd "$REPO_ROOT"
exec "$VENV_PY" -m uvicorn v2.backend.server:app --host "$HOST" --port "$PORT"
