"""Orthogonal taxonomy, registry facets, and per-redirect DNS pinning."""

from __future__ import annotations

import sys
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors import frontier_feeds, http_gate  # noqa: E402
from mangroo.collectors.gdelt import build_gdelt_url, collect_gdelt  # noqa: E402
from mangroo.collectors.normalizer import _DESK_TERMS, classify_facets, screen_document  # noqa: E402
from mangroo.collectors.rss import collect_rss  # noqa: E402
from mangroo.collectors.registry import (  # noqa: E402
    adapter_kind,
    load_registry,
    load_taxonomy,
    validate_registry,
)
from mangroo.engine.pipeline import enabled_rss_feed_urls  # noqa: E402
from mangroo.security import SSRFBlockedError  # noqa: E402

_NEW_FEEDS = {
    "yna_politics": ("https://www.yna.co.kr/rss/politics.xml", "T3", "POL", "POL.PARL", "KR"),
    "yna_economy": ("https://www.yna.co.kr/rss/economy.xml", "T3", "ECO", "ECO.MACRO", "KR"),
    "yna_industry": ("https://www.yna.co.kr/rss/industry.xml", "T3", "CORP", "CORP.SEMI", "KR"),
    "yna_international": ("https://www.yna.co.kr/rss/international.xml", "T3", "ECO", "ECO.TRADE", "GLOBAL"),
    "aitimes_kr": ("https://www.aitimes.com/rss/allArticle.xml", "T3", "AI", "AI.MODEL", "KR"),
    "openai_news": ("https://openai.com/news/rss.xml", "T2", "AI", "AI.MODEL", "US"),
    "deepmind_blog": ("https://deepmind.google/blog/rss.xml", "T2", "AI", "AI.MODEL", "GLOBAL"),
    "huggingface_blog": ("https://huggingface.co/blog/feed.xml", "T2", "AI", "AI.OSS", "GLOBAL"),
    "hn_algolia": ("https://hn.algolia.com/api/v1/search", "T3", "AI", "AI.OSS", "GLOBAL"),
}


