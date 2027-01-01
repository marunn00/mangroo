import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mangroo.api.server import MangrooService


class EvidenceBoundary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.service = MangrooService(db_path=self.root / "vault.sqlite3")
        self.addCleanup(self.service.close)
        self.store = self.service.claim_store
        self.mem = self.service.memory

    def add(self, event, title, text, tier="T1", seq="1", **meta):
        doc = {"event_id": event, "event_seq": seq, "doc_id": event + seq, "title": title,
               "url": f"https://{event}.example.org/a", "published_at": "2026-12-27T00:00:00Z",
               "source": "rss", "raw_text": text, "meta": {"authority_tier": tier, **meta}}
        self.service.ledger.ingest_document(doc)
        self.store.index_document(doc, event)

    def test_scope_precedes_grouping_and_revisions_do_not_inherit_exposure(self):
        self.add("a", "금리 공시", "기준금리 동결. 의견은 유보합니다.", "T3")
        self.add("b", "금리 전망", "기준금리  동결. 미열람 비공개 근거입니다.")
        self.store.precompute_hops()
        self.mem.mark_read("a")
        with patch("socket.getaddrinfo", side_effect=AssertionError), patch.object(
            self.service.llm, "summarize_event", side_effect=AssertionError
        ):
            full = self.service.claims("기준금리")
            result = self.service.claims(scope="read_only")
        self.assertEqual(len(full["claims"]), 1)
        card = full["claims"][0]
        self.assertEqual((card["authority_weight"], card["media_count"], card["verdict"]), (1.0, 2, "VERIFIED"))
        self.assertNotIn("비공개", json.dumps(result, ensure_ascii=False))
        self.assertEqual([c["event_id"] for c in result["claims"]], ["a", "a"])
        self.assertTrue(all(c["media_count"] == 1 and not c["verified"] for c in result["claims"]))
        self.assertEqual([x["event_id"] for x in result["unknown_frontier"]], ["b"])
        self.assertFalse(self.service.claims(scope="read_only", bridge_a="a", bridge_b="b")["bridge"])
        self.add("a", "금리 공시", "새 정정은 읽지 않았습니다.", seq="2")
        self.assertEqual(self.service.claims(scope="read_only")["claims"], [])
        self.mem.mark_read("a")
        previous = self.service.ledger.get_event("a")
        revision = self.service.claims(scope="read_only")["read_versions"]["a"]
        self.add("a", "금리 공시", "식별자는 그대로인 새 본문입니다.", seq="2")
        self.assertEqual(self.service.claims(scope="read_only")["claims"], [])
        with self.assertRaises(ValueError):
            self.service.post_read({"event_id": "a", "doc_id": previous["doc_id"], "version": revision})

    def test_claim_only_and_exact_spans(self):
        self.add("a", "세부", "첫째 문장입니다. 둘째 문장입니다.")
        item = self.service.claims("첫째")["claims"][0]
        self.service.post_read({"event_id": "a", "claim_id": item["claim_id"]})
        body = self.service.ledger.get_event("a")["body_text"]
        self.assertEqual(item["quote"], body[item["char_start"]:item["char_end"]])
        result = self.service.claims(scope="read_only")
        self.assertEqual(result["claims"], [item])
        self.assertFalse(result["read_event_ids"])
        with self.assertRaises(ValueError):
            self.service.post_read({"event_id": "a", "claim_id": "bad"})

    def test_bfs_maxsim_and_frontier(self):
        for event, title in (("a", "반도체 소재"), ("b", "소재 공급"), ("c", "공급 계획"), ("d", "조선 업종")):
            self.add(event, title, title + " 검토.")
        self.store.precompute_hops()
        self.mem.mark_read("a")
        graph = self.store.graph
        self.assertEqual(graph.find_concept_bridge("a", "b"), ["a", "concept:소재", "b"])
        self.assertFalse(graph.find_concept_bridge("a", "c", 3))
        for level, wanted in ((0, []), (1, ["b"]), (2, ["c", "b"])):
            self.assertEqual([c["event_id"] for c in self.service.claims(scope="frontier", unfamiliarity=level)["claims"]], wanted)
        ranks = graph.rank_by_unfamiliarity([["소재", "공급"], ["계획"]], 2, seeds={"a"})
        self.assertAlmostEqual(next(x["maxsim"] for x in ranks if x["event_id"] == "b"), 1)
        graph.add_edge("d", "b", "RELATED")
        self.store.precompute_hops()
        for seed, target in (("a", "d"), ("d", "a")):
            hops = graph.rank_by_unfamiliarity([["소재"]], 2, seeds={seed})
            self.assertEqual({r["event_id"]: r["hop"] for r in hops}.get(target), 2)

    def test_markdown_edit_delete_warning_and_restart(self):
        self.add("a", "공급", "주요 공급 계약이 상충했습니다.", conflict=True)
        self.mem.mark_read("a")
        path = self.root / "memory" / "redlines.md"
        path.write_text("# 기준\n- \n- 즉시 검토\n- 공급\n")
        self.assertFalse(self.service.claims("ABC-DEF")["warnings"])
        self.assertEqual(len(self.service.claims("공급")["warnings"]), 2)
        key = self.mem.files()["redlines.md"][1]["entry_id"]
        self.mem.delete_entry("redlines.md", key)
        self.assertEqual(path.read_text(), "# 기준\n- \n- 즉시 검토\n")
        self.service.post_feedback({"event_id": "a", "action": "wrong", "client_seq": "x"})
        self.assertIn("과거 반려한 주장입니다.", self.service.claims("공급")["warnings"])
        other = MangrooService(db_path=self.root / "vault.sqlite3")
        self.addCleanup(other.close)
        self.assertEqual(other.memory.files(), self.mem.files())
        self.assertEqual(other.claims(scope="read_only")["read_event_ids"], ["a"])
        path.unlink()
        path.symlink_to(self.root / "vault.sqlite3")
        with self.assertRaises(ValueError):
            self.mem.files()
