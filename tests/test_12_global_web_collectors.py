"""Global and web collectors: RSS/Atom, GDELT, page diff, wiki, frontier feeds."""

from __future__ import annotations

import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors.frontier_feeds import (  # noqa: E402
    collect_geeknews,
    collect_guardian,
    collect_hn_algolia,
    collect_kagi_small_web,
    collect_openalex,
)
from mangroo.collectors.gdelt import build_gdelt_url, collect_gdelt  # noqa: E402
from mangroo.collectors.html_diff import diff_page, watch_pages  # noqa: E402
from mangroo.collectors.http_gate import GateResponse, decode_bytes  # noqa: E402
from mangroo.collectors.rss import collect_rss, parse_rss_xml  # noqa: E402
from mangroo.collectors.wiki import wiki_headers, wiki_summary, wikidata_aliases  # noqa: E402
from mangroo.config import DEFAULT_FIXTURES_DIR, RSS_SUMMARY_MAX_CHARS  # noqa: E402

_UA = "MANGROO/0.1 (local research; +https://marunn00.github.io/mangroo/)"


def _gate(
    url: str,
    *,
    status: int = 200,
    text: str = "",
    not_modified: bool = False,
    error: str | None = None,
) -> GateResponse:
    return GateResponse(
        url=url,
        status=status,
        body=text.encode("utf-8"),
        text=text,
        encoding="utf-8",
        not_modified=not_modified,
        from_cache=False,
        error=error,
    )


