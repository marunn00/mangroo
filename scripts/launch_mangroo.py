#!/usr/bin/env python3
"""Start the prepared local v2 environment without installing packages."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv313"


def local_network(event, args):
    if event == "socket.getaddrinfo" and args[0] not in ("127.0.0.1", "::1", "localhost"):
        raise OSError("offline smoke")
    if event == "socket.connect" and isinstance(args[1], tuple) and args[1][0] not in ("127.0.0.1", "::1"):
        raise OSError("offline smoke")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--smoke", action="store_true", help="Skip dotenv, web build and scheduled updates")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    python = VENV / "bin" / "python"
    if not os.access(python, os.X_OK):
        print("저장소의 .venv313 환경이 필요합니다. README.md를 확인하세요.", file=sys.stderr)
        return 1
    if Path(sys.prefix).resolve() != VENV.resolve():
        os.execv(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]
    web = ROOT / "v2/web"
    try:
        if args.smoke:
            sys.addaudithook(local_network)
        if not args.smoke:
            if not (web / "dist").is_dir():
                if not (web / "node_modules").is_dir():
                    print("v2/web의 설치된 의존성이 필요합니다. README.md를 확인하세요.", file=sys.stderr)
                    return 1
                subprocess.run(["npm", "run", "build"], cwd=web, check=True)
            from mangroo.config import load_live_keys

            load_live_keys()
        import uvicorn
        from v2.backend.server import app

        if args.smoke:
            from v2.backend.library import initialize

            initialize()
    except Exception as exc:
        print(f"환경·웹 빌드 또는 DB 준비 실패({type(exc).__name__}). README.md를 확인하세요.", file=sys.stderr)
        return 1
    uvicorn.run(app, host="127.0.0.1", port=args.port, lifespan="off" if args.smoke else "on")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