class TestTaxonomy(unittest.TestCase):
    def test_v1_axes_domains_desks_and_geos(self) -> None:
        tax = load_taxonomy()
        self.assertEqual(tax["version"], "v1")
        self.assertEqual(tax["axes"], ["subject", "geo", "authority", "modality", "time_horizon"])
        self.assertEqual(set(tax["domains"]), {"CORP", "POL", "AI", "ECO", "LAW", "SOC"})
        self.assertEqual(len(tax["desks"]), 23)
        self.assertEqual(set(tax["geos"]), {"KR", "US", "CN", "EU", "JP", "GLOBAL"})
        for code, label in tax["desks"].items():
            domain = code.split(".", 1)[0]
            self.assertIn(domain, tax["domains"])
            self.assertTrue(label)
            self.assertNotIn(code, tax["geos"])
        for beat, facets in tax["legacy_beat_map"].items():
            self.assertIn(facets["default_desk"], tax["desks"])
            self.assertIn(facets["geo"], tax["geos"])
            self.assertTrue(beat)

    def test_registry_codes_new_feeds_and_bok(self) -> None:
        data = load_registry()
        validate_registry(data)
        by_id = {row["id"]: row for row in data["sources"]}
        self.assertEqual(len(by_id), 23)
        for source_id, (url, tier, domain, desk, geo) in _NEW_FEEDS.items():
            row = by_id[source_id]
            self.assertTrue(row["enabled"], source_id)
            self.assertEqual(row["url"], url)
            self.assertEqual(row["authority_tier"], tier)
            self.assertEqual(row["source_facets"], {"domain": domain, "default_desk": desk, "geo": geo})
            self.assertIn(row["beat"], load_taxonomy()["legacy_beat_map"])
            self.assertIn(row["modality"], load_taxonomy()["modalities"])
            self.assertIn(row["time_horizon"], load_taxonomy()["time_horizons"])
        for source_id in ("bok_press_rss", "bok_research_rss"):
            row = by_id[source_id]
            self.assertEqual(row["beat"], "policy")
            self.assertEqual(row["source_facets"]["default_desk"], "ECO.MONETARY")
            self.assertEqual(row["source_facets"]["geo"], "KR")
        self.assertEqual(adapter_kind("hn_algolia"), "hn_algolia")
        self.assertEqual(adapter_kind(by_id["hn_algolia"]), "hn_algolia")
        self.assertEqual(adapter_kind("yna_industry"), "rss")
        self.assertEqual(adapter_kind("aitimes_kr"), "rss")
        rss_urls = set(enabled_rss_feed_urls())
        for source_id, (url, *_rest) in _NEW_FEEDS.items():
            if source_id == "hn_algolia":
                self.assertNotIn(url, rss_urls)
            else:
                self.assertIn(url, rss_urls)
        blob = " ".join(row["url"].lower() for row in data["sources"])
        for banned in ("naver.com", "namu.wiki", "openalex.org", "arxiv.org"):
            self.assertNotIn(banned, blob)
        self.assertFalse(hasattr(frontier_feeds, "collect_openalex"))
        self.assertFalse(hasattr(frontier_feeds, "OPENALEX_WORKS"))
        rejected = {
            "id": "openalex",
            "kind": "press",
            "authority_tier": "T3",
            "beat": "tech",
            "chunk_profile": "news_article",
            "cadence": "hourly",
            "timeout_sec": 5,
            "enabled": False,
            "url": "https://api.openalex.org/works",
            "name": "OpenAlex",
            "source_facets": {"domain": "AI", "default_desk": "AI.MODEL", "geo": "GLOBAL"},
            "modality": "research",
            "time_horizon": "structural",
        }
        copied = dict(data)
        copied["sources"] = [*data["sources"], rejected]
        with self.assertRaises(ValueError):
            validate_registry(copied)


