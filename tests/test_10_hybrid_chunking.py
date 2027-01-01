"""Hybrid parent-child chunking and the SQLite sentence store."""

from __future__ import annotations

import socket
import sys
import tempfile
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.storage.chunker import (  # noqa: E402
    MAX_PARENT_CHARS,
    MIN_PARENT_CHARS,
    chunk_document,
)
from mangroo.storage.vector_store import HybridChunkStore  # noqa: E402

_PRONOUN = "그것은 1,450억원으로 늘었다."


from chunk_fixture import source_meta


class _NoNetwork(socket.socket):
    def connect(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("network is not allowed")

    def connect_ex(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("network is not allowed")


class TestHybridChunking(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "chunks.sqlite3")
        self._orig_socket = socket.socket
        socket.socket = _NoNetwork  # type: ignore[misc]

    def tearDown(self) -> None:
        socket.socket = self._orig_socket  # type: ignore[misc]
        self._tmp.cleanup()

    def test_table_is_atomic_and_clause_is_not_split(self) -> None:
        table = "| 항목 | 금액 |\n| --- | --- |\n| 설비 | 10억 |\n| 연구 | 20억 |"
        parsed = chunk_document(
            table,
            meta={**source_meta("table"), "company": "한빛", "doc_type": "공시", "date": "2026-12-20", "section": "재무", "chunk_profile": "filing_table"},
        )
        self.assertEqual(len(parsed["parents"]), 1)
        parent = parsed["parents"][0]
        self.assertTrue(parent["atomic"])
        canonical = parsed["canonical"]
        self.assertEqual(parent["text"], canonical[parent["char_start"] : parent["char_end"]])
        rows = ["| 항목 | 금액 |", "| --- | --- |", "| 설비 | 10억 |", "| 연구 | 20억 |"]
        for row in rows:
            offset = canonical.index(row)
            covering = [
                sentence
                for sentence in parsed["sentences"]
                if sentence["char_start"] <= offset < sentence["char_end"]
            ]
            self.assertEqual(len(covering), 1)
            self.assertEqual(covering[0]["char_start"], offset)
            self.assertEqual(covering[0]["char_end"], offset + len(row))
            self.assertEqual(canonical[covering[0]["char_start"] : covering[0]["char_end"]], row)
            self.assertNotIn("\n", covering[0]["text"])
        body = next(sentence for sentence in parsed["sentences"] if "설비" in sentence["text"])
        self.assertIn("항목", body["search_text"])
        self.assertIn("금액", body["search_text"])

        clause2 = "제2조 " + ("조건은 그대로 유지된다. " * 90)
        self.assertGreater(len(clause2), MAX_PARENT_CHARS)
        clauses = "제1조 이 계약의 목적은 범위만 정한다.\n" + clause2 + "\n제12조의2 특례는 별도 조항이다."
        parsed = chunk_document(
            clauses,
            meta={**source_meta("clause"), "company": "한빛", "doc_type": "입찰", "date": "2026-01-01", "section": "계약", "chunk_profile": "rfp_clause"},
        )
        self.assertEqual(len(parsed["parents"]), 3)
        self.assertTrue(all(parent["atomic"] for parent in parsed["parents"]))
        self.assertTrue(parsed["parents"][0]["text"].startswith("제1조"))
        self.assertNotIn("제2조", parsed["parents"][0]["text"])
        self.assertTrue(parsed["parents"][1]["text"].startswith("제2조"))
        self.assertGreater(len(parsed["parents"][1]["text"]), MAX_PARENT_CHARS)
        self.assertNotIn("제12조의2", parsed["parents"][1]["text"])
        self.assertTrue(parsed["parents"][2]["text"].startswith("제12조의2"))
        for parent in parsed["parents"]:
            self.assertEqual(
                parent["text"],
                parsed["canonical"][parent["char_start"] : parent["char_end"]],
            )

    def test_pronoun_search_uses_header_not_sentence_alone(self) -> None:
        meta = {
            **source_meta("doc-pronoun"),
            "company": "한빛반도체",
            "source": "dart",
            "doc_type": "공시",
            "date": "2026-12-20",
            "section": "투자",
            "chunk_profile": "news_article",
        }
        parsed = chunk_document(_PRONOUN, meta=meta)
        sentence = parsed["sentences"][0]
        self.assertNotIn("한빛반도체", sentence["text"])
        self.assertIn("한빛반도체", sentence["search_text"])
        self.assertTrue(sentence["search_text"].startswith("[한빛반도체 | 공시 | 2026-12-20 | 투자] "))
        store = HybridChunkStore(self.db_path)
        try:
            self.assertNotIn("mangroo.sqlite3", self.db_path)
            self.assertFalse(self.db_path.endswith(":memory:"))
            indexed = store.index_document("doc-pronoun", _PRONOUN, meta=meta)
            hits = store.search("한빛반도체 투자금액")
        finally:
            store.close()
        self.assertTrue(hits)
        hit = next(item for item in hits if item["sentence"] == _PRONOUN)
        canonical = indexed["canonical"]
        self.assertEqual(canonical[hit["char_start"] : hit["char_end"]], _PRONOUN)
        self.assertEqual(hit["cams"]["char_start"], hit["char_start"])
        self.assertEqual(hit["cams"]["char_end"], hit["char_end"])
        self.assertIn(_PRONOUN, hit["parent_text"])

    def test_two_sentences_keep_the_higher_cams_span(self) -> None:
        text = "한빛반도체 공장 투자금액이 확정됐다. 무관한 날씨 이야기만 적는다."
        meta = {
            **source_meta("doc-cams"),
            "company": "한빛반도체",
            "doc_type": "공시",
            "date": "2026-12-20",
            "section": "투자",
            "chunk_profile": "news_article",
        }
        parsed = chunk_document(text, meta=meta)
        self.assertEqual(len(parsed["parents"]), 1)
        self.assertEqual(len(parsed["sentences"]), 2)
        winner = parsed["sentences"][0]
        loser = parsed["sentences"][1]
        self.assertIn("투자금액", winner["text"])
        self.assertNotIn("투자금액", loser["text"])
        store = HybridChunkStore(self.db_path)
        try:
            store.index_document("doc-cams", text, meta=meta)
            hits = store.search("한빛반도체 투자금액", top_k=1)
        finally:
            store.close()
        self.assertEqual(len(hits), 1)
        hit = hits[0]
        self.assertEqual(hit["sentence"], winner["text"])
        self.assertEqual(hit["char_start"], winner["char_start"])
        self.assertEqual(hit["char_end"], winner["char_end"])
        self.assertEqual(hit["cams"], {"char_start": winner["char_start"], "char_end": winner["char_end"]})
        self.assertNotEqual(hit["char_end"], loser["char_end"])
        self.assertEqual(hit["parent_text"], parsed["parents"][0]["text"])
        self.assertLess(hit["char_end"] - hit["char_start"], len(hit["parent_text"]))

    def test_short_paragraph_merges_into_one_canonical_span(self) -> None:
        short = "이 문단은 일부러 짧게 둔다."
        neighbor = ("이웃 문단은 검색 맥락을 남긴다. " * 12).strip()
        self.assertLess(len(short), MIN_PARENT_CHARS)
        self.assertGreaterEqual(len(neighbor), MIN_PARENT_CHARS)
        self.assertLess(len(short) + len(neighbor) + 2, MAX_PARENT_CHARS)
        text = short + "\n\n" + neighbor
        parsed = chunk_document(
            text,
            meta={**source_meta("wiki"), "company": "한빛", "doc_type": "뉴스", "date": "2026-12-20", "section": "단신", "chunk_profile": "wiki_summary"},
        )
        self.assertEqual(len(parsed["parents"]), 1)
        parent = parsed["parents"][0]
        canonical = parsed["canonical"]
        self.assertFalse(parent["atomic"])
        self.assertEqual(parent["text"], canonical[parent["char_start"] : parent["char_end"]])
        self.assertIn(short, parent["text"])
        self.assertIn(neighbor, parent["text"])
        self.assertLess(parent["text"].index(short), parent["text"].index(neighbor))
        for sentence in parsed["sentences"]:
            self.assertEqual(
                canonical[sentence["char_start"] : sentence["char_end"]],
                sentence["text"],
            )


if __name__ == "__main__":
    unittest.main()
