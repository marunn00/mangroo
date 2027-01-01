"""Normalizer, adapter kinds, cooldown skip, and post-commit chunk indexing."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import types
import unittest
import urllib.request
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService  # noqa: E402
from mangroo.collectors.base import SourceReceipt  # noqa: E402
from mangroo.collectors.normalizer import screen_batch, screen_document  # noqa: E402
from mangroo.collectors.registry import SourceHealth, adapter_kind, load_registry, validate_registry  # noqa: E402
from mangroo.engine.pipeline import SOURCE_ORDER, collect_sources, commit_receipts  # noqa: E402

_NOW = "2026-04-01T00:00:00+00:00"
_FILING = (
    "한빛반도체는 평택 공장의 후공정 패키지 라인을 증설하고 "
    "투자금액을 천사백오십억원으로 정정한다고 공시했다. "
    "이사회 승인 조건을 충족하였고 투자기간은 내년 9월까지다."
)


def _doc(doc_id: str, body: str, *, title: str | None = None) -> dict:
    return {
        "doc_id": doc_id,
        "source": "dart",
        "external_id": doc_id,
        "event_id": f"ev-{doc_id}",
        "event_seq": "1",
        "title": title or "한빛반도체 공장 증설 공시",
        "summary": body[:80],
        "raw_text": body,
        "body_text": body,
        "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261220000412",
        "is_correction": False,
        "published_at": "2026-12-20T00:00:00Z",
        "facts": {},
        "meta": {"chunk_profile": "news_article"},
    }


class TestScreen(unittest.TestCase):
    def test_drops_wall_and_bait_and_keeps_tagged_filing(self) -> None:
        # Catches a login wall or a short bait headline being stored as a filing.
        bait = "미끼본문" * 5
        self.assertEqual(len(bait), 20)
        wall_html = "<html><body>Access Denied</body></html>" + ("안내문 " * 12)
        original = _doc("filing-1", _FILING + "\u200b")
        batch = screen_batch(
            [
                {"doc_id": "wall", "source": "rss", "body_text": wall_html, "raw_text": wall_html, "title": "로그인"},
                _doc("bait", bait, title="미끼"),
                original,
            ]
        )
        self.assertEqual([doc["doc_id"] for doc in batch], ["filing-1"])
        kept = batch[0]
        self.assertIn("\u200b", original["body_text"])
        self.assertNotIn("\u200b", kept["body_text"])
        self.assertNotIn("UNTRUSTED_DOC", kept["body_text"])
        self.assertIn("<UNTRUSTED_DOC", kept["meta"]["fenced_body"])
        self.assertIn("반도체", kept["body_text"])
        self.assertEqual(kept["meta"]["desk"], "산업1부")
        self.assertEqual(kept["meta"]["authority_tier"], "T4")
        self.assertIsNone(screen_document({"doc_id": "captcha", "body_text": "x" * 80 + " captcha "}))

    def test_rehash_marks_a_later_paste_and_not_a_different_story(self) -> None:
        # Catches a pasted article stored as a new story, or a different story marked as a rehash.
        pasted = _FILING * 2
        light_edit = pasted.replace("천사백오십억원", "천사백육십억원", 1)
        other = (
            "한국은행 금융통화위원회는 기준금리를 동결하고 소비자물가 경로가 목표에 수렴한다고 밝혔다. "
            "국회 본회의는 선거법 개정안 표결을 다음 주로 미뤘다."
        ) * 2
        batch = screen_batch(
            [
                _doc("first", pasted),
                _doc("second", light_edit),
                _doc("other", other, title="금리 동결과 선거법"),
            ]
        )
        by_id = {doc["doc_id"]: doc for doc in batch}
        self.assertNotEqual(by_id["first"]["meta"].get("relation"), "REHASH_OF")
        self.assertEqual(by_id["second"]["meta"]["relation"], "REHASH_OF")
        self.assertEqual(by_id["second"]["meta"]["rehash_of"], "first")
        self.assertNotEqual(by_id["other"]["meta"].get("relation"), "REHASH_OF")


class TestAdapterKind(unittest.TestCase):
    def test_maps_ids_without_breaking_registry_validation(self) -> None:
        # Catches a registry id that no longer reaches its collector, or a schema check that rejects official kinds.
        self.assertEqual(adapter_kind("dart_filings"), "dart")
        self.assertEqual(adapter_kind({"id": "dart_filings", "kind": "official"}), "dart")
        self.assertEqual(adapter_kind("gdelt_doc"), "gdelt")
        self.assertEqual(adapter_kind({"id": "gdelt_doc", "kind": "press"}), "gdelt")
        self.assertEqual(adapter_kind({"id": "missing", "kind": "official"}), "")
        self.assertEqual(adapter_kind({"id": "x", "kind": "html_diff"}), "html_diff")
        validate_registry(load_registry())


class TestPipelineCollect(unittest.TestCase):
    def test_offline_collect_keeps_primary_order_and_skips_urlopen(self) -> None:
        # Catches an extra adapter opening the network, or dart/koneps/rss leaving the front of the list.
        called: list[str] = []

        def _blocked(*_args, **_kwargs):
            called.append("urlopen")
            raise AssertionError("urlopen")

        original = urllib.request.urlopen
        urllib.request.urlopen = _blocked
        try:
            receipts = collect_sources(
                offline=True,
                fixtures_dir=APP_ROOT / "fixtures",
                timeout=0.25,
                extended=True,
            )
        finally:
            urllib.request.urlopen = original
        self.assertEqual(called, [])
        self.assertEqual(SOURCE_ORDER, ("dart", "koneps", "rss"))
        self.assertEqual([item.source for item in receipts[:3]], ["dart", "koneps", "rss"])
        self.assertTrue(all(item.status == "ok" for item in receipts[:3]))

    def test_three_failures_skip_dispatch(self) -> None:
        # Catches a cooled source being called again inside the same cooldown window.
        calls: list[dict] = []

        def collect_gdelt(**kwargs):
            calls.append(kwargs)
            return []

        self._run_with_gdelt(collect_gdelt, fail_times=3)
        self.assertEqual(calls, [])

    def test_available_source_is_dispatched_once(self) -> None:
        # Catches a cooldown check that skips a healthy source, or three koneps-style repeats.
        calls: list[dict] = []

        def collect_gdelt(**kwargs):
            calls.append(kwargs)
            return []

        self._run_with_gdelt(collect_gdelt, fail_times=0)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["offline"])
        self.assertIsNone(calls[0]["fetcher"])

    def _run_with_gdelt(self, collect_gdelt, *, fail_times: int) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            health_path = Path(tmp) / "health.sqlite3"
            if fail_times:
                health = SourceHealth(health_path)
                try:
                    for _ in range(fail_times):
                        health.record_result(
                            "guardian_world",
                            ok=False,
                            latency_ms=5,
                            valid_yield=0,
                            now=_NOW,
                        )
                    self.assertFalse(health.is_available("guardian_world", now_iso=_NOW, cadence_sec=3600))
                finally:
                    health.close()
            from unittest.mock import patch

            with patch("mangroo.collectors.frontier_feeds.collect_guardian", collect_gdelt):
                collect_sources(
                    offline=True,
                    fixtures_dir=APP_ROOT / "fixtures",
                    timeout=0.25,
                    health_db_path=health_path,
                    clock=lambda: _NOW,
                    extended=True,
                )


class TestChunkIndex(unittest.TestCase):
    def test_file_ledger_indexes_chunks_and_memory_does_not(self) -> None:
        # Catches a chunk write inside the ledger transaction, or a :memory: ledger opening a chunk file.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = MangrooService(db_path=root / "ledger.sqlite3")
            try:
                ingested, _merged = commit_receipts(
                    service,
                    [SourceReceipt(source="dart", status="ok", items=[_doc("file-1", _FILING)])],
                )
                self.assertEqual(ingested, 1)
                chunk_path = root / "chunks.sqlite3"
                self.assertTrue(chunk_path.exists())
                conn = sqlite3.connect(chunk_path)
                try:
                    count = conn.execute("SELECT COUNT(*) FROM parent_chunks").fetchone()[0]
                    for table, key in (("parent_chunks", "parent_id"), ("sentence_chunks", "sentence_id")):
                        rows = conn.execute(f"""SELECT {key}, json_extract(provenance_json,'$.facets.domain')
                                                 FROM {table}""").fetchall()
                        self.assertTrue(rows)
                        for chunk_id, domains in rows:
                            codes = {r[0] for r in conn.execute(
                                "SELECT code FROM chunk_facets WHERE chunk_id=? AND facet_type='domain'", (chunk_id,))}
                            self.assertTrue(codes)
                            self.assertEqual(codes, set(json.loads(domains)))
                finally:
                    conn.close()
                self.assertGreater(count, 0)
            finally:
                service.close()

        memory = MangrooService(db_path=":memory:")
        opened: list[str] = []

        class _Spy:
            def __init__(self, db_path: str) -> None:
                opened.append(db_path)
                raise AssertionError("chunk store opened for :memory:")

            def close(self) -> None:
                return None

        import mangroo.storage.vector_store as vector_store

        original = vector_store.HybridChunkStore
        vector_store.HybridChunkStore = _Spy
        try:
            ingested, _merged = commit_receipts(
                memory,
                [SourceReceipt(source="dart", status="ok", items=[_doc("mem-1", _FILING)])],
            )
        finally:
            vector_store.HybridChunkStore = original
            memory.close()
        self.assertEqual(ingested, 1)
        self.assertEqual(opened, [])

    def test_index_failure_keeps_the_ledger_row(self) -> None:
        # Catches a chunk-index error rolling back documents that were already committed.
        import mangroo.storage.vector_store as vector_store

        class _Boom:
            def __init__(self, db_path: str) -> None:
                self.db_path = db_path

            def index_document(self, *_args, **_kwargs):
                raise RuntimeError("index failed")

            def close(self) -> None:
                return None

        with tempfile.TemporaryDirectory() as tmp:
            service = MangrooService(db_path=Path(tmp) / "ledger.sqlite3")
            original = vector_store.HybridChunkStore
            vector_store.HybridChunkStore = _Boom
            try:
                ingested, _merged = commit_receipts(
                    service,
                    [SourceReceipt(source="dart", status="ok", items=[_doc("keep-1", _FILING)])],
                )
                self.assertEqual(ingested, 1)
                row = service.ledger.conn.execute(
                    "SELECT doc_id FROM canonical_docs WHERE doc_id = ?",
                    ("keep-1",),
                ).fetchone()
                self.assertIsNotNone(row)
            finally:
                vector_store.HybridChunkStore = original
                service.close()


class TestOptionalAdapters(unittest.TestCase):
    def test_each_present_adapter_accepts_offline(self) -> None:
        # Missing collector modules are skipped. Present ones must honor offline=True and fetcher=None.
        calls = (
            ("gdelt", self._gdelt),
            ("guardian", self._guardian),
            ("geeknews", self._feed("geeknews")),
            ("hn_algolia", self._feed("hn_algolia")),
            ("kagi_small_web", self._feed("kagi_small_web")),
            ("html_diff", self._html),
            ("wiki", self._wiki),
        )
        for name, loader in calls:
            with self.subTest(adapter=name):
                try:
                    fn = loader()
                except ImportError as exc:
                    self.skipTest(f"{name} adapter is not importable: {exc}")
                fn()

    def _guard(self, fn) -> None:
        def _blocked(*_args, **_kwargs):
            raise AssertionError("urlopen")

        original = urllib.request.urlopen
        urllib.request.urlopen = _blocked
        try:
            fn()
        finally:
            urllib.request.urlopen = original

    def _gdelt(self):
        from mangroo.collectors.gdelt import collect_gdelt

        def _run() -> None:
            self._guard(
                lambda: collect_gdelt(
                    offline=True,
                    query="sourcelang:korean",
                    fixture_bytes=None,
                    fetcher=None,
                    timeout=5,
                )
            )

        return _run

    def _named_feed(self, module: Any, name: str):
        fn = getattr(module, name, None)
        if not callable(fn):
            fn = getattr(module, "collect_" + name, None)
        if not callable(fn):
            raise ImportError(name)
        return fn

    def _guardian(self):
        import mangroo.collectors.frontier_feeds as feeds

        fn = self._named_feed(feeds, "guardian")
        return lambda: self._guard(lambda: fn(offline=True, fetcher=None))

    def _feed(self, name: str):
        def _load():
            import mangroo.collectors.frontier_feeds as feeds

            fn = self._named_feed(feeds, name)
            return lambda: self._guard(lambda: fn(offline=True, fetcher=None))

        return _load

    def _html(self):
        from mangroo.collectors.html_diff import watch_pages

        def _run() -> None:
            page = "https://www.korea.kr/news/offline-diff"
            with tempfile.TemporaryDirectory() as tmp:
                self._guard(
                    lambda: watch_pages(
                        [page],
                        store_path=Path(tmp) / "diff.sqlite3",
                        fetcher=None,
                        offline_html={page: "<body><p>그대로</p></body>"},
                    )
                )

        return _run

    def _wiki(self):
        from mangroo.collectors.wiki import wiki_summary

        return lambda: self._guard(lambda: wiki_summary("대한민국", offline=True, fetcher=None))


if __name__ == "__main__":
    unittest.main()
