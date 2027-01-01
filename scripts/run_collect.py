#!/usr/bin/env python3
"""Run MANGROO Tier 1 primary-source collection pipeline (--offline supported)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService  # noqa: E402
from mangroo.collectors.base import SourceReceipt
from mangroo.collectors.normalizer import article_to_digest
from mangroo.collectors.rss import _article_allowed, extract_article_text
from mangroo.config import DEFAULT_DB_PATH, DEFAULT_FIXTURES_DIR, DEFAULT_LENSES_DIR, FETCH_TIMEOUT_SEC, SNAPSHOT_MAX_EVENTS, load_live_keys
from mangroo.security import PolicyViolationError, ResponseTooLargeError

_SECRET_RE = re.compile(
    r"(crtfc_key|serviceKey|ServiceKey|api_key|OPENDART_API_KEY|KONEPS_SERVICE_KEY)=([^&\s\"]+)",
    re.IGNORECASE,
)
from mangroo.engine.pipeline import (  # noqa: E402
    COLLECT_WORKERS,
    LIVE_FETCH_KEYS,
    commit_receipts,
    default_live_fetcher,
    enabled_rss_feed_urls,
)


def enrich_news(service, *, extra_ids=()):
    rows = service.ledger.conn.execute("""
        SELECT d.* FROM events_current e JOIN canonical_docs d ON d.doc_id=e.doc_id
        WHERE e.status='active' AND e.source='rss' AND json_extract(e.meta_json,'$.collection_mode')='live'
        ORDER BY e.valid_at DESC,e.event_id LIMIT ?
    """, (SNAPSHOT_MAX_EVENTS,)).fetchall()
    docs = {row["doc_id"]: dict(row) for row in rows}
    for doc_id in extra_ids:
        row = service.ledger.conn.execute(
            "SELECT * FROM canonical_docs WHERE doc_id=? AND source='rss' AND json_extract(meta_json,'$.collection_mode')='live'",
            (doc_id,),
        ).fetchone()
        if row:
            docs[doc_id] = dict(row)

    def enrich(doc):
        if not _article_allowed(doc["url"]):
            return None
        try:
            page = default_live_fetcher(doc["url"], timeout=FETCH_TIMEOUT_SEC, attempts=1, source_id="rss-hydrate")
        except (OSError, ValueError, PolicyViolationError, ResponseTooLargeError):
            return None
        if page.status != 200 or page.error:
            return None
        pack = article_to_digest(extract_article_text(page.text))
        if not pack["digest"] or len(pack["bullets"]) < len(article_to_digest(doc["summary"])["bullets"]):
            return None
        doc["summary"] = doc["raw_text"] = pack["digest"]
        doc["meta"] = json.loads(doc.pop("meta_json"))
        doc["meta"].pop("extract", None)
        doc["facts"] = json.loads(doc.pop("facts_json"))
        return doc

    with ThreadPoolExecutor(max_workers=COLLECT_WORKERS) as pool:
        items = [item for item in pool.map(enrich, docs.values()) if item]
    if not items:
        return 0
    accepted, _ = commit_receipts(service, [SourceReceipt("rss", "ok", items)], offline=False)
    return accepted


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MANGROO Tier 1 primary-source collection runner")
    ap.add_argument("--offline", action="store_true", help="Use local fixtures without live network calls")
    ap.add_argument("--sources", choices=("core", "all"), default="core", help="Collection scope: core (3 primary) or all (registry)")
    ap.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite DB path")
    ap.add_argument("--lens", default="semi_sales", help="Lens cartridge ID for summary briefing")
    ap.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output only")
    args = ap.parse_args(argv)

    if not args.offline:
        load_live_keys()
    service = MangrooService(
        db_path=Path(args.db),
        lenses_dir=DEFAULT_LENSES_DIR,
        fixtures_dir=DEFAULT_FIXTURES_DIR,
    )
    try:
        collect_kwargs: dict = {"offline": args.offline, "sources": args.sources}
        if not args.offline:
            collect_kwargs["fetchers"] = {key: default_live_fetcher for key in LIVE_FETCH_KEYS}
            collect_kwargs["feed_urls"] = enabled_rss_feed_urls()
        collect_res = service.collect(**collect_kwargs)
        if not args.offline and collect_res["ingested_docs"]:
            collect_res["enriched"] = enrich_news(service)
        for axis in ("domain", "geo"):
            counts = Counter()
            for receipt in collect_res["receipts"]:
                counts.update(receipt.get(axis + "_counts", {}))
            collect_res[axis + "_counts"] = dict(counts)
        briefing = service.briefing(
            lens_id=args.lens, limit=10, live_llm=False, live_only=not args.offline,
        )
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

    rendered = _SECRET_RE.sub(r"\1=REDACTED", json.dumps(summary, ensure_ascii=False, indent=2))
    if args.as_json:
        print(rendered)
    else:
        print(rendered)
        rc_str = ", ".join(f"{r['source']}={r['status']}({r['count']})" for r in collect_res["receipts"])
        print(
            f"[run_collect] offline={args.offline} | receipts: {rc_str} | "
            f"ingested={collect_res['ingested_docs']} merged={collect_res['merged_docs']} "
            f"active_events={collect_res['active_events']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
