#!/usr/bin/env python3
"""Validate sources/registry.json for schema, banned domains, and SSRF."""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors.registry import load_registry, validate_registry  # noqa: E402


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else APP_ROOT / "sources" / "registry.json"
    try:
        data = load_registry(path)
        validate_registry(data)
    except (OSError, ValueError) as exc:
        print(f"source registry invalid: {exc}")
        return 1
    print(f"OK {len(data['sources'])} sources")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
