"""Gate decode/cache, OpenDART document ZIP, corp code, and the existing timeout contract."""

from __future__ import annotations

import gzip
import io
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors.dart import (  # noqa: E402
    build_corp_code_url,
    extract_document_text,
    resolve_corp_code,
)
from mangroo.collectors.http_gate import (  # noqa: E402
    ZipBombError,
    decode_bytes,
    fetch_url,
    post_json,
)
from mangroo.security import PolicyViolationError, ResponseTooLargeError  # noqa: E402


def _zip_bytes(name: str, payload: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, payload)
    return buf.getvalue()


class TestGateDartKoneps(unittest.TestCase):
    def test_gzip_feed_is_capped_after_decompression(self):
        url = "https://deepmind.google/blog/rss.xml"
        body = b"<rss>" + b" " * 100 + b"</rss>"
        def feed(url, **kwargs):
            return 200, gzip.compress(body), {}
        self.assertEqual(fetch_url(url, fetcher=feed).body, body)
        with patch("mangroo.collectors.http_gate.MAX_RESPONSE_BYTES", 80):
            with self.assertRaises(ResponseTooLargeError):
                fetch_url(url, fetcher=feed)

    def test_search_post_never_forwards_headers_on_redirect(self) -> None:
        gate = "mangroo.collectors.http_gate"
        with patch(gate + ".pinned_ip", return_value="1.1.1.1"), patch(
            gate + "._open_request", return_value=(307, b"", {"Location": "https://example.org"})
        ) as send:
            response = post_json("https://api.exa.ai/search", {"numResults": 3}, headers={}, timeout=10)
            self.assertEqual(response.error, "HTTP 307")
            with self.assertRaises(PolicyViolationError):
                post_json("https://example.org", {}, headers={})
            send.assert_called_once()
            req, timeout = send.call_args.args
            self.assertEqual((req.get_method(), timeout), ("POST", 5))

    def test_cp949_meta_charset_decodes_hangul(self) -> None:
        raw = '<html><head><meta charset="cp949"></head><body>한글공시</body></html>'.encode("cp949")
        text, encoding = decode_bytes(raw)
        self.assertEqual(encoding, "cp949")
        self.assertIn("한글공시", text)

    def test_not_modified_returns_empty_body(self) -> None:
        calls: list[dict[str, str]] = []

        def fetcher(url: str, timeout: float = 5, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
            calls.append(dict(headers or {}))
            if len(calls) == 1:
                return (200, b"filing-body", {"ETag": "abc"})
            return (304, b"ignored-body", {})

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "gate.sqlite3"
            first = fetch_url(
                "https://opendart.fss.or.kr/api/list.json?page=1",
                fetcher=fetcher,
                cache_path=cache,
                sleeper=lambda _s: None,
            )
            second = fetch_url(
                "https://opendart.fss.or.kr/api/list.json?page=1",
                fetcher=fetcher,
                cache_path=cache,
                sleeper=lambda _s: None,
            )
        self.assertEqual(first.body, b"filing-body")
        self.assertEqual(calls[1].get("If-None-Match"), "abc")
        self.assertTrue(second.not_modified)
        self.assertEqual(second.body, b"")
        self.assertEqual(second.status, 304)

    def test_document_xml_text_table_and_zip_bomb(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<document>
  <p>분기보고서 매출액이 늘었다</p>
  <table>
    <tr><td>항목</td><td>금액</td></tr>
    <tr><td>매출액</td><td>10억</td></tr>
  </table>
</document>
"""
        text = extract_document_text(_zip_bytes("document.xml", xml.encode("utf-8")))
        self.assertIn("분기보고서 매출액이 늘었다", text)
        self.assertIn("항목 | 금액", text)
        self.assertIn("매출액 | 10억", text)
        bomb = _zip_bytes("document.xml", b"A" * 300_000)
        with self.assertRaises(ZipBombError):
            extract_document_text(bomb)

    def test_status_020_is_retried_and_banned_host_is_not_fetched(self) -> None:
        calls: list[str] = []

        def fetcher(url: str, timeout: float = 5) -> bytes:
            calls.append(url)
            return b'{"status":"020","message":"limit"}'

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "gate.sqlite3"
            resp = fetch_url(
                "https://opendart.fss.or.kr/api/list.json?crtfc_key=secret-key",
                fetcher=fetcher,
                cache_path=cache,
                source_id="dart",
                attempts=3,
                sleeper=lambda _s: None,
            )
            self.assertEqual(len(calls), 3)
            self.assertIsNotNone(resp.error)
            self.assertNotIn("secret-key", resp.error or "")
            with sqlite3.connect(cache) as conn:
                row = conn.execute(
                    "SELECT source_id, error, attempts, url FROM failed_fetches"
                ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], "dart")
            self.assertNotIn("secret-key", row[1])
            self.assertNotIn("secret-key", row[3])

            banned_calls: list[str] = []

            def banned_fetcher(url: str, timeout: float = 5) -> bytes:
                banned_calls.append(url)
                return b"no"

            with self.assertRaises(PolicyViolationError):
                fetch_url("https://namu.wiki/w/test", fetcher=banned_fetcher, cache_path=cache)
            self.assertEqual(banned_calls, [])

    def test_corp_code_zip_and_live_url_has_no_xml_zip(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<result>
  <list>
    <corp_code>00126380</corp_code>
    <corp_name>한빛반도체</corp_name>
    <stock_code>005939</stock_code>
    <modify_date>20261201</modify_date>
  </list>
</result>
"""
        blob = _zip_bytes("CORPCODE.xml", xml.encode("utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "corp.sqlite3"
            by_name = resolve_corp_code("한빛반도체", corp_xml=blob, cache_path=cache, now=0)
            by_stock = resolve_corp_code("005939", corp_xml=None, cache_path=cache, now=0)
        self.assertEqual(by_name, "00126380")
        self.assertEqual(by_stock, "00126380")
        url = build_corp_code_url("dummy-key")
        self.assertEqual(url.split("?", 1)[0], "https://opendart.fss.or.kr/api/corpCode.xml")
        self.assertNotIn(".xml.zip", url)

    def test_timeout_contract_still_holds(self) -> None:
        from tests.test_02_collectors_hwpx_security import TestCollectorsHwpxSecurity

        TestCollectorsHwpxSecurity().test_timeout_graceful_degradation_receipt()


if __name__ == "__main__":
    unittest.main()
