import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mangroo.collectors.rss import extract_article_text
from mangroo.engine.article_analyzer import analyze_article


class NumericTriageTests(unittest.TestCase):
    def test_noise_stays_in_reader_and_forecasts_share_one_card(self):
        article = (
            "조사 범위는 11개 업종이다.\n"
            "보고서는 올해 10대 키워드를 소개했다.\n"
            "대한상공회의소는 내년 반도체 매출이 8% 늘 것으로 전망했다.\n"
            "철강 매출은 내년에 3% 줄어들 것으로 예상했다."
        )
        card = analyze_article(text=article)
        self.assertIn("11개 업종", " ".join(card["input"]["paragraphs"]))
        self.assertEqual(len(card["claim_checks"]), 1)
        forecast = card["claim_checks"][0]
        self.assertEqual(forecast["numeric_triage"], "FORECAST_CONTEXT")
        self.assertIn("대한상공회의소", forecast["nuance_summary"])
        self.assertIn("타 기관", forecast["nuance_summary"])
        self.assertIn("전망", card["article_stance_lead"])
        self.assertEqual(forecast["verdict"], "UNVERIFIABLE")

    def test_primary_and_benchmark_direct_to_different_evidence(self):
        card = analyze_article(text=(
            "회사는 지난해 영업이익이 1200억원으로 확정됐다고 공시했다.\n"
            "그록은 자체 벤치마크에서 56.8점을 받아 6위를 기록했다."
        ))
        primary, benchmark = card["claim_checks"]
        self.assertEqual(primary["numeric_triage"], "PRIMARY_LEDGER")
        self.assertTrue(any("dart.fss.or.kr" in link["url"] for link in primary["action_links"]))
        self.assertEqual(benchmark["numeric_triage"], "BENCHMARK_REFRAME")
        self.assertIn("리더보드", benchmark["nuance_summary"])
        self.assertTrue(all(row["verdict"] == "UNVERIFIABLE" for row in (primary, benchmark)))

    def test_url_hosts_inherit_registry_tier_not_substring(self):
        for host, tier in {
            "www.yna.co.kr": "T3", "m.yna.co.kr": "T3", "opendart.fss.or.kr": "T1",
            "bok.or.kr": "T1", "easylaw.go.kr": "T1", "openai.com": "T2",
            "deepmind.google": "T2", "huggingface.co": "T2", "yna.co.kr.example.org": "T4",
        }.items():
            with self.subTest(host=host), patch(
                "mangroo.engine.article_analyzer.fetch_url",
                return_value=SimpleNamespace(status=200, error=None, body=b"",
                    text="공개 기사 본문은 기업의 투자 계획과 공개 일정에 관한 소식을 전했다. " * 6),
            ):
                self.assertEqual(analyze_article(url=f"https://{host}/article", fetcher=object())["input"]["authority_tier"], tier)

    def test_shared_html_extractor_excludes_adjacent_articles(self):
        body = "<p>산업 전망 보고서는 현장의 고용과 내년 설비 투자 계획을 상세히 다뤘다.</p>" * 4
        html = f"<html><body><article>{body}<aside><p>인접 기사 전용 문장</p></aside></article></body></html>"
        self.assertIn("산업 전망 보고서", extract_article_text(html))
        self.assertNotIn("인접 기사 전용 문장", extract_article_text(html))

    def test_structural_counts_stay_out_and_internal_rankings_share_benchmark_card(self):
        card = analyze_article(text=(
            "회사에서는 내부 성능 평가 결과를 공개했다.\n"
            "기존 모델보다 순위가 20계단 올랐다.\n"
            "삼성 지역에 건물 4곳을 열었다.\n"
            "회의에는 연사 5명과 참석자 35명이 자리했다.\n"
            "신고 현황은 2분기에 공개됐다."
        ))
        self.assertEqual([r["numeric_triage"] for r in card["claim_checks"]], ["BENCHMARK_REFRAME"])
        self.assertIn("35명", " ".join(card["input"]["paragraphs"]))

    def test_reader_markdown_autolink_is_not_html(self):
        text = "한국은행은 2026년 12월 28일 기준금리를 3%로 확정했다."
        markdown = f"Title: 한국은행 공지\nMarkdown Content:\n{text}\n자료 <https://bok.or.kr/more>"
        response = lambda body: SimpleNamespace(status=200, error=None, body=body.encode(), text=body)
        with patch("mangroo.engine.article_analyzer.fetch_url", side_effect=[response("짧은 응답"), response(markdown)]):
            card = analyze_article(url="https://www.bok.or.kr/article", fetcher=object())
        self.assertEqual(card["input"]["title"], "한국은행 공지")
        self.assertIn(text, card["input"]["paragraphs"])
        self.assertEqual(card["claim_checks"][0]["provenance_hops"], 0)
        self.assertTrue(any(row["authority_tier"] == "T1" and row["origin"] == "in_text" for row in card["chronology"]))

    def test_html_url_extracts_article_headline_instead_of_generic_excerpt(self):
        html_doc = (
            '<html><head><meta property="og:title" content="내년 국내 산업 기상도…반도체 유일 맑음 | 연합뉴스"></head>'
            "<body><article>"
            + "<p>대한상공회의소는 11개 업종별 협회와 함께 내년 산업 기상도 조사 결과를 발표했다.</p>" * 4
            + "</article></body></html>"
        )
        response = SimpleNamespace(status=200, error=None, body=html_doc.encode(), text=html_doc, url="https://www.yna.co.kr/view/AKR20261228061100003")
        with patch("mangroo.engine.article_analyzer.fetch_url", return_value=response):
            card = analyze_article(url="https://www.yna.co.kr/view/AKR20261228061100003", fetcher=object())
        self.assertEqual(card["input"]["title"], "내년 국내 산업 기상도…반도체 유일 맑음")

    def test_matching_search_snippet_is_a_link_not_verified_evidence(self):
        claim = "기업은 지난해 영업이익이 1200억원으로 확정됐다고 공시했다."
        source = {"title": "기업 영업이익", "snippet": claim, "url": "https://example.org/story",
                  "source_name": "검색 결과", "published_at": "2026-12-27", "authority_tier": "T4"}
        with patch("mangroo.engine.article_analyzer._exa_hybrid", return_value=([source], [], "ok")), patch(
            "mangroo.engine.article_analyzer.search_wikipedia_live", return_value=[],
        ):
            card = analyze_article(text=claim + "\n연구소는 따로 자료를 발표했다.", live=True)
        row = card["claim_checks"][0]
        self.assertEqual(row["verdict"], "UNVERIFIABLE")
        self.assertFalse(row["evidence_spans"])
        self.assertEqual(row["matched_sources"][0]["url"], source["url"])
