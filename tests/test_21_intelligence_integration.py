import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mangroo.api.server import MangrooService
from mangroo.collectors.base import SourceReceipt
from mangroo.engine.pipeline import commit_receipts
from mangroo.storage.chunker import ChunkProvenanceError


class IssueHistory(unittest.TestCase):
    def setUp(self):
        self.service = MangrooService(db_path=":memory:")
        self.addCleanup(self.service.close)

    def document(self, day, position):
        return dict(doc_id=f"d{day}", event_id=f"e{day}", event_seq=str(day),
                    source="dart", title=f"동해항 철도 건설 사업 {day}차 공시",
                    published_at=f"2026-10-0{day}T00:00:00Z", url=f"https://example.org/{day}",
                    raw_text=f'이민수 장관은 “동해항 철도 건설에 {position}한다”고 밝혔다. 사업 계획을 공개했다.')

    def test_index_retry_and_frontier(self):
        docs = [self.document(1, "찬성"), self.document(2, "반대")]
        with patch("mangroo.engine.pipeline._index_chunks", side_effect=OSError), self.assertLogs(level="WARNING"):
            commit_receipts(self.service, [SourceReceipt("dart", "ok", docs)])
        with patch("mangroo.engine.pipeline._index_chunks") as index:
            commit_receipts(self.service, [])
            self.assertEqual({meta["doc_id"] for _, meta, _ in index.call_args.args[1]}, {"d1", "d2"})
            commit_receipts(self.service, [])
            index.assert_called_once()
        self.assertEqual(self.service.issues(scope="frontier")["count"], 0)
        self.service.post_read({"event_id": "e1"})
        self.assertEqual(self.service.claims(scope="read_only")["read_docs"], {"e1": "d1"})
        issue, = self.service.issues(scope="frontier")["issues"]
        self.assertEqual([e["event_id"] for e in issue["timeline"]], ["e2"])
        statement, = self.service.statements(scope="frontier")["statements"]
        self.assertEqual(statement["provenance"]["doc_id"], "d2")
        self.assertEqual(statement["change"], "CONSISTENT")

    def test_vector_validation_precedes_commit_and_revisions_keep_proof(self):
        old = self.document(1, "찬성")
        batch = [SourceReceipt("dart", "ok", [old])]
        with patch("mangroo.storage.vector_store._require_parsed_provenance", side_effect=ChunkProvenanceError):
            with self.assertRaises(ChunkProvenanceError):
                commit_receipts(self.service, batch)
        self.assertIsNone(self.service.ledger.get_event("e1"))
        commit_receipts(self.service, batch)
        new = dict(self.document(2, "반대"), event_id="e1", is_correction=True)
        commit_receipts(self.service, [SourceReceipt("dart", "ok", [new])])
        item, = self.service.briefing(lens_id="semi_sales")["items"]
        self.assertEqual(item["previous_chunks"][0]["provenance"]["doc_id"], "d1")
        self.assertEqual(item["chunks"][0]["provenance"]["doc_id"], "d2")

    def test_reverse_order_and_replay(self):
        docs = [self.document(3, "반대"), self.document(1, "찬성"), self.document(2, "찬성")]
        for batch in (docs, docs[::-1]):
            commit_receipts(self.service, [SourceReceipt("dart", "ok", batch)])
            issue, = self.service.views.issues()
            self.assertEqual([e["event_id"] for e in issue["timeline"]], ["e1", "e2", "e3"])
            self.assertEqual(issue["authority_distribution"], {"T1": 3})
            self.assertIn("반대", issue["timeline"][-1]["delta"])
            self.assertEqual(issue["chunk_ids"], [c["chunk_id"] for c in issue["chunks"]])
            rows = self.service.views.statements("이민수")
            self.assertEqual([s["change"] for s in rows], ["CONSISTENT", "CONSISTENT", "SHIFT"])
            for s in rows:
                self.assertIn(s["statement_quote"], s["provenance"]["evidence_quote"])
                self.assertIn(s["chunk_id"], issue["chunk_ids"])

    def test_invalid_source_aborts_batch_and_altered_span_is_not_returned(self):
        doc = self.document(1, "찬성")
        for field in ("url", "doc_id", "authority_tier"):
            with self.assertRaises(ChunkProvenanceError):
                commit_receipts(self.service, [SourceReceipt("dart", "ok", [doc, {**doc, field: " "}])])
            self.assertEqual(self.service.views.issues(), [])
        commit_receipts(self.service, [SourceReceipt("dart", "ok", [doc])])
        self.service.ledger.conn.execute("UPDATE canonical_docs SET raw_text='다른 원문'")
        with self.assertRaises(ChunkProvenanceError):
            self.service.views.issues()
