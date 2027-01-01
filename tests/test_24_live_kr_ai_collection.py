"""Isolated checks for the live KR/AI registry, fact packs, and key loading. No network."""

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mangroo.collectors.base import SourceReceipt
from mangroo.collectors.normalizer import article_to_digest, attach_fact_pack, classify_facets, http_cache_path
from mangroo.collectors.registry import adapter_kind, load_registry
from mangroo.collectors.rss import collect_rss
from mangroo.config import RSS_SUMMARY_MAX_CHARS
from mangroo.engine import pipeline


def _run_collect():
    spec = importlib.util.spec_from_file_location("run_collect_mod", ROOT / "scripts" / "run_collect.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LiveKrAiCollection(unittest.TestCase):
    def test_registry_zero_key_feeds(self):
        rows = {row["id"]: row for row in load_registry()["sources"]}
        self.assertEqual(len(rows), 23)
        expected = {
            "yna_politics": "https://www.yna.co.kr/rss/politics.xml",
            "yna_economy": "https://www.yna.co.kr/rss/economy.xml",
            "yna_industry": "https://www.yna.co.kr/rss/industry.xml",
            "yna_international": "https://www.yna.co.kr/rss/international.xml",
            "aitimes_kr": "https://www.aitimes.com/rss/allArticle.xml",
            "openai_news": "https://openai.com/news/rss.xml",
            "deepmind_blog": "https://deepmind.google/blog/rss.xml",
            "huggingface_blog": "https://huggingface.co/blog/feed.xml",
            "bok_press_rss": "https://www.bok.or.kr/portal/bbs/P0000559/news.rss",
            "easylaw_notice_rss": "https://www.easylaw.go.kr/CSP/csp4/rssInfo/getRssNtc.do",
            "bok_research_rss": "https://www.bok.or.kr/imer/bbs/P0002455/news.rss?menuNo=500788",
        }
        for source_id, url in expected.items():
            self.assertTrue(rows[source_id]["enabled"], source_id)
            self.assertEqual(rows[source_id]["url"], url)
            self.assertEqual(rows[source_id]["timeout_sec"], 5)
        for source_id in ("korea_policy_briefing", "ministry_rss"):
            self.assertFalse(rows[source_id]["enabled"])
            self.assertIn("korea.kr", rows[source_id]["url"])
        self.assertEqual(adapter_kind("hn_algolia"), "hn_algolia")
        self.assertTrue(rows["hn_algolia"]["enabled"])
        blob = " ".join(row["url"] for row in rows.values()).lower()
        self.assertNotIn("openalex", blob)
        self.assertNotIn("naver", blob)
        self.assertNotIn("namu.wiki", blob)

    def test_desks_cover_six_domains_and_cap_at_three(self):
        samples = {
            "CORP": "삼성전자는 반도체 공장을 늘린다.",
            "POL": "국회는 외교 일정을 잡았다.",
            "AI": "오픈에이아이는 인공지능 모델을 공개했다.",
            "ECO": "한국은행은 기준금리를 유지했다.",
            "LAW": "조달청은 입찰 1건을 공고했다.",
            "SOC": "식약처는 바이오의약품 기준을 고시했다.",
        }
        seen = set()
        for domain, text in samples.items():
            facets = classify_facets(text, text, None)
            self.assertGreaterEqual(len(facets["desk"]), 1)
            self.assertLessEqual(len(facets["desk"]), 3)
            self.assertIn(domain, facets["domain"])
            seen.update(facets["domain"])
        self.assertEqual(seen, {"CORP", "POL", "AI", "ECO", "LAW", "SOC"})
        packed = classify_facets(
            "반도체 배터리 바이오 인공지능 국회 외교 금리 통상",
            "반도체 배터리 바이오 인공지능 국회 외교 금리 통상",
            None,
        )
        self.assertLessEqual(len(packed["desk"]), 3)
        self.assertGreaterEqual(len(packed["desk"]), 1)

    def test_fact_pack_is_verbatim_and_bounded(self):
        body = (
            "한국은행은 2026년 3월 12일 기준금리를 3.5%로 유지했다. "
            "국회는 2026년 4월 2일 반도체 지원법 1건을 의결했다. "
            "이 문장은 숫자도 날짜도 없다. "
            "산업통상자원부는 2025년 11월 1일 배터리 수출 2조원을 집계했다."
        )
        doc = attach_fact_pack({"title": "사실", "raw_text": body, "facts": {"amount": "2조원"}})
        bullets = doc["facts"]["bullets"]
        spans = doc["facts"]["evidence_spans"]
        chrono = doc["facts"]["chronology"]
        self.assertEqual(doc["facts"]["amount"], "2조원")
        self.assertIsInstance(bullets, list)
        self.assertLessEqual(len(bullets), 5)
        self.assertGreaterEqual(len(bullets), 2)
        self.assertNotIn("이 문장은 숫자도 날짜도 없다.", bullets)
        self.assertIn("3.5%", bullets[0])
        for bullet, span in zip(bullets, spans):
            self.assertEqual(bullet, span["quote"])
            self.assertEqual(body[span["char_start"] : span["char_end"]], bullet)
        self.assertEqual([row["date"] for row in chrono], sorted(row["date"] for row in chrono))
        again = attach_fact_pack(dict(doc))
        self.assertEqual(again["facts"]["bullets"], bullets)

    def test_signed_urls_skip_http_cache(self):
        self.assertIsNone(http_cache_path("https://opendart.fss.or.kr/api/list.json?crtfc_key=secret", "cache.sqlite3"))
        self.assertIsNone(http_cache_path("https://apis.data.go.kr/x?serviceKey=secret", "cache.sqlite3"))
        self.assertEqual(http_cache_path("https://www.yna.co.kr/rss/politics.xml", "cache.sqlite3"), "cache.sqlite3")

    def test_offline_rss_keeps_fact_lists(self):
        receipt = collect_rss(offline=True)
        self.assertEqual(receipt.status, "ok")
        self.assertGreater(len(receipt.items), 0)
        for doc in receipt.items:
            facts = doc["facts"]
            self.assertIsInstance(facts["bullets"], list)
            self.assertIsInstance(facts["chronology"], list)
            self.assertIsInstance(facts["evidence_spans"], list)
            self.assertLessEqual(len(doc["meta"]["facets"]["desk"]), 3)
            body = doc.get("raw_text") or ""
            for span in facts["evidence_spans"]:
                self.assertEqual(body[span["char_start"] : span["char_end"]], span["quote"])

    def test_key_load_only_for_live_and_redacted(self):
        module = _run_collect()
        order = []

        def keys():
            order.append("keys")

        class Service:
            def __init__(self, **_kwargs):
                order.append("svc")

            def collect(self, **_kwargs):
                return {"receipts": [], "ingested_docs": 0, "merged_docs": 0, "active_events": 0}

            def briefing(self, **_kwargs):
                return {"lens": "x", "count": 0, "items": []}

            def close(self):
                return None

        with patch.object(module, "load_live_keys", keys), patch.object(module, "MangrooService", Service):
            self.assertEqual(module.main(["--offline", "--json"]), 0)
            self.assertEqual(order, ["svc"])
            order.clear()
            self.assertEqual(module.main(["--json"]), 0)
            self.assertEqual(order, ["keys", "svc"])
        self.assertEqual(
            module._SECRET_RE.sub(r"\1=REDACTED", "crtfc_key=secret&serviceKey=other"),
            "crtfc_key=REDACTED&serviceKey=REDACTED",
        )


    def test_article_to_digest_keeps_decimals_and_skips_yna_boilerplate(self):
        facts = [
            "한국은행은 2026년 3월 12일 기준금리를 3.50%로 유지했다.",
            "국회는 2026년 4월 2일 반도체 예산 12조원을 의결했다.",
            "산업통상자원부는 2026년 5월 8일 배터리 수출 4.8조원을 집계했다.",
            "외교부는 2026년 6월 1일 통상 협상 2건을 마쳤다.",
            "식약처는 2026년 7월 9일 바이오 허가 15건을 냈다.",
        ]
        intro = "전체 내용을 이해하기 위해서는 기사 본문과 함께 읽어야 합니다. " * 12
        text = "(서울=연합뉴스) 김철수 기자 = " + intro + " ".join(facts)
        self.assertGreater(len(intro), RSS_SUMMARY_MAX_CHARS)
        pack = article_to_digest(text)
        digest = pack["digest"]
        bullets = pack["bullets"]
        self.assertGreaterEqual(len(bullets), 4)
        self.assertLessEqual(len(bullets), 5)
        self.assertLessEqual(len(digest), RSS_SUMMARY_MAX_CHARS)
        self.assertNotIn("전체 내용을 이해하기 위해서는", digest)
        self.assertNotIn("기자", digest)
        self.assertIn("4.8", digest)
        self.assertIn("3.50", digest)
        for bullet in bullets:
            self.assertIn(bullet, text)
            self.assertIn(bullet, digest)
        for span in pack["evidence_spans"]:
            self.assertEqual(digest[span["char_start"] : span["char_end"]], span["quote"])
        grok = article_to_digest("오픈에이아이는 2026년 8월 3일 Grok 4.8의 가격을 4.5달러로 정했다.")
        self.assertEqual(len(grok["bullets"]), 1)
        self.assertIn("Grok 4.8", grok["bullets"][0])
        self.assertIn("4.5", grok["bullets"][0])

    def test_default_live_feed_does_not_hydrate_inside_deadline(self):
        flags = []

        def _rss(**kwargs):
            flags.append(kwargs.get("hydrate_articles"))
            return SourceReceipt("rss", "ok", [])

        empty = SourceReceipt("dart", "ok", [])
        with patch.object(pipeline, "collect_rss", side_effect=_rss), patch.object(
            pipeline, "collect_dart", return_value=empty
        ), patch.object(pipeline, "collect_koneps", return_value=SourceReceipt("koneps", "ok", [])):
            pipeline.collect_sources(
                offline=False,
                fixtures_dir=ROOT / "fixtures",
                feed_urls=["https://www.yna.co.kr/rss/politics.xml"],
            )
            self.assertEqual(flags, [False])
            flags.clear()

            def injected(url, timeout=5, headers=None):
                return 200, b"", {}

            pipeline.collect_sources(
                offline=False,
                fixtures_dir=ROOT / "fixtures",
                feed_urls=["https://www.yna.co.kr/rss/politics.xml"],
                fetchers={"rss": injected},
            )
        self.assertEqual(flags, [True])


if __name__ == "__main__":
    unittest.main()
