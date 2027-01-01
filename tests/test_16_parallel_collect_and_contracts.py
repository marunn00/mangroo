"""Collection transaction, X-Ray transport, public assets and published contracts."""

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from mangroo.api import server
from mangroo.collectors.base import SourceReceipt
from mangroo.collectors.dart import collect_dart
from mangroo.config import MAX_RESPONSE_BYTES
from mangroo.engine import pipeline
from mangroo.models import extract_valid
from mangroo.security import PolicyViolationError, ResponseTooLargeError, SSRFBlockedError


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.service = server.MangrooService(db_path=":memory:")
        self.addCleanup(self.service.close)


class Contracts(ServiceTest):
    def test_source_families_and_live_and_snapshot_extracts(self):
        expected = [
            "dart", "koneps", "rss", "hwpx", "gdelt", "geeknews",
            "guardian", "wiki", "html_diff", "exa", "rumor_xray",
        ]
        for name in ("canonical_doc", "event_revision", "briefing_v2"):
            schema = json.loads((ROOT / "contracts" / f"{name}.schema.json").read_text(encoding="utf-8"))
            props = schema["properties"]
            if name == "briefing_v2":
                props = props["items"]["items"]["properties"]
            self.assertEqual(props["source"]["enum"], expected, name)
        self.assertEqual(props["extract"], {"$ref": "#/$defs/unified_extract"})
        definition = schema["$defs"]["unified_extract"]
        self.assertFalse(definition["additionalProperties"])
        self.assertEqual(set(definition["required"]), set(definition["properties"]) - {"pragmatic_warning"})
        self.service.collect(sources="all")
        briefing = self.service.briefing(limit=100, live_llm=False)
        snapshot = json.loads((ROOT / "assets/live_snapshot.json").read_text(encoding="utf-8"))
        for payload in (briefing, snapshot["briefing"]):
            self.assertTrue(payload["items"])
            for row in payload["items"]:
                self.assertIn(row["source"], expected)
                extract = row["extract"]
                self.assertTrue(extract_valid(extract))
                self.assertEqual(set(extract), set(definition["properties"]))
                for key, rule in definition["properties"].items():
                    if "enum" in rule:
                        self.assertIn(extract[key], rule["enum"])


