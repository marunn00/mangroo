"""Test 3: FTS5+Vec RRF 5-rehash->1-event merger, difflib 3-line diff, and X-Ray split."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors.rss import collect_rss  # noqa: E402
from mangroo.config import DEFAULT_FIXTURES_DIR  # noqa: E402
from mangroo.engine.diff_xray import build_revision_diff, build_xray_card  # noqa: E402
from mangroo.engine.merger import EventMerger  # noqa: E402
from mangroo.storage.hybrid_index import HybridIndex  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger  # noqa: E402


class TestRrfMergerDiffXray(unittest.TestCase):
    def test_unrelated_headlines_do_not_merge_on_common_feed_boilerplate(self):
        ledger = BiTemporalLedger(":memory:")
        self.addCleanup(ledger.close)
        merger = EventMerger(ledger, HybridIndex(ledger))
        common = "Read the full story on the official site with more news and updates. " * 4
        for key, title in (("a", "Quarterly chip supply forecasts"), ("b", "Local council elections")):
            doc = {"source": "rss", "event_id": key, "doc_id": key, "event_seq": "1",
                   "external_id": key, "title": title, "summary": common, "raw_text": common,
                   "url": f"https://example.org/{key}", "published_at": "2026-01-01T00:00:00Z"}
            self.assertEqual(merger.merge_and_ingest(doc)["event_id"], key)

    def test_rrf_merges_5_rehashes_into_1_event_and_keeps_2_distinct(self) -> None:
        rc = collect_rss(offline=True, fixture_path=DEFAULT_FIXTURES_DIR / "rss_rehash.xml")
        self.assertEqual(rc.status, "ok")
        self.assertEqual(len(rc.items), 7)

        with tempfile.TemporaryDirectory() as td:
            ledger = BiTemporalLedger(Path(td) / "merge.sqlite3")
            index = HybridIndex(ledger)
            merger = EventMerger(ledger, index)
            try:
                export_events: set[str] = set()
                distinct_events: set[str] = set()
                for doc in rc.items:
                    res = merger.merge_and_ingest(doc)
                    if doc["external_id"].startswith("rss-export-"):
                        export_events.add(res["event_id"])
                    else:
                        distinct_events.add(res["event_id"])

                self.assertEqual(len(export_events), 1, f"5 rehashes should collapse to 1 event: {export_events}")
                self.assertEqual(len(distinct_events), 2, f"2 unrelated items should remain distinct: {distinct_events}")
                self.assertEqual(len(export_events | distinct_events), 3)

                hits = index.search_rrf("반도체 특수가스 수출관리 고시 개정", limit=5)
                self.assertGreaterEqual(len(hits), 1)
                self.assertEqual(hits[0]["event_id"], next(iter(export_events)))
                self.assertGreater(hits[0]["rrf_score"], 0.0)

                # Primary DART disclosure must never be overwritten by an RSS rehash
                dart_doc = {
                    "doc_id": "dart:20261220000412",
                    "source": "dart",
                    "external_id": "20261220000412",
                    "rcept_no": "20261220000412",
                    "event_id": "dart:00126380:신규시설투자등",
                    "event_seq": "20261220000412",
                    "title": "한빛반도체 — [기재정정]신규시설투자등",
                    "summary": "평택 후공정 패키지 라인 증설 1,450억원 정정",
                    "raw_text": "평택 후공정 패키지 라인 증설 1,450억원 정정",
                    "url": "https://dart.fss.or.kr/dsaf001/main.do?rcept_no=20261220000412",
                    "is_correction": True,
                    "published_at": "2026-12-20T09:30:00Z",
                }
                merger.merge_and_ingest(dart_doc)
                rss_copy = {
                    "doc_id": "rss:copy-dart-1",
                    "source": "rss",
                    "external_id": "rss-copy-dart-1",
                    "rcept_no": None,
                    "event_id": "rss:copy-dart-1",
                    "event_seq": "2027-01-01T00:00:00Z:001:copy",
                    "title": "한빛반도체 평택 후공정 패키지 라인 증설 1,450억원 정정 보도",
                    "summary": "평택 후공정 패키지 라인 증설 1,450억원 정정",
                    "raw_text": "평택 후공정 패키지 라인 증설 1,450억원 정정",
                    "url": "https://news.example.org/hanbit-copy",
                    "is_correction": False,
                    "published_at": "2027-01-01T00:00:00Z",
                }
                rss_res = merger.merge_and_ingest(rss_copy)
                self.assertNotEqual(rss_res["event_id"], dart_doc["event_id"])
                dart_cur = ledger.get_event(dart_doc["event_id"])
                assert dart_cur is not None
                self.assertEqual(dart_cur["source"], "dart")
            finally:
                ledger.close()

    def test_difflib_3line_revision_diff_captures_numeric_changes(self) -> None:
        old_text = (
            "한빛반도체는 평택 후공정 패키지 라인 증설에 1,200억원을 투자한다. "
            "투자기간은 2026-12-18부터 2027-06-30까지이며 세부 발주 조건은 추후 확정한다. "
            "근거 문서는 OpenDART 접수번호 20261218000105 원공시이다."
        )
        new_text = (
            "한빛반도체는 평택 후공정 패키지 라인 증설 투자금액을 1,200억원에서 1,450억원으로 정정한다. "
            "투자기간은 2026-12-20부터 2027-09-30까지이며 이사회 승인 조건을 충족하였다. "
            "근거 문서는 OpenDART 접수번호 20261220000412 정정 공시이다."
        )
        diff = build_revision_diff(old_text, new_text, max_lines=3)
        self.assertTrue(diff["changed"])
        self.assertLessEqual(diff["line_count"], 3)
        self.assertGreaterEqual(diff["line_count"], 1)
        joined = " ".join(line["summary"] for line in diff["lines"])
        self.assertIn("1,450억원", joined)
        self.assertIn("2027-09-30", joined)
        self.assertTrue(len(diff["numeric_changes"]) >= 1)

    def test_xray_missing_fields_warning_and_new_only_split(self) -> None:
        seen = "한빛반도체는 평택 후공정 라인 증설을 추진한다."
        current = (
            "한빛반도체는 평택 후공정 라인 증설을 추진한다. "
            "이사회 승인 완료에 따라 투자 규모가 1,450억원으로 확정되었다."
        )
        # Omit deadline, source_doc, condition intentionally -> must warn automatically
        xray = build_xray_card(current, facts={"subject": "한빛반도체"}, seen_text=seen)
        self.assertFalse(xray["complete"])
        self.assertIn("deadline", xray["missing_fields"])
        self.assertIn("source_doc", xray["missing_fields"])
        self.assertIn("condition", xray["missing_fields"])
        self.assertEqual(len(xray["warnings"]), len(xray["missing_fields"]))
        self.assertEqual(len(xray["already_seen_sentences"]), 1)
        self.assertEqual(len(xray["new_only_sentences"]), 1)
        self.assertIn("1,450억원", xray["new_only_text"])


if __name__ == "__main__":
    unittest.main()
