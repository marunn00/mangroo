"""Build the local reading vault, then publish only the public briefing."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from export_snapshot import build_snapshot, write_snapshot
from mangroo.api.server import MangrooService
from mangroo.config import DEFAULT_DB_PATH, load_live_keys


def hydrate(service: MangrooService, dest: Path, *, offline: bool = False) -> dict:
    db = service.ledger.conn
    before = db.execute("SELECT COUNT(*) FROM canonical_docs").fetchone()[0]
    result = service.collect(offline=offline, sources="all")
    service.claim_store.rebuild()
    counts = {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
              for table in ("canonical_docs", "events_current", "claims", "doc_vectors", "claim_edges", "concept_hops")}
    counts["fingerprints"] = db.execute("SELECT COUNT(DISTINCT claim_fingerprint) FROM claims").fetchone()[0]
    counts["new_documents"] = counts["canonical_docs"] - before
    if counts["canonical_docs"] and result["ingested_docs"]:
        snapshot = build_snapshot(service, live_only=not offline)
        if snapshot["event_count"]:
            write_snapshot(snapshot, dest)
        counts["snapshot_events"] = snapshot["event_count"]
    else:
        counts["snapshot_events"] = None

    samples = []
    for q in ("", "금리", "투자", "한국은행", "공시"):
        started = time.perf_counter_ns()
        cards = service.claims(q, "all", 2)
        elapsed = (time.perf_counter_ns() - started) / 1_000_000
        samples.append({"q": q, "cards": len(cards["claims"]), "ms": round(elapsed, 3)})
    return {
        "offline": offline,
        "sources": [{k: row[k] for k in ("source", "status", "count", "elapsed_ms")} for row in result["receipts"]],
        "processed": result["ingested_docs"], **counts, "queries": samples,
        "median_ms": statistics.median(s["ms"] for s in samples),
        "max_ms": max(s["ms"] for s in samples),
        "embedding": service.index.vectors.provider.name,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--out", type=Path, default=ROOT / "assets" / "live_snapshot.json")
    args = parser.parse_args()
    if not args.offline:
        load_live_keys()
        if os.environ.get("GEMINI_API_KEY"):
            os.environ.setdefault("MANGROO_LIVE_EMBEDDINGS", "1")
    else:
        os.environ["MANGROO_LIVE_EMBEDDINGS"] = "0"
    service = MangrooService(db_path=args.db)
    try:
        report = hydrate(service, args.out, offline=args.offline)
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["snapshot_events"] else 1
    finally:
        service.close()


if __name__ == "__main__":
    raise SystemExit(main())