class TestGlobalWebCollectors(unittest.TestCase):
    def test_cp949_decoded_title_keeps_hangul(self) -> None:
        title = "산업부 한글 제목"
        summary = "짧은 한글 요약"
        xml = (
            '<?xml version="1.0" encoding="cp949"?>'
            "<rss version=\"2.0\"><channel><item>"
            f"<title>{title}</title>"
            "<link>https://www.korea.kr/news/cp949-hangul</link>"
            f"<description><![CDATA[<p>{summary}</p>]]></description>"
            "</item></channel></rss>"
        ).encode("cp949")
        text, _encoding = decode_bytes(xml, content_type="application/rss+xml; charset=cp949")
        items = parse_rss_xml(text)
        self.assertEqual(items[0]["title"], title)
        self.assertIn("한글", items[0]["title"])
        self.assertIn(summary, items[0]["summary"])
        self.assertNotIn("<p>", items[0]["summary"])

        atom = (
            '<?xml version="1.0" encoding="cp949"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            "<entry>"
            f"<title>{title}</title>"
            '<link href="https://www.korea.kr/news/cp949-atom" rel="alternate"/>'
            "<id>urn:mangroo:cp949</id>"
            "<updated>2026-12-20T00:00:00Z</updated>"
            f'<summary type="html">&lt;b&gt;{summary}&lt;/b&gt;</summary>'
            "</entry></feed>"
        ).encode("cp949")
        atom_text, _enc = decode_bytes(atom, content_type="application/atom+xml; charset=cp949")
        atom_items = parse_rss_xml(atom_text)
        self.assertEqual(atom_items[0]["title"], title)
        self.assertIn(summary, atom_items[0]["summary"])
        self.assertNotIn("<b>", atom_items[0]["summary"])

    def test_not_modified_is_ok_with_zero_items(self) -> None:
        import mangroo.collectors.rss as rss

        def _fetch(url: str, **_kwargs: object) -> GateResponse:
            return _gate(url, status=304, not_modified=True)

        original = rss.fetch_url
        rss.fetch_url = _fetch  # type: ignore[assignment]
        try:
            receipt = collect_rss(offline=False, feed_urls=["https://www.korea.kr/rss/policy.xml"])
        finally:
            rss.fetch_url = original
        self.assertEqual(receipt.status, "ok")
        self.assertEqual(receipt.items, [])
        self.assertIsNone(receipt.error)

    def test_html_diff_second_snapshot_returns_only_new_line(self) -> None:
        first = "<body><p>기존 문단은 그대로다.</p></body>"
        second = "<body><p>기존 문단은 그대로다.</p><p>새 줄만 추가됐다.</p></body>"
        url = "https://www.korea.kr/news/watch-me"
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "pages.sqlite3"
            baseline = watch_pages([url], store_path=store, offline_html={url: first})
            self.assertEqual(len(baseline), 1)
            self.assertFalse(baseline[0]["changed"])
            self.assertEqual(baseline[0]["body"], "")
            self.assertIn("기존 문단은 그대로다.", baseline[0]["text"])

            delta = watch_pages([url], store_path=store, offline_html={url: second})
        self.assertTrue(delta[0]["changed"])
        self.assertIn("새 줄만 추가됐다.", delta[0]["body"])
        self.assertNotIn("기존 문단은 그대로다.", delta[0]["body"])

        direct = diff_page(url=url, html=second, previous="기존 문단은 그대로다.", selector="body")
        self.assertEqual(direct["body"], "새 줄만 추가됐다.")
        self.assertTrue(direct["content_hash"])

    def test_gdelt_url_and_offline_skips_fetcher(self) -> None:
        url = build_gdelt_url("sourcelang:korean")
        self.assertIn("mode=artlist", url)
        self.assertIn("format=json", url)
        self.assertIn("timespan=24h", url)

        def _boom(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("fetcher called")

        receipt = collect_gdelt(offline=True, fetcher=_boom)
        self.assertEqual(receipt.status, "ok")
        self.assertGreaterEqual(len(receipt.items), 1)
        self.assertEqual(receipt.items[0]["source"], "gdelt")
        self.assertTrue(receipt.items[0]["url"])
        self.assertLessEqual(len(receipt.items[0]["summary"]), RSS_SUMMARY_MAX_CHARS)

    def test_wiki_offline_has_no_socket_and_live_header(self) -> None:
        def _boom(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("socket opened")

        original = urllib.request.urlopen
        urllib.request.urlopen = _boom  # type: ignore[assignment]
        try:
            summary = wiki_summary("망그루", lang="ko", offline=True, fetcher=_boom)
            aliases = wikidata_aliases("Q42", offline=True, fixture=["망그루", "MANGROO"], fetcher=_boom)
        finally:
            urllib.request.urlopen = original
        self.assertIn("오프라인", summary["extract"])
        self.assertEqual(aliases, ["망그루", "MANGROO"])
        headers = wiki_headers()
        self.assertEqual(headers["User-Agent"], _UA)

    def test_hydrated_bodies_are_capped_and_keep_url(self) -> None:
        import mangroo.collectors.rss as rss

        sentence = "같은 기사 본문 문장입니다. "
        article = "<article>" + "".join(f"<p>{sentence}{i}</p>" for i in range(40)) + "</article>"
        self.assertGreater(len(rss._to_plain(article)), RSS_SUMMARY_MAX_CHARS)
        feed = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>첫 색인</title>
            <link>https://www.korea.kr/news/hydrate-a</link>
            <guid>hydrate-a</guid>
            <description>짧음</description>
          </item>
          <item>
            <title>둘째 색인</title>
            <link>https://www.korea.kr/news/hydrate-b</link>
            <guid>hydrate-b</guid>
            <description>짧음</description>
          </item>
        </channel></rss>
        """

        def _fetch(url: str, **_kwargs: object) -> GateResponse:
            if url.endswith(".xml"):
                return _gate(url, text=feed)
            return _gate(url, text=article)

        original = rss.fetch_url
        rss.fetch_url = _fetch  # type: ignore[assignment]
        try:
            receipt = collect_rss(offline=False, feed_urls=["https://www.korea.kr/rss/feed.xml"])
        finally:
            rss.fetch_url = original
        self.assertEqual(receipt.status, "ok", receipt.error)
        self.assertEqual(len(receipt.items), 2)
        bodies = [item["raw_text"] for item in receipt.items]
        self.assertEqual(bodies[0], bodies[1])
        for item in receipt.items:
            self.assertLessEqual(len(item["summary"]), RSS_SUMMARY_MAX_CHARS)
            self.assertLessEqual(len(item["raw_text"]), RSS_SUMMARY_MAX_CHARS)
            self.assertTrue(item["url"].startswith("https://www.korea.kr/news/hydrate-"))
            self.assertIn("같은 기사 본문", item["summary"])
            self.assertNotIn("<article>", item["summary"])
            self.assertNotIn("<article>", item["raw_text"])
            self.assertLess(len(item["raw_text"]), len(rss._to_plain(article)))

    def test_offline_paths_do_not_call_urlopen(self) -> None:
        def _boom(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("urlopen called")

        original = urllib.request.urlopen
        urllib.request.urlopen = _boom  # type: ignore[assignment]
        try:
            rss = collect_rss(
                offline=True,
                fixture_path=DEFAULT_FIXTURES_DIR / "rss_rehash.xml",
                fetcher=_boom,
            )
            gdelt = collect_gdelt(offline=True, fetcher=_boom)
            wiki = wiki_summary("Mangroo", lang="en", offline=True, fetcher=_boom)
            aliases = wikidata_aliases("Q1", offline=True, fixture=["alpha"], fetcher=_boom)
            with tempfile.TemporaryDirectory() as tmp:
                page = "https://www.korea.kr/news/offline-diff"
                diff = watch_pages(
                    [page],
                    store_path=Path(tmp) / "diff.sqlite3",
                    fetcher=_boom,
                    offline_html={page: "<body><p>그대로</p></body>"},
                )
            frontier = [
                collect_geeknews(offline=True, fetcher=_boom),
                collect_guardian(offline=True, fetcher=_boom),
                collect_openalex(offline=True, fetcher=_boom),
                collect_hn_algolia(offline=True, fetcher=_boom),
                collect_kagi_small_web(offline=True, fetcher=_boom),
            ]
        finally:
            urllib.request.urlopen = original

        self.assertEqual(rss.status, "ok")
        self.assertEqual(len(rss.items), 7)
        self.assertEqual(gdelt.status, "ok")
        self.assertIn("Offline", wiki["extract"])
        self.assertEqual(aliases, ["alpha"])
        self.assertFalse(diff[0]["changed"])
        for receipt in frontier:
            self.assertEqual(receipt.status, "ok")
            self.assertTrue(receipt.items)
            self.assertLessEqual(len(receipt.items[0]["summary"]), RSS_SUMMARY_MAX_CHARS)
            self.assertLessEqual(len(receipt.items[0]["raw_text"]), RSS_SUMMARY_MAX_CHARS)
