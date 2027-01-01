#!/usr/bin/env python3
"""Deterministic evaluation harness for MANGROO Tier 1 invariants."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors.dart import collect_dart  # noqa: E402
from mangroo.collectors.rss import collect_rss  # noqa: E402
from mangroo.config import DEFAULT_FIXTURES_DIR  # noqa: E402
from mangroo.engine.merger import EventMerger  # noqa: E402
from mangroo.engine.verifier import FIREVerifier  # noqa: E402
from mangroo.storage.hybrid_index import HybridIndex  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger  # noqa: E402


def _eval_duplicate_f1() -> dict:
    """Measure pairwise duplicate merge F1 on rss_rehash.xml (5 rehashes + 2 distinct)."""
    receipt = collect_rss(offline=True, fixture_path=DEFAULT_FIXTURES_DIR / "rss_rehash.xml")
    assert receipt.status == "ok" and len(receipt.items) == 7

    with tempfile.TemporaryDirectory() as td:
        ledger = BiTemporalLedger(Path(td) / "dup.sqlite3")
        index = HybridIndex(ledger)
        merger = EventMerger(ledger, index)
        assigned: dict[str, str] = {}
        for item in receipt.items:
            res = merger.merge_and_ingest(item)
            assigned[item["external_id"]] = res["event_id"]
        ledger.close()

    def _gold_cluster(guid: str) -> str:
        return "export_rehash" if guid.startswith("rss-export-") else guid

    guids = list(assigned.keys())
    tp = fp = fn = 0
    for i in range(len(guids)):
        for j in range(i + 1, len(guids)):
            g1, g2 = guids[i], guids[j]
            gold_same = _gold_cluster(g1) == _gold_cluster(g2)
            pred_same = assigned[g1] == assigned[g2]
            if gold_same and pred_same:
                tp += 1
            elif not gold_same and pred_same:
                fp += 1
            elif gold_same and not pred_same:
                fn += 1

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "duplicate_f1": round(f1, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "distinct_events": len(set(assigned.values())),
        "expected_events": 3,
    }


def _eval_out_of_order_and_corrections() -> dict:
    """Verify [B, A] vs [A, B] linearizable convergence and 0 missed corrections."""
    receipt = collect_dart(offline=True, fixture_path=DEFAULT_FIXTURES_DIR / "dart_out_of_order.json")
    items = [d for d in receipt.items if d["meta"]["corp_code"] == "00126380"]
    assert len(items) == 2
    rev_b, rev_a = items[0], items[1]  # fixture is [B(correction), A(original)]

    def _run_order(seq: list[dict]) -> tuple[dict, list[dict]]:
        with tempfile.TemporaryDirectory() as td:
            ledger = BiTemporalLedger(Path(td) / "order.sqlite3")
            for doc in seq:
                ledger.ingest_document(doc, ingested_at="2026-12-22T00:00:00Z")
            cur = ledger.get_event(rev_a["event_id"])
            hist = ledger.get_event_history(rev_a["event_id"])
            ledger.close()
            assert cur is not None
            return cur, hist

    cur_ba, hist_ba = _run_order([rev_b, rev_a])
    cur_ab, hist_ab = _run_order([rev_a, rev_b])

    def _strip_meta_ts(row: dict) -> dict:
        return {k: v for k, v in row.items() if k not in ("updated_at", "ingested_at")}

    linearizable = (
        _strip_meta_ts(cur_ba) == _strip_meta_ts(cur_ab)
        and [_strip_meta_ts(h) for h in hist_ba] == [_strip_meta_ts(h) for h in hist_ab]
        and cur_ba["latest_seq"] == "20261220000412"
    )
    correction_misses = 0 if (cur_ba["is_correction"] and cur_ba["latest_seq"] == "20261220000412") else 1
    return {
        "out_of_order_linearizable": linearizable,
        "correction_misses": correction_misses,
        "final_rcept_no": cur_ba["latest_seq"],
    }


def _eval_deeptrace_unsupported() -> dict:
    """Verify 0 unsupported claims ever receive VERIFIED."""
    verifier = FIREVerifier()
    cases = [
        {
            "claim": "없는 수치 주장",
            "quotes": ["투자금액은 9,999억원이다"],
            "sources": ["한빛반도체는 투자금액을 1,450억원으로 정정한다."],
            "expected": "UNVERIFIABLE",
        },
        {
            "claim": "인용구 누락 주장",
            "quotes": [],
            "sources": ["한빛반도체는 투자금액을 1,450억원으로 정정한다."],
            "expected": "UNVERIFIABLE",
        },
        {
            "claim": "근거 식별자가 없는 일치 인용",
            "quotes": ["투자금액을 1,450억원으로 정정한다"],
            "sources": ["한빛반도체는 투자금액을 1,450억원으로 정정한다."],
            "evidence_ids": [],
            "expected": "UNVERIFIABLE",
        },
        {
            "claim": "정확히 일치하는 1차 인용",
            "quotes": ["투자금액을 1,450억원으로 정정한다"],
            "sources": ["한빛반도체는 투자금액을 1,450억원으로 정정한다."],
            "expected": "VERIFIED",
        },
    ]
    unsupported_verified = 0
    verdict_mismatches = 0
    for case in cases:
        res = verifier.verify(
            claim=case["claim"],
            quotes=case["quotes"],
            source_texts=case["sources"],
            evidence_ids=case.get("evidence_ids", ["filing:correction"]),
        )
        if case["expected"] == "UNVERIFIABLE" and res.verdict == "VERIFIED":
            unsupported_verified += 1
        if case["expected"] != res.verdict:
            verdict_mismatches += 1
    return {
        "unsupported_verified": unsupported_verified,
        "verdict_mismatches": verdict_mismatches,
        "cases_checked": len(cases),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MANGROO Tier 1 automated evaluation harness")
    ap.add_argument("--json", action="store_true", dest="as_json", help="Print JSON only")
    args = ap.parse_args(argv)

    dup = _eval_duplicate_f1()
    order = _eval_out_of_order_and_corrections()
    trace = _eval_deeptrace_unsupported()

    passed = (
        dup["duplicate_f1"] >= 0.99
        and order["correction_misses"] == 0
        and order["out_of_order_linearizable"] is True
        and trace["unsupported_verified"] == 0
        and trace["verdict_mismatches"] == 0
    )
    report = {
        "passed": passed,
        "duplicate_merge": dup,
        "out_of_order": order,
        "deeptrace": trace,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not args.as_json:
        print(
            f"[eval_harness] passed={passed} | dup_f1={dup['duplicate_f1']} | "
            f"correction_misses={order['correction_misses']} | "
            f"unsupported_verified={trace['unsupported_verified']} | "
            f"linearizable={order['out_of_order_linearizable']}"
        )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
