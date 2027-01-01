import datetime as dt
import json
import ssl
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mangroo.api.server import MangrooService, create_stdlib_server
from mangroo.collectors import http_gate
from mangroo.collectors.base import SourceReceipt
from mangroo.collectors.rss import collect_rss


class TestMacOSTrust(unittest.TestCase):
    url = "https://example.org/feed"

    @staticmethod
    def cert_failure(code):
        reason = ssl.SSLCertVerificationError(1, "CERTIFICATE_VERIFY_FAILED")
        reason.verify_code = code
        return urllib.error.URLError(reason)

    def test_missing_issuer_reopens_with_verified_system_context(self):
        initial = Mock()
        initial.open.side_effect = self.cert_failure(20)
        fallback = Mock()
        fallback.open.side_effect = urllib.error.HTTPError(
            self.url, 304, "Not Modified", {"ETag": "v1"}, None,
        )
        context = ssl.create_default_context()
        with (
            patch.object(http_gate.sys, "platform", "darwin"),
            patch.object(http_gate, "_macos_root_context", return_value=context) as roots,
            patch.object(http_gate.urllib.request, "build_opener", side_effect=[initial, fallback]) as build,
        ):
            result = http_gate._urllib_once(self.url, 5, {"If-None-Match": "v1"})
        self.assertEqual(result, (304, b"", {"ETag": "v1"}))
        roots.assert_called_once()
        redirect, https = build.call_args.args
        self.assertIs(redirect, http_gate._RedirectStop)
        self.assertIs(https._context, context)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertIs(initial.open.call_args.args[0], fallback.open.call_args.args[0])

    def test_hostname_and_non_macos_fail_closed(self):
        for platform, code in (("darwin", 62), ("darwin", 10), ("linux", 20)):
            with self.subTest(platform=platform, code=code):
                initial = Mock()
                failure = self.cert_failure(code)
                initial.open.side_effect = failure
                with (
                    patch.object(http_gate.sys, "platform", platform),
                    patch.object(http_gate, "_macos_root_context") as roots,
                    patch.object(http_gate.urllib.request, "build_opener", return_value=initial),
                    self.assertRaises(urllib.error.URLError) as caught,
                ):
                    http_gate._urllib_once(self.url, 5, {})
                self.assertIs(caught.exception, failure)
                roots.assert_not_called()

    def test_failed_system_trust_retry_remains_a_certificate_error(self):
        first = self.cert_failure(20)
        second = self.cert_failure(20)
        with (
            patch.object(http_gate.sys, "platform", "darwin"),
            patch.object(http_gate, "_macos_root_context", return_value=ssl.create_default_context()),
            patch.object(http_gate, "_open_request", side_effect=[first, second]) as request,
            self.assertRaises(urllib.error.URLError) as caught,
        ):
            http_gate._urllib_once(self.url, 5, {})
        self.assertIs(caught.exception, second)
        self.assertEqual(request.call_count, 2)


class TestCollectionStatus(unittest.TestCase):
    def setUp(self):
        self.service = MangrooService(db_path=":memory:")
        self.addCleanup(self.service.close)

    def test_source_query_default_core_all_and_invalid(self):
        server = create_stdlib_server(self.service, host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            def collect(query):
                url = f"http://127.0.0.1:{server.server_port}/api/collect{query}"
                return urllib.request.urlopen(urllib.request.Request(url, method="POST"), timeout=5)

            for query in ("", "?sources=core"):
                with collect(query) as response:
                    sources = [row["source"] for row in json.load(response)["receipts"]]
                    self.assertEqual(sources, ["dart", "koneps", "rss"])
            with collect("?sources=all") as response:
                sources = [row["source"] for row in json.load(response)["receipts"]]
                self.assertEqual(sources[:3], ["dart", "koneps", "rss"])
                self.assertIn("guardian", sources)
                self.assertNotIn("gdelt", sources)
            for query in ("?sources=unknown", "?sources=", "?sources=core&sources=all"):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    collect(query)
                with caught.exception as response:
                    self.assertEqual(response.code, 400)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_rss_304_is_not_a_new_document_or_failed_check(self):
        receipt = collect_rss(
            offline=False,
            feed_urls=["https://example.org/feed"],
            fetcher=lambda *a, **k: (304, b"", {}),
        )
        self.assertEqual(receipt.status, "ok")
        self.assertTrue(receipt.not_modified)
        self.assertEqual(receipt.items, [])

    def test_health_reports_live_receipts_but_not_offline_fixture_checks(self):
        self.service.collect()
        self.assertNotIn("collection", self.service.health())
        receipts = [
            SourceReceipt("dart", "ok"),
            SourceReceipt("koneps", "ok", not_modified=True),
            SourceReceipt("rss", "degraded", error="unavailable"),
        ]
        with (
            patch("mangroo.api.server.collect_sources", return_value=receipts),
            patch("mangroo.api.server.official_today", return_value=dt.date(2026, 12, 31)),
        ):
            self.service.collect(offline=False)
            result = self.service.health()["collection"]
        self.assertEqual(result["sources"], [
            {"source": "dart", "status": "ok"},
            {"source": "koneps", "status": "not_modified"},
            {"source": "rss", "status": "rest"},
        ])
        self.assertEqual(result["primary_changes"], 0)

    def test_recent_primary_revisions_and_unchecked_sources_do_not_prove_quiet(self):
        self.service.collect()
        receipts = [SourceReceipt("dart", "ok"), SourceReceipt("koneps", "ok")]
        with (
            patch("mangroo.api.server.collect_sources", return_value=receipts),
            patch("mangroo.api.server.official_today", return_value=dt.date(2026, 12, 21)) as today,
        ):
            self.service.collect(offline=False)
            self.assertGreater(self.service.health()["collection"]["primary_changes"], 0)
            today.return_value = dt.date(2026, 12, 31)
            self.assertNotIn("collection", self.service.health())
            receipts[1] = SourceReceipt("koneps", "degraded", error="unavailable")
            self.service.collect(offline=False)
            self.assertIsNone(self.service.health()["collection"]["primary_changes"])
