#!/usr/bin/env python3
"""Write a public briefing snapshot. No secrets and no home paths."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService  # noqa: E402
from mangroo.config import DEFAULT_DB_PATH, SNAPSHOT_MAX_EVENTS  # noqa: E402
from mangroo.storage.ledger import utc_now_iso  # noqa: E402

_PRIVATE_MARKS = ("/" + "Users/", "sk-", "ghp_", "github_pat_", "AKIA", "BEGIN PRIVATE")


def _public_item(item: dict) -> dict:
    brief = item.get("brief") if isinstance(item.get("brief"), dict) else {}
    return {
        "event_id": item.get("event_id"),
        "source": item.get("source"),
        "title": item.get("title"),
        "valid_at": item.get("valid_at"),
        "is_correction": bool(item.get("is_correction")),
        "brief": brief.get("brief") or "",
    }


def build_snapshot(service: MangrooService, *, max_events: int = SNAPSHOT_MAX_EVENTS) -> dict:
    events = service.ledger.list_events(limit=max_events)
    timelines = []
    traces = {}
    for event in events:
        history = service.ledger.get_event_history(str(event["event_id"]))
        timelines.append(
            {
                "event_id": event["event_id"],
                "source": event["source"],
                "title": event["title"],
                "valid_at": event["valid_at"],
                "ingested_at": event["ingested_at"],
                "event_seq": event["latest_seq"],
                "revisions": [
                    {
                        "event_seq": row["event_seq"],
                        "valid_at": row["valid_at"],
                        "invalid_at": row["invalid_at"],
                        "ingested_at": row["ingested_at"],
                        "superseded_by": row["superseded_by"],
                        "is_correction": row["is_correction"],
                        "summary": row["summary"],
                    }
                    for row in history
                ],
            }
        )
        trace = service.trace_event(str(event["event_id"]))
        if trace:
            traces[str(event["event_id"])] = trace
    limit = min(10, max_events)
    briefing = service.briefing(lens_id="semi_sales", limit=limit) if events else {"items": []}
    return {
        "generated_at": utc_now_iso(),
        "event_count": len(events),
        "briefing": {"items": [_public_item(item) for item in briefing.get("items") or []]},
        "events": timelines,
        "traces": traces,
        "eval": {"status": "미실행"},
    }


def assert_public(text: str) -> None:
    for mark in _PRIVATE_MARKS:
        if mark in text:
            raise RuntimeError("snapshot contains a private marker")


def write_snapshot(payload: dict, dest: Path) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    assert_public(text)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, dest)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export a public live_snapshot.json from the ledger")
    ap.add_argument("--db", default=str(DEFAULT_DB_PATH))
    ap.add_argument("--out", default=str(APP_ROOT / "assets" / "live_snapshot.json"))
    args = ap.parse_args(argv)
    service = MangrooService(db_path=Path(args.db))
    try:
        payload = build_snapshot(service)
        dest = Path(args.out)
        write_snapshot(payload, dest)
    finally:
        service.close()
    print(f"snapshot events={payload['event_count']} -> {dest.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
