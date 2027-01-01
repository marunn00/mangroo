#!/usr/bin/env python3
"""Run the Mangroo MCP server. Keys load here, not at import."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mangroo.mcp_server import serve  # noqa: E402


class LegacyService:
    def __init__(self):
        self.service = None

    def __getattr__(self, name):
        if self.service is None:
            from mangroo.config import load_live_keys

            load_live_keys()
            from mangroo.api.server import MangrooService

            self.service = MangrooService()
        return getattr(self.service, name)

    def close(self):
        if self.service is not None:
            self.service.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--v2", action="store_true", help="Include local v2 tools for pizza-bot")
    parser.add_argument("--port", type=int, default=8766, help="Local v2 server port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    service = LegacyService()
    try:
        serve(service, v2=args.v2, port=args.port)
    finally:
        service.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
