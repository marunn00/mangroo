#!/usr/bin/env python3
"""Run MANGROO Tier 1 primary-source collection pipeline (--offline supported)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService  # noqa: E402
from mangroo.config import DEFAULT_DB_PATH, DEFAULT_FIXTURES_DIR, DEFAULT_LENSES_DIR  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MANGROO Tier 1 primary-source collection runner")
    ap.add_argument("--offline", action="store_true", help="Use local fixtures without live network calls")
    ap.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite DB path")
    ap.add_argument("--lens", default="semi_sales", help="Lens cartridge ID for summary briefing")
    ap.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output only")
    args = ap.parse_args(argv)

    service = MangrooService(
        db_path=Path(args.db),
        lenses_dir=DEFAULT_LENSES_DIR,
        fixtures_dir=DEFAULT_FIXTURES_DIR,
    )
    try:
        collect_res = service.collect(offline=args.offline)
        briefing = service.briefing(lens_id=args.lens, limit=10)
        summary = {
            "collect": collect_res,
            "briefing_lens": briefing["lens"],
            "briefing_count": briefing["count"],
            "top_events": [
                {
                    "event_id": item["event_id"],
                    "title": item["title"],
                    "score": item["score"],
                    "revision_count": item["revision_count"],
                    "verdict": item["verification"]["verdict"],
                    "diff_lines": item["diff"]["line_count"],
                }
                for item in briefing["items"][:5]
            ],
        }
    finally:
        service.close()

    if args.as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        rc_str = ", ".join(f"{r['source']}={r['status']}({r['count']})" for r in collect_res["receipts"])
        print(
            f"[run_collect] offline={args.offline} | receipts: {rc_str} | "
            f"ingested={collect_res['ingested_docs']} merged={collect_res['merged_docs']} "
            f"active_events={collect_res['active_events']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
