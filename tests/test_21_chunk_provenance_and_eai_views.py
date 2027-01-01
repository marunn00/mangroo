"""Fail-closed citation proof on parent and child chunks.

Child chunk dict keys, in order:
    sentence_id, parent_id, text, search_text, char_start, char_end, provenance

Child table sentence_chunks columns, in order:
    sentence_id, parent_id, text, search_text, char_start, char_end, embedding, provenance_json
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from chunk_fixture import source_meta  # noqa: E402
from mangroo.storage.chunker import (  # noqa: E402
    ChunkProvenanceError,
    chunk_document,
    parent_chunk_id,
    validate_provenance,
)
from mangroo.storage import vector_store as vector_store_mod  # noqa: E402
from mangroo.storage.vector_store import HybridChunkStore  # noqa: E402

CHILD_DICT_KEYS = (
    "sentence_id",
    "parent_id",
    "text",
    "search_text",
    "char_start",
    "char_end",
    "provenance",
)
CHILD_SQL_COLUMNS = (
    "sentence_id",
    "parent_id",
    "text",
    "search_text",
    "char_start",
    "char_end",
    "embedding",
    "provenance_json",
)
_QUOTE = "한빛반도체 투자금액이 1,450억원으로 확정됐다."


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ChunkProvenanceTests(unittest.TestCase):
    def test_every_parent_and_child_has_proof_including_optional_fields(self) -> None:
        text = _QUOTE + " 다음 문장은 같은 부모에 남는다."
        meta = {**source_meta("doc-proof"), "issue_tracker_id": "EAI-21", "topic_axis": "capex", "chunk_profile": "filing_table"}
        parsed = chunk_document(text, meta=meta)
        self.assertGreaterEqual(len(parsed["parents"]), 1)
        self.assertGreaterEqual(len(parsed["sentences"]), 1)
        canonical = parsed["canonical"]
        for parent in parsed["parents"]:
            proof = parent["provenance"]
            self.assertEqual(proof["parent_chunk_id"], parent_chunk_id("doc-proof", parent["parent_id"]))
            self.assertEqual(proof["evidence_quote"], parent["text"])
            self.assertEqual(proof["evidence_quote"], canonical[proof["char_start"] : proof["char_end"]])
            self.assertEqual(proof["issue_tracker_id"], "EAI-21")
            self.assertEqual(proof["topic_axis"], "capex")
            self.assertIs(validate_provenance(proof, canonical), proof)
        for child in parsed["sentences"]:
            self.assertEqual(tuple(child), CHILD_DICT_KEYS)
            proof = child["provenance"]
            parent = next(item for item in parsed["parents"] if item["parent_id"] == child["parent_id"])
            self.assertEqual(proof["parent_chunk_id"], parent["provenance"]["parent_chunk_id"])
            self.assertEqual(proof["evidence_quote"], child["text"])
            self.assertEqual(canonical[child["char_start"] : child["char_end"]], child["text"])
            self.assertTrue(proof["span_verified"] is True)
            self.assertEqual(proof["quote_sha256"], _sha(proof["evidence_quote"]))
            self.assertEqual(proof["issue_tracker_id"], "EAI-21")
            self.assertEqual(proof["topic_axis"], "capex")

    def test_optional_fields_are_omitted_when_absent(self) -> None:
        parsed = chunk_document(_QUOTE, meta=source_meta("doc-plain"))
        proof = parsed["sentences"][0]["provenance"]
        self.assertNotIn("issue_tracker_id", proof)
        self.assertNotIn("topic_axis", proof)

    def test_chonkie_path_keeps_provenance(self) -> None:
        seen: list[int] = []

        class _Chunk:
            def __init__(self, text: str, start: int, end: int) -> None:
                self.text = text
                self.start_index = start
                self.end_index = end

        class RecursiveChunker:
            def __init__(self, tokenizer: str = "character", chunk_size: int = 900) -> None:
                self.chunk_size = chunk_size

            def chunk(self, text: str) -> list[_Chunk]:
                seen.append(self.chunk_size)
                pieces = []
                cursor = 0
                while cursor < len(text):
                    end = min(len(text), cursor + self.chunk_size)
                    pieces.append(_Chunk(text[cursor:end], cursor, end))
                    cursor = end
                return pieces

        module = types.ModuleType("chonkie")
        module.RecursiveChunker = RecursiveChunker
        previous = sys.modules.get("chonkie")
        sys.modules["chonkie"] = module
        try:
            text = "한빛증설확정 " * 300
            parsed = chunk_document(text, meta={**source_meta("chonkie-doc"), "chunk_profile": "news_article"})
        finally:
            if previous is None:
                sys.modules.pop("chonkie", None)
            else:
                sys.modules["chonkie"] = previous
        self.assertEqual(seen, [900])
        self.assertGreater(len(parsed["parents"]), 1)
        for parent in parsed["parents"]:
            validate_provenance(parent["provenance"], parsed["canonical"])
        for child in parsed["sentences"]:
            self.assertEqual(tuple(child), CHILD_DICT_KEYS)
            validate_provenance(child["provenance"], parsed["canonical"])

    def test_metadata_and_span_failures_are_closed(self) -> None:
        self.assertTrue(issubclass(ChunkProvenanceError, ValueError))
        base = source_meta("doc-bad")
        for invalid in (None, {}, {"domain": []}, {"domain": ["BAD"]},
                        {"domain": ["CORP"], "desk": ["POL.PARL"]}):
            with self.assertRaises(ChunkProvenanceError):
                chunk_document(_QUOTE, meta={**base, "facets": invalid})
        with self.assertRaises(ChunkProvenanceError):
            chunk_document(_QUOTE, meta={key: value for key, value in base.items() if key != "event_id"})
        for key, value in (
            ("source_name", "  "),
            ("source_name", ""),
            ("authority_tier", "T5"),
            ("source_url", "ftp://example.org/doc-bad"),
            ("source_url", "https:///missing-host"),
            ("published_at", "2026-02-30T00:00:00Z"),
            ("published_at", "2026-12-20"),
            ("ingested_at", "어제"),
            ("issue_tracker_id", "  "),
            ("evidence_quote", ""),
            ("char_start", -1),
            ("span_verified", True),
        ):
            with self.assertRaises(ChunkProvenanceError):
                chunk_document(_QUOTE, meta={**base, key: value})
        with self.assertRaises(ChunkProvenanceError):
            chunk_document(_QUOTE, meta=None)  # type: ignore[arg-type]
        raw = "가\r나 "
        proof = {
            **source_meta("raw"),
            "parent_chunk_id": "raw:p0000",
            "char_start": 0,
            "char_end": len(raw),
            "evidence_quote": raw,
            "quote_sha256": _sha(raw),
            "span_verified": True,
        }
        self.assertEqual(validate_provenance(proof, raw)["evidence_quote"], raw)
        for broken in (
            {**proof, "evidence_quote": raw.replace("\r", "\n")},
            {**proof, "evidence_quote": raw.strip(), "quote_sha256": _sha(raw.strip())},
            {**proof, "quote_sha256": _sha(raw.strip())},
            {**proof, "quote_sha256": _sha(raw).upper()},
            {**proof, "span_verified": False},
            {**proof, "span_verified": "true"},
            {**proof, "char_end": len(raw) + 1},
            {**proof, "char_start": True, "char_end": 1},
            {**proof, "planted": "x"},
        ):
            with self.assertRaises(ChunkProvenanceError):
                validate_provenance(broken, raw)
        parsed = chunk_document("첫째 문장이다.\r\n둘째 문장이다.", meta=source_meta("crlf"))
        parent_proof = parsed["parents"][0]["provenance"]
        validate_provenance(parent_proof, parsed["canonical"])
        validate_provenance(parent_proof, "첫째 문장이다.\r\n둘째 문장이다.")
        with self.assertRaises(ChunkProvenanceError):
            validate_provenance(parent_proof, "첫째 문장이다.\n둘째 문장이다.")
        with self.assertRaises(ChunkProvenanceError):
            chunk_document("   ", meta=base)


class ChunkStoreProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "chunks.sqlite3")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_search_returns_persisted_parent_and_child_proof(self) -> None:
        text = _QUOTE + " 무관한 날씨 이야기만 적는다."
        meta = {**source_meta("doc-search"), "issue_tracker_id": "EAI-21", "topic_axis": "capex"}
        store = HybridChunkStore(self.db_path)
        try:
            columns = [row["name"] for row in store.conn.execute("PRAGMA table_info(sentence_chunks)")]
            self.assertEqual(tuple(columns), CHILD_SQL_COLUMNS)
            indexed = store.index_document("doc-search", text, meta=meta)
            hits = store.search("한빛반도체 투자금액", top_k=1)
            self.assertEqual(len(hits), 1)
            hit = hits[0]
            self.assertEqual(hit["provenance"]["evidence_quote"], hit["sentence"])
            self.assertEqual(hit["parent_provenance"]["evidence_quote"], hit["parent_text"])
            self.assertEqual(hit["provenance"]["parent_chunk_id"], hit["parent_id"])
            self.assertEqual(hit["parent_provenance"]["parent_chunk_id"], hit["parent_id"])
            self.assertEqual(hit["provenance"]["issue_tracker_id"], "EAI-21")
            validate_provenance(hit["provenance"], indexed["canonical"])
            validate_provenance(hit["parent_provenance"], indexed["canonical"])
            stored = store.conn.execute("SELECT provenance_json FROM sentence_chunks").fetchone()
            self.assertEqual(json.loads(stored["provenance_json"])["quote_sha256"], hit["provenance"]["quote_sha256"])
        finally:
            store.close()

    def test_write_and_read_reject_tamper_and_legacy_rows(self) -> None:
        meta = source_meta("doc-keep")
        store = HybridChunkStore(self.db_path)
        try:
            store.index_document("doc-keep", _QUOTE, meta=meta)
            real = vector_store_mod.chunk_document

            def broken(text: str, *, meta: dict) -> dict:
                parsed = real(text, meta=meta)
                bad = dict(parsed["sentences"][0]["provenance"])
                bad["quote_sha256"] = "0" * 64
                parsed["sentences"][0]["provenance"] = bad
                return parsed

            vector_store_mod.chunk_document = broken
            try:
                with self.assertRaises(ChunkProvenanceError):
                    store.index_document("doc-keep", _QUOTE + " 바뀐 문장이다.", meta=meta)
            finally:
                vector_store_mod.chunk_document = real
            kept = store.search("한빛반도체 투자금액")
            self.assertEqual(kept[0]["sentence"], _QUOTE)
            with self.assertRaises(ChunkProvenanceError):
                store.index_document("other-doc", _QUOTE, meta=meta)
            self.assertEqual(store.search("한빛반도체 투자금액")[0]["sentence"], _QUOTE)

            store.conn.execute(
                "UPDATE sentence_chunks SET provenance_json = NULL WHERE sentence_id LIKE 'doc-keep:%'"
            )
            store.conn.commit()
            with self.assertRaises(ChunkProvenanceError):
                store.search("한빛반도체 투자금액")
        finally:
            store.close()

    def test_legacy_table_without_proof_fails_closed_on_read(self) -> None:
        legacy = sqlite3.connect(self.db_path)
        legacy.executescript(
            """
            CREATE TABLE parent_chunks (
                parent_id TEXT PRIMARY KEY,
                doc_id TEXT,
                text TEXT,
                char_start INT,
                char_end INT,
                meta_json TEXT
            );
            CREATE TABLE sentence_chunks (
                sentence_id TEXT PRIMARY KEY,
                parent_id TEXT,
                text TEXT,
                search_text TEXT,
                char_start INT,
                char_end INT,
                embedding BLOB
            );
            """
        )
        legacy.commit()
        legacy.close()
        store = HybridChunkStore(self.db_path)
        try:
            columns = [row["name"] for row in store.conn.execute("PRAGMA table_info(sentence_chunks)")]
            self.assertEqual(tuple(columns), CHILD_SQL_COLUMNS)
            store.index_document("doc-legacy", _QUOTE, meta=source_meta("doc-legacy"))
            store.conn.execute("DELETE FROM chunk_canonical WHERE doc_id = 'doc-legacy'")
            store.conn.commit()
            with self.assertRaises(ChunkProvenanceError):
                store.search("한빛반도체 투자금액")
        finally:
            store.close()