class TestFacets(unittest.TestCase):
    def test_samsung_export_control_and_particle_fallback(self) -> None:
        got = classify_facets("삼성전자 반도체 수출통제", "", {})
        self.assertEqual(got["desk"], ["CORP.SEMI", "ECO.TRADE"])
        self.assertEqual(got["domain"], ["CORP", "ECO"])
        self.assertEqual(got["geo"], ["KR", "US"])
        self.assertEqual(set(got["weights"]), {"CORP.SEMI", "ECO.TRADE"})
        self.assertAlmostEqual(sum(got["weights"].values()), 1.0)
        self.assertLessEqual(len(got["desk"]), 3)
        particles = classify_facets("", "삼성전자가 반도체를 수출통제는 검토했다", {})
        self.assertEqual(particles["desk"], ["CORP.SEMI", "ECO.TRADE"])
        self.assertEqual(particles["geo"], ["KR", "US"])
        fallback = classify_facets("오늘 하늘", "맑은 소식이 이어졌다", {
            "domain": "ECO",
            "default_desk": "ECO.MONETARY",
            "geo": "KR",
        })
        self.assertEqual(fallback["desk"], ["ECO.MONETARY"])
        self.assertEqual(fallback["geo"], ["KR"])
        self.assertEqual(fallback["weights"], {"ECO.MONETARY": 1.0})
        crowded = classify_facets("반도체 금리 물가 국회 입찰", "", {})
        self.assertEqual(len(crowded["desk"]), 3)

    def test_screening_stores_facets_and_adapters_stamp_source(self) -> None:
        body = "삼성전자 반도체 수출통제 " * 3
        screened = screen_document({
            "doc_id": "facet-1",
            "source": "rss",
            "title": "삼성전자 반도체 수출통제",
            "body_text": body,
            "raw_text": body,
            "meta": {"source_facets": {"domain": "AI", "default_desk": "AI.OSS", "geo": "JP"}},
        })
        self.assertIsNotNone(screened)
        assert screened is not None
        self.assertEqual(screened["meta"]["desk"], "산업1부")
        self.assertEqual(screened["meta"]["facets"]["desk"], ["CORP.SEMI", "ECO.TRADE"])
        self.assertEqual(screened["meta"]["facets"]["geo"], ["KR", "US"])
        gdelt = collect_gdelt(offline=True)
        meta = gdelt.items[0]["meta"]
        self.assertEqual(meta["source_id"], "gdelt_doc")
        self.assertEqual(meta["tier"], "T3")
        self.assertEqual(meta["beat"], "world")
        self.assertEqual(meta["source_facets"]["geo"], "GLOBAL")
        hn = frontier_feeds.collect_hn_algolia(offline=True)
        hn_meta = hn.items[0]["meta"]
        self.assertEqual(hn_meta["source_id"], "hn_algolia")
        self.assertEqual(hn_meta["source_facets"]["default_desk"], "AI.OSS")
        self.assertEqual(hn.items[0]["source"], "hn_algolia")

    def test_every_desk_and_english_geo_are_classifiable(self) -> None:
        desks = set(load_taxonomy()["desks"])
        self.assertEqual({code for _term, code in _DESK_TERMS}, desks)
        sentences = {
            "CORP.SEMI": "반도체 수주",
            "CORP.EARN": "영업이익 증가",
            "CORP.IND": "제조업 생산",
            "CORP.ENRG": "에너지 수급",
            "POL.PARL": "국회 일정",
            "POL.DIPL": "외교 일정",
            "POL.EXEC": "국무회의 개최",
            "POL.SEC": "국방 예산",
            "AI.MODEL": "인공지능 연구",
            "AI.OSS": "오픈소스 공개",
            "AI.POL": "인공지능기본법 제정",
            "AI.SAFE": "모델안전 점검",
            "ECO.MACRO": "물가 경로",
            "ECO.TRADE": "수출통제 검토",
            "ECO.MONETARY": "기준금리 동결",
            "ECO.MKT": "코스피 마감",
            "LAW.COURT": "판결 선고",
            "LAW.REG": "규제당국 점검",
            "LAW.PROC": "입찰 공고",
            "SOC.HLTH": "감염병 대응",
            "SOC.LABR": "최저임금 심의",
            "SOC.CLIM": "탄소중립 계획",
            "SOC.CITY": "지방자치 계획",
        }
        self.assertEqual(set(sentences), desks)
        for code, sentence in sentences.items():
            got = classify_facets(sentence, "", {})
            self.assertIn(code, got["desk"], sentence)
        us = classify_facets("Federal Reserve holds rates", "United States semiconductor export control", {})
        self.assertIn("ECO.MONETARY", us["desk"])
        self.assertIn("CORP.SEMI", us["desk"])
        self.assertIn("ECO.TRADE", us["desk"])
        self.assertIn("US", us["geo"])
        eu = classify_facets("European Union export control", "", {})
        self.assertEqual(eu["desk"], ["ECO.TRADE"])
        self.assertEqual(eu["geo"], ["EU"])
        english_ai = classify_facets("Open source language model", "", {})
        self.assertEqual(english_ai["desk"], ["AI.OSS", "AI.MODEL"])
        geo_only = classify_facets("유럽 소식", "현지 일정", {
            "domain": "POL",
            "default_desk": "POL.DIPL",
            "geo": "KR",
        })
        self.assertEqual(geo_only["desk"], ["POL.DIPL"])
        self.assertEqual(geo_only["domain"], ["POL"])
        self.assertEqual(geo_only["geo"], ["EU"])
        self.assertEqual(geo_only["weights"], {"POL.DIPL": 1.0})

    def test_offline_samples_use_legacy_category_and_registry_rows_keep_tier(self) -> None:
        rss = collect_rss(offline=True)
        self.assertEqual(len(rss.items), 7)
        for doc in rss.items:
            meta = doc["meta"]
            self.assertEqual(doc["source"], "rss")
            self.assertEqual(meta["sample"], "fixture")
            self.assertEqual(meta["provider"], "fixture")
            self.assertEqual(meta["beat"], "policy")
            self.assertEqual(meta["source_facets"], {"domain": "POL", "default_desk": "POL.EXEC", "geo": "KR"})
            self.assertNotIn("tier", meta)
            self.assertNotIn("authority_tier", meta)
            self.assertNotIn("source_id", meta)
        kagi = frontier_feeds.collect_kagi_small_web(offline=True)
        self.assertEqual(len(kagi.items), 1)
        kagi_meta = kagi.items[0]["meta"]
        self.assertEqual(kagi.items[0]["source"], "kagi_small_web")
        self.assertEqual(kagi_meta["sample"], "fixture")
        self.assertEqual(kagi_meta["provider"], "fixture")
        self.assertEqual(kagi_meta["beat"], "reference")
        self.assertEqual(kagi_meta["source_facets"], {"domain": "SOC", "default_desk": "SOC.CITY", "geo": "GLOBAL"})
        self.assertNotIn("tier", kagi_meta)
        self.assertNotIn("source_id", kagi_meta)
        geek = frontier_feeds.collect_geeknews(offline=True)
        self.assertEqual(geek.items[0]["meta"]["source_id"], "geeknews")
        self.assertEqual(geek.items[0]["meta"]["tier"], "T3")
        self.assertNotEqual(geek.items[0]["meta"].get("provider"), "fixture")


