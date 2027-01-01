import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mangroo.api.server import MangrooService
from mangroo.collectors import http_gate
from mangroo.collectors.registry import load_registry
from mangroo.config import MAX_RESPONSE_BYTES
from mangroo.engine import pipeline
from mangroo.security import ResponseTooLargeError


class Prehydration(unittest.TestCase):
    def test_registry_gate_and_isolated_rss_failure(self):
        sources = {r["id"]: r for r in load_registry()["sources"]}
        for key in ("korea_policy_briefing", "ministry_rss"):
            self.assertFalse(sources[key]["enabled"])
        urls = pipeline.enabled_rss_feed_urls()
        self.assertEqual(set(urls), {sources[k]["url"] for k in (
            "bok_press_rss", "bok_research_rss", "easylaw_notice_rss", "yna_politics", "yna_economy",
            "yna_industry", "yna_international", "aitimes_kr", "openai_news", "deepmind_blog", "huggingface_blog")})
        calls = []

        def transport(url, timeout, headers):
            calls.append(url)
            self.assertLessEqual(timeout, 5)
            if url == urls[0]:
                return 404, b"", {}
            if url in urls:
                return 200, (ROOT / "fixtures" / "rss_rehash.xml").read_bytes(), {}
            return 200, b"{}", {}

        service = MangrooService(db_path=":memory:")
        self.addCleanup(service.close)
        with patch.object(http_gate, "_urllib_once", side_effect=transport), patch.object(
            http_gate, "validate_url", side_effect=lambda url, **kw: url
        ), patch.dict("os.environ", {"OPENDART_API_KEY": "", "KONEPS_SERVICE_KEY": ""}):
            result = service.collect(offline=False, sources="all")
        self.assertTrue(set(urls).issubset(calls))
        rss = next(r for r in result["receipts"] if r["source"] == "rss")
        self.assertEqual(len(rss["feeds"]), len(urls))
        self.assertEqual(rss["feeds"][0]["status"], "degraded")
        self.assertEqual(sum(row["count"] for row in rss["feeds"]), rss["count"])
        self.assertGreater(rss["accepted"], 0)
        self.assertGreaterEqual(sum(rss["domain_counts"].values()), rss["accepted"])
        for host in ("www.theguardian.com", "news.hada.io", "ko.wikipedia.org", "www.wikidata.org"):
            self.assertTrue(any(host in url for url in calls), host)
        self.assertFalse(any("api.gdeltproject.org" in url for url in calls))
        self.assertTrue(result["ingested_docs"])
        self.assertTrue(service.claims()["claims"])
        self.assertTrue(service.claims(urls[0])["warnings"])
        self.assertNotIn("no fetcher", str(result["receipts"]))
        self.assertIn(urls[0], service.health()["collection"]["inspect_urls"].values())

    def test_response_cap_at_stream_not_after_buffering(self):
        stream = io.BytesIO(b"x" * (MAX_RESPONSE_BYTES + 5000))
        with self.assertRaises(ResponseTooLargeError):
            http_gate._read_capped(stream)
        self.assertEqual(stream.tell(), MAX_RESPONSE_BYTES + 1)

    def test_redirect_revalidates_only_at_destination(self):
        destination = "https://www.bok.or.kr/portal/news.rss"
        calls = []

        def transport(url, timeout, headers):
            calls.append(dict(headers))
            if url != destination:
                return 302, b"", {"Location": destination}
            if headers.get("If-None-Match") == "news":
                return 304, b"", {}
            return 200, b"news", {"ETag": "news"}

        with tempfile.TemporaryDirectory() as tmp:
            for _ in range(2):
                result = http_gate.fetch_url("https://www.bok.or.kr/portal/", fetcher=transport,
                                             cache_path=Path(tmp) / "cache.sqlite3")
        self.assertNotIn("If-None-Match", calls[2])
        self.assertTrue(result.not_modified)

    def test_rollback_on_claim_failure(self):
        service = MangrooService(db_path=":memory:")
        self.addCleanup(service.close)
        with patch.object(service.claim_store, "index_document", side_effect=RuntimeError("failed index")):
            with self.assertRaises(RuntimeError):
                service.collect(offline=True)
        self.assertFalse(service.ledger.list_events())
        self.assertFalse(service.claims()["claims"])