class Collection(ServiceTest):
    def test_four_concurrent_sources_commit_in_plan_order_on_caller(self):
        caller = threading.get_ident()
        conn = self.service.ledger.conn
        statements = []
        conn.set_trace_callback(lambda sql: statements.append((threading.get_ident(), sql.strip().upper())))
        barrier = threading.Barrier(4, timeout=2)
        completed = threading.Event()
        worker_ids = set()
        docs = collect_dart(offline=True).items

        def collect(kind):
            def run(**kwargs):
                worker_ids.add(threading.get_ident())
                barrier.wait()
                if kind == "guardian":
                    completed.set()
                elif kind == "dart":
                    completed.wait(2)
                return SourceReceipt(kind, "ok", docs if kind == "dart" else [])
            return run

        connections = []
        connect = sqlite3.connect

        def connect_spy(*args, **kwargs):
            connections.append(threading.get_ident())
            return connect(*args, **kwargs)

        with (
            patch.object(pipeline, "ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pool,
            patch.object(pipeline, "collect_dart", collect("dart")),
            patch.object(pipeline, "collect_koneps", collect("koneps")),
            patch.object(pipeline, "collect_rss", collect("rss")),
            patch("mangroo.collectors.frontier_feeds.collect_guardian", collect("guardian")),
            patch("sqlite3.connect", connect_spy),
        ):
            result = self.service.collect(sources="all")
        pool.assert_called_once_with(max_workers=4)
        self.assertTrue(completed.is_set())
        self.assertEqual(len(worker_ids), 4)
        self.assertNotIn(caller, worker_ids)
        self.assertEqual([r["source"] for r in result["receipts"][:4]], ["dart", "koneps", "rss", "guardian"])
        self.assertTrue(all(r["status"] == "ok" for r in result["receipts"]), result["receipts"])
        self.assertTrue(all(tid == caller for tid in connections))
        self.assertEqual({tid for tid, _ in statements}, {caller})
        self.assertEqual([s for _, s in statements if s.startswith(("BEGIN", "COMMIT"))],
                         ["BEGIN IMMEDIATE", "COMMIT"])
        self.assertGreater(result["ingested_docs"], 0)

    def test_correction_converges_in_both_orders(self):
        pair = [d for d in collect_dart(offline=True).items if d["meta"]["corp_code"] == "00126380"]
        views = []
        for order in (pair, pair[::-1]):
            service = server.MangrooService(db_path=":memory:")
            self.addCleanup(service.close)
            pipeline.commit_receipts(service, [SourceReceipt("dart", "ok", [doc]) for doc in order])
            event = service.ledger.get_event(pair[0]["event_id"])
            history = service.ledger.get_event_history(pair[0]["event_id"])
            views.append((event["latest_seq"], event["facts"], [(r["event_seq"], r["status"]) for r in history]))
        self.assertEqual(views[0], views[1])
        self.assertEqual(views[0][0], "20261220000412")
        self.assertEqual(len(views[0][2]), 2)

    def test_timeout_isolated_from_other_sources(self):
        release = threading.Event()
        finished = threading.Event()

        def slow(**kwargs):
            release.wait(3)
            finished.set()
            return SourceReceipt("guardian", "ok")

        try:
            with patch("mangroo.collectors.frontier_feeds.collect_guardian", slow):
                result = self.service.collect(sources="all", timeout=0.25)
        finally:
            release.set()
        self.assertTrue(finished.wait(2))
        failed = [r for r in result["receipts"] if r["status"] != "ok"]
        self.assertEqual([r["source"] for r in failed], ["guardian"])
        self.assertIn("TimeoutError", failed[0]["error"])

    def test_live_health_and_documents_share_transaction_and_rollback(self):
        conn = self.service.ledger.conn
        trace = []
        conn.set_trace_callback(lambda sql: trace.append((threading.get_ident(), sql.strip().upper())))
        receipts = [collect_dart(offline=True), SourceReceipt("rss", "degraded", error="unavailable")]
        with patch.object(server, "collect_sources", return_value=receipts):
            self.service.collect(offline=False)
            sql = [s for _, s in trace]
            self.assertEqual({tid for tid, _ in trace}, {threading.get_ident()})
            self.assertEqual([s for s in sql if s.startswith(("BEGIN", "COMMIT"))], ["BEGIN IMMEDIATE", "COMMIT"])
            writes = [s for s in sql[sql.index("BEGIN IMMEDIATE"):sql.index("COMMIT")] if s.startswith("INSERT")]
            self.assertTrue(any("SOURCE_HEALTH" in s for s in writes))
            self.assertEqual(conn.execute("SELECT n_fail FROM source_health WHERE source_id='rss'").fetchone()[0], 1)
            with patch.object(self.service.ledger, "ingest_document", side_effect=RuntimeError("ingest")):
                with self.assertRaisesRegex(RuntimeError, "ingest"):
                    self.service.collect(offline=False)
            self.assertFalse(conn.in_transaction)
            self.assertEqual(conn.execute("SELECT n_fail FROM source_health WHERE source_id='rss'").fetchone()[0], 1)


class XRay(ServiceTest):
    url = "https://example.org/article"

    def setUp(self):
        super().setUp()
        self.dns = self.enterContext(patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]))

    def test_reader_only_for_failed_or_thin_article(self):
        for primary in (OSError("offline"), b"<script>" + b"x" * 200 + b"</script><p>thin</p>"):
            with self.subTest(primary=type(primary)), patch.object(
                server, "safe_fetch_bytes", side_effect=[primary, b"Reader content from article."]
            ) as fetch:
                result = self.service.xray({"url": self.url})
                self.assertIn("Reader content", " ".join(result["new_sentences"]))
                self.assertEqual([c.args[0] for c in fetch.call_args_list], [self.url, "https://r.jina.ai/" + self.url])
                for call in fetch.call_args_list:
                    self.assertTrue(call.kwargs["resolve_dns"])
                    self.assertLessEqual(call.kwargs["timeout"], 5)
                    self.assertEqual(call.kwargs["max_bytes"], MAX_RESPONSE_BYTES)
        with patch.object(server, "safe_fetch_bytes", return_value=b"a" * 120) as fetch:
            self.service.xray({"url": self.url})
            fetch.assert_called_once()

    def test_refuse_unsafe_original_redirect_and_reader(self):
        with patch.object(server, "safe_fetch_bytes") as fetch:
            for domain in ("openapi.naver.com", "search.naver.com", "naver_search", "sub.namu.wiki."):
                with self.assertRaises(PolicyViolationError):
                    self.service.xray({"url": f"https://{domain}/page"})
            for ip in ("127.0.0.1", "10.0.0.2", "[::1]"):
                with self.assertRaises(SSRFBlockedError):
                    self.service.xray({"url": f"https://{ip}/"})
            fetch.assert_not_called()
            fetch.side_effect = SSRFBlockedError("denied redirect")
            with self.assertRaises(SSRFBlockedError):
                self.service.xray({"url": self.url})
            fetch.assert_called_once()
        self.dns.side_effect = lambda host, *args, **kwargs: [
            (0, 0, 0, "", ("127.0.0.1" if host == "r.jina.ai" else "8.8.8.8", 443))
        ]
        with patch.object(server, "safe_fetch_bytes", return_value=b"thin") as fetch:
            with self.assertRaises(SSRFBlockedError):
                self.service.xray({"url": self.url})
            fetch.assert_called_once()

    def test_reader_response_cap(self):
        fetch = Mock(side_effect=[b"thin", b"x" * (MAX_RESPONSE_BYTES + 1)])
        with patch.object(server, "safe_fetch_bytes", fetch), self.assertRaises(ResponseTooLargeError):
            self.service.xray({"url": self.url})

    def test_redirect_to_banned_domains_blocked_on_every_hop(self):
        from mangroo.security import _SafeRedirectHandler, validate_url

        handler = _SafeRedirectHandler(resolve_dns=True)
        for target in ("https://namu.wiki/w/test", "https://sub.namu.wiki./w/x", "https://search.naver.com/search.naver"):
            with self.subTest(target=target):
                with self.assertRaises(PolicyViolationError):
                    validate_url(target, resolve_dns=True)
                with self.assertRaises(PolicyViolationError):
                    handler.redirect_request(Mock(full_url=self.url), None, 302, "Found", {}, target)


class PublicFiles(unittest.TestCase):
    def test_vendor_scripts_and_private_paths(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server, "APP_ROOT", Path(tmp)):
            vendor = Path(tmp) / "assets/vendor"
            vendor.mkdir(parents=True)
            for name in ("echarts.min.js", "module.mjs"):
                (vendor / name).touch()
                self.assertEqual(server.resolve_public_file("/assets/vendor/" + name), (200, (vendor / name).resolve()))
            (vendor / "escaped.js").symlink_to(Path(tmp) / "private.js")
            for path in (
                "../../.env", "../src/mangroo/config.py", "%2E%2E/ok.js", "a%5Cb.js",
                "bad%00.js", "unlisted.py", "private.db-wal.js", ".env.js", "escaped.js",
            ):
                self.assertEqual(server.resolve_public_file("/assets/vendor/" + path), (403, None), path)