class TestDnsPin(unittest.TestCase):
    def test_private_resolution_is_refused(self) -> None:
        with patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", ("10.1.2.3", 443))]):
            with self.assertRaises(SSRFBlockedError):
                http_gate.pinned_ip("https://example.org/feed")

    def test_handler_connects_to_pinned_ip_and_keeps_hostname(self) -> None:
        handler = http_gate._PinnedHTTPS()
        seen: list[str] = []

        def pin(url: str) -> str:
            seen.append(url)
            return "8.8.8.8" if url.endswith("/a") else "1.1.1.1"

        def do_open(factory, req, **_kwargs):
            conn = factory(req.host, timeout=1)
            self.assertEqual(conn.host, req.host)
            with patch("socket.create_connection", return_value=Mock()) as created:
                conn._create_connection((req.host, 443))
            self.assertEqual(created.call_args.args[0][0], "8.8.8.8" if req.full_url.endswith("/a") else "1.1.1.1")
            return "ok"

        handler.do_open = do_open  # type: ignore[method-assign]
        with patch.object(http_gate, "pinned_ip", side_effect=pin):
            handler.https_open(urllib.request.Request("https://example.org/a"))
            handler.https_open(urllib.request.Request("https://news.example/b"))
        self.assertEqual(seen, ["https://example.org/a", "https://news.example/b"])

    def test_each_redirect_is_a_new_request_and_opener_has_no_proxy(self) -> None:
        urls: list[str] = []

        def invoke(_fetcher, url, _timeout, _headers):
            urls.append(url)
            if len(urls) == 1:
                return (302, b"", {"Location": "https://example.org/b"}), 1
            return (200, b"ok", {"Content-Type": "text/plain"}), 1

        with (
            patch.object(http_gate, "_invoke", side_effect=invoke),
            patch.object(http_gate, "validate_url", side_effect=lambda url, **_kw: url),
            patch.object(http_gate, "_host_banned", return_value=False),
        ):
            final, status, body, _headers, _n = http_gate._one_exchange(
                "https://example.org/a",
                timeout=1,
                headers={},
                fetcher=object(),
                live=False,
                cache_path=None,
            )
        self.assertEqual(urls, ["https://example.org/a", "https://example.org/b"])
        self.assertEqual((final, status, body), ("https://example.org/b", 200, b"ok"))
        opener = http_gate._build_direct_opener(http_gate._RedirectStop, http_gate._PinnedHTTPS())
        for handler in opener.handlers:
            proxies = getattr(handler, "proxies", None)
            if isinstance(proxies, dict):
                self.assertEqual(proxies, {})
        self.assertTrue(any(isinstance(h, http_gate._RedirectStop) for h in opener.handlers))
        self.assertTrue(any(isinstance(h, http_gate._PinnedHTTPS) for h in opener.handlers))
        original = urllib.request.getproxies
        http_gate._build_direct_opener(http_gate._RedirectStop, http_gate._PinnedHTTPS())
        self.assertIs(urllib.request.getproxies, original)

    def test_http_and_https_keep_a_preset_pin(self) -> None:
        handler = http_gate._PinnedHTTPS()

        def check(method: str, url: str) -> None:
            req = urllib.request.Request(url)
            req._mangroo_pin = "8.8.8.8"  # type: ignore[attr-defined]

            def do_open(factory, request, **_kwargs):
                conn = factory(request.host, timeout=1)
                with patch("socket.create_connection", return_value=Mock()) as created:
                    conn._create_connection((request.host, 80))
                self.assertEqual(created.call_args.args[0][0], "8.8.8.8")
                self.assertEqual(conn.host, request.host)
                return "ok"

            handler.do_open = do_open  # type: ignore[method-assign]
            with patch.object(http_gate, "pinned_ip", side_effect=AssertionError("dns")):
                getattr(handler, method)(req)

        check("http_open", "http://example.org/a")
        check("https_open", "https://example.org/a")

    def test_each_live_hop_pins_once_and_policy_does_not_resolve(self) -> None:
        pins: list[str] = []

        def pin(url: str) -> str:
            pins.append(url)
            return "8.8.8.8"

        resolves: list[bool] = []

        def validate(url: str, resolve_dns: bool = True) -> str:
            resolves.append(resolve_dns)
            return url

        def open_request(req, _timeout, context=None):
            del context
            self.assertEqual(req._mangroo_pin, "8.8.8.8")
            if req.full_url.endswith("/a"):
                return 302, b"", {"Location": "https://news.example/b"}
            return 200, b"ok", {}

        original = urllib.request.getproxies
        with (
            patch.object(http_gate, "validate_url", side_effect=validate),
            patch.object(http_gate, "_host_banned", return_value=False),
            patch.object(http_gate, "pinned_ip", side_effect=pin),
            patch.object(http_gate, "_open_request", side_effect=open_request),
        ):
            final, status, body, _headers, _n = http_gate._one_exchange(
                "https://example.org/a",
                timeout=1,
                headers={},
                fetcher=None,
                live=True,
                cache_path=None,
            )
        self.assertEqual((final, status, body), ("https://news.example/b", 200, b"ok"))
        self.assertEqual(pins, ["https://example.org/a", "https://news.example/b"])
        self.assertEqual(resolves, [False, False])
        self.assertIs(urllib.request.getproxies, original)
        http_gate._build_direct_opener(http_gate._RedirectStop, http_gate._PinnedHTTPS())
        self.assertIs(urllib.request.getproxies, original)

    def test_gdelt_lang_defaults_to_korean_and_all_clears_it(self) -> None:
        korean = build_gdelt_url("반도체")
        self.assertIn("sourcelang%3Akorean", korean)
        self.assertIn("mode=artlist", korean)
        untouched = build_gdelt_url("sourcelang:korean")
        self.assertEqual(untouched.count("sourcelang"), 1)
        cleared = build_gdelt_url("sourcelang:korean 반도체", lang="all")
        self.assertNotIn("sourcelang", cleared)
        with patch("socket.getaddrinfo", side_effect=AssertionError("dns")):
            self.assertIn("mode=artlist", build_gdelt_url("sourcelang:korean"))


if __name__ == "__main__":
    unittest.main()
