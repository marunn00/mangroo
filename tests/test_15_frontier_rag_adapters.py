"""Tests for Tier 1 Frontier RAG adapters (trafilatura, chonkie, sqlite-vec, embeddings) and Tier 0 fallbacks."""

from __future__ import annotations

import builtins
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors import normalizer, rss  # noqa: E402
from mangroo.config import (  # noqa: E402
    FASTEMBED_DIM,
    GEMINI_EMBEDDING_DIM,
    MAX_PROMPT_BODY_CHARS,
    PROMPT_HEAD_CHARS,
    PROMPT_TAIL_CHARS,
    VECTOR_DIM,
)
from mangroo.storage import chunker, hybrid_index, vector_store  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger  # noqa: E402


from chunk_fixture import source_meta


def _block_import(blocked_prefix: str):
    real_import = builtins.__import__

    def guarded(name, globals=None, locals=None, fromlist=(), level=0):
        if name == blocked_prefix or name.startswith(blocked_prefix + "."):
            raise ImportError(f"blocked {name}")
        return real_import(name, globals, locals, fromlist, level)

    return guarded


class TestFrontierRagAdapters(unittest.TestCase):
    def test_rss_extract_article_uses_trafilatura_and_falls_back(self) -> None:
        html = (
            "<html><body><nav>메뉴 광고</nav>"
            "<article><p>한빛반도체가 평택 후공정 라인에 1,200억 원을 신규 투자한다.</p>"
            "<p>장비 발주는 2027년 1분기부터 순차 진행될 예정이다.</p></article>"
            "</body></html>"
        )
        extracted = rss.extract_article_text(html)
        self.assertIn("한빛반도체", extracted)
        self.assertIn("1,200억", extracted)

        # Simulated missing trafilatura falls back cleanly to _ArticlePick.
        with mock.patch("builtins.__import__", side_effect=_block_import("trafilatura")):
            fallback = rss.extract_article_text(html)
        self.assertIn("한빛반도체", fallback)
        self.assertIn("1,200억", fallback)

    def test_normalizer_truncates_fenced_body_to_head_plus_tail(self) -> None:
        head_mark = "HEAD_ANCHOR_2500"
        mid_mark = "MIDDLE_DROPPED_SEGMENT"
        tail_mark = "TAIL_ANCHOR_1500"
        long_body = (
            head_mark
            + ("가" * 2600)
            + mid_mark
            + ("나" * 3000)
            + tail_mark
        )
        doc = {
            "doc_id": "norm-long-1",
            "source": "dart",
            "title": "대규모 시설투자 공시",
            "body_text": long_body,
        }
        screened = normalizer.screen_document(doc)
        self.assertIsNotNone(screened)
        fenced = screened["meta"]["fenced_body"]
        inner = fenced.split("\n", 1)[1].rsplit("\n", 1)[0]
        self.assertEqual(len(inner), MAX_PROMPT_BODY_CHARS)
        self.assertEqual(PROMPT_HEAD_CHARS + PROMPT_TAIL_CHARS, MAX_PROMPT_BODY_CHARS)
        self.assertIn(head_mark, inner)
        self.assertIn(tail_mark, inner)
        self.assertNotIn(mid_mark, inner)

    def test_chunker_uses_chonkie_for_news_and_preserves_cams_and_tables(self) -> None:
        news_text = (
            "한빛반도체는 평택 2공장 후공정 증설을 확정했다. "
            "총 투자금액은 1,200억 원이며 완공 목표는 2027년 6월이다.\n\n"
            + ("세부 장비 발주 일정은 공급사 협의 후 확정한다. " * 25)
        )
        result = chunker.chunk_document(
            news_text,
            meta={**source_meta("news"), "chunk_profile": "news_article", "corp": "한빛반도체", "source": "rss"},
        )
        canonical = result["canonical"]
        self.assertTrue(result["parents"])
        self.assertTrue(result["sentences"])
        for parent in result["parents"]:
            self.assertEqual(canonical[parent["char_start"] : parent["char_end"]], parent["text"])
        for sent in result["sentences"]:
            self.assertEqual(canonical[sent["char_start"] : sent["char_end"]], sent["text"])

        # Fallback when chonkie is unavailable still preserves exact CAMS offsets.
        with mock.patch("builtins.__import__", side_effect=_block_import("chonkie")):
            fb = chunker.chunk_document(
                news_text,
                meta={**source_meta("news"), "chunk_profile": "news_article", "corp": "한빛반도체", "source": "rss"},
            )
        self.assertTrue(fb["parents"])
        for sent in fb["sentences"]:
            self.assertEqual(fb["canonical"][sent["char_start"] : sent["char_end"]], sent["text"])

        # Atomic table preservation for filing_table remains untouched.
        table_text = (
            "사업부문 매출 요약\n"
            "| 부문 | 매출액 | 비중 |\n"
            "| --- | --- | --- |\n"
            "| 후공정 장비 | 1,200억 | 70% |\n"
            "| 검사 모듈 | 510억 | 30% |\n"
        )
        tbl_res = chunker.chunk_document(table_text, meta={**source_meta("table"), "chunk_profile": "filing_table"})
        table_parents = [p for p in tbl_res["parents"] if p["atomic"]]
        self.assertEqual(len(table_parents), 1)
        self.assertIn("후공정 장비", table_parents[0]["text"])
        self.assertIn("검사 모듈", table_parents[0]["text"])

    def test_vector_store_dynamic_sqlite_vec_and_provider_chain_reindex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "vec.sqlite3")
            # 1) Tier 0 hash128 (with sqlite-vec active when installed).
            store = vector_store.HybridChunkStore(db)
            try:
                self.assertEqual(store.vectors.provider.name, "hash")
                self.assertEqual(store.vectors.provider.dim, VECTOR_DIM)
                if hybrid_index.SQLITE_VEC_AVAILABLE and hasattr(store.conn, "enable_load_extension"):
                    self.assertTrue(store.uses_sqlite_vec)
                else:
                    self.assertFalse(store.uses_sqlite_vec)
                store.index_document(
                    "doc-1",
                    "한빛반도체 평택 후공정 투자금액 1,200억 원 공시.",
                    meta={**source_meta("doc-1"), "chunk_profile": "news_article", "corp": "한빛반도체"},
                )
                hits = store.search("한빛반도체 투자금액")
                self.assertTrue(hits)
            finally:
                store.close()

            # 2) Mocked Gemini 768d provider triggers automatic vec0 recreation & reindex.
            fake_768 = [0.01 * ((i % 7) + 1) for i in range(GEMINI_EMBEDDING_DIM)]
            fake_resp = mock.MagicMock()
            fake_resp.__enter__.return_value.read.return_value = json.dumps(
                {"embedding": {"values": fake_768}}
            ).encode("utf-8")

            with (
                mock.patch.dict(os.environ, {"MANGROO_LIVE_EMBEDDINGS": "1", "GEMINI_API_KEY": "test-key"}),
                mock.patch.object(hybrid_index.urllib.request, "urlopen", return_value=fake_resp),
            ):
                store2 = vector_store.HybridChunkStore(db)
                try:
                    self.assertEqual(store2.vectors.provider.name, "gemini-embedding-001")
                    self.assertEqual(store2.vectors.provider.dim, GEMINI_EMBEDDING_DIM)
                    row = store2.conn.execute(
                        "SELECT provider, embedding_dim FROM embedding_metadata WHERE table_name='sentence_chunks'"
                    ).fetchone()
                    self.assertEqual(tuple(row), ("gemini-embedding-001", GEMINI_EMBEDDING_DIM))
                    hits = store2.search("한빛반도체")
                    self.assertTrue(hits)
                finally:
                    store2.close()

            # 3) Mocked fastembed 384d provider also reindexes cleanly.
            fake_384 = [0.02 * ((i % 5) + 1) for i in range(FASTEMBED_DIM)]

            class FakeTextEmbedding:
                def __init__(self, **_kwargs):
                    pass

                def embed(self, texts):
                    return [fake_384 for _ in texts]

            fake_mod = type(sys)("fastembed")
            fake_mod.TextEmbedding = FakeTextEmbedding
            with (
                mock.patch.dict(os.environ, {"MANGROO_LIVE_EMBEDDINGS": "0", "GEMINI_API_KEY": ""}),
                mock.patch.dict(sys.modules, {"fastembed": fake_mod}),
            ):
                store3 = vector_store.HybridChunkStore(db)
                try:
                    self.assertEqual(store3.vectors.provider.name, "fastembed")
                    self.assertEqual(store3.vectors.provider.dim, FASTEMBED_DIM)
                    row = store3.conn.execute(
                        "SELECT provider, embedding_dim FROM embedding_metadata WHERE table_name='sentence_chunks'"
                    ).fetchone()
                    self.assertEqual(tuple(row), ("fastembed", FASTEMBED_DIM))
                finally:
                    store3.close()

    def test_hybrid_index_stdlib_fallback_when_sqlite_vec_missing(self) -> None:
        with mock.patch.object(hybrid_index, "SQLITE_VEC_AVAILABLE", False):
            ledger = BiTemporalLedger(":memory:")
            try:
                ledger.ingest_document(
                    {
                        "doc_id": "d-1",
                        "source": "dart",
                        "event_id": "ev-1",
                        "event_seq": "1",
                        "title": "한빛반도체 증설",
                        "summary": "평택 신규시설투자 1,200억 원",
                        "raw_text": "평택 신규시설투자 1,200억 원",
                        "url": "https://dart.fss.or.kr/1",
                        "published_at": "2026-12-20T00:00:00Z",
                    }
                )
                idx = hybrid_index.HybridIndex(ledger)
                self.assertFalse(idx.vectors.uses_sqlite_vec)
                idx.index_document(
                    doc_id="d-1",
                    event_id="ev-1",
                    title="한빛반도체 증설",
                    summary="평택 신규시설투자 1,200억 원",
                    body_text="평택 신규시설투자 1,200억 원",
                )
                hits = idx.search_rrf("평택 신규시설투자", limit=5)
                self.assertTrue(hits)
                self.assertEqual(hits[0]["event_id"], "ev-1")
            finally:
                ledger.close()


if __name__ == "__main__":
    unittest.main()
