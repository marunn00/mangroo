import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mangroo.collectors import wiki
from mangroo.engine import article_analyzer as analyzer, storm_bridge


class FinalLensParity(unittest.TestCase):
    title = "내년 산업 기상도, 반도체만 맑음…철강·석화 4년째 흐림"

    def test_industry_reader_and_claims(self):
        outlook = "내년 국내 산업 기상도에서 반도체가 11개 주요 업종 중 유일하게 '맑음'으로 예보됐다."
        release = "대한상공회의소는 11개 업종별 협회와 함께 분석한 '2027년 산업 기상도' 조사 결과를 28일 발표했다."
        article = " ".join([outlook, "철강과 석유화학은 4년 연속 '흐림'으로 전망됐다.", release,
                            "대한상의는 업종별 경기 전망을 맑음(매우 좋음), 대체로 맑음(좋음), 흐림(어려움), 비(매우 어려움) 등 4단계로 나눴다."])
        url = "https://www.yna.co.kr/view/AKR20261228061100003"
        counter = dict(title="반도체 수요 증가의 전제", snippet="## 산업 기사 2026-12-28 기자 반도체 주문이…",
                       source_name="비교 보도", url="https://example.org/industry")
        with patch.object(analyzer, "_fetch_article_with_title", return_value=(article, url, self.title)), \
             patch.object(analyzer, "search_wikipedia_live", return_value=[]), \
             patch.object(analyzer, "_exa_hybrid", return_value=([], [counter], "ok")):
            card = analyzer.analyze_article(url=url, live=True)
        self.assertEqual(card["input"]["authority_tier"], "T3")
        self.assertIn("11개", " ".join(card["input"]["paragraphs"]))
        for key in ("claims", "claim_checks"):
            self.assertIn(len(card[key]), (2, 3))
            self.assertTrue({outlook, release}.issubset({row["claim"] for row in card[key]}))
            for row in card[key]:
                self.assertEqual(row["authority_tier"], "T3")
                self.assertNotIn("11개", row["nuance_summary"])
                self.assertEqual(row["verdict"], "UNVERIFIABLE")
        self.assertEqual([e["term"] for e in card["wiki_entities"]], ["반도체", "철강", "석유화학"])
        self.assertEqual(card["counter_perspective"]["url"], counter["url"])
        title, question = card["counter_perspective"]["critical_context"]
        self.assertEqual(title, counter["title"])
        self.assertTrue(question.endswith("?"))
        self.assertNotIn("##", " ".join(card["summary_presets"]["with_counter"]))
        for key in ("easy", "five_w", "with_counter"):
            self.assertEqual(len(set(card["summary_presets"][key])), 3)
        for term in ("기상도", "맑음", "흐림", "올해", "내년"):
            with self.assertRaises(ValueError):
                wiki.wiki_summary(term, offline=True)

    def test_503_retries_then_lite_with_quota(self):
        card = analyzer.analyze_article(text="반도체 주문이 증가했다.")
        result = {"claims": [{"id": 0, "nuance_summary": "주문은 매출과 다릅니다.\n실제 인도 시점을 확인하세요.",
                              "hidden_premise": "", "omissions": []}]}
        ok = SimpleNamespace(status=200, error=None, text=json.dumps({
            "choices": [{"message": {"content": json.dumps(result)}}]}))
        fail = SimpleNamespace(status=503, error="busy")
        service = SimpleNamespace(ledger=SimpleNamespace(consume_llm_quota=lambda *a, **kw: (True, 0)))
        with patch.dict("os.environ", {}, clear=True), \
             patch.object(storm_bridge, "_fast_target", return_value=("mock", "gemini-3.6-flash", "mock")), \
             patch.object(storm_bridge, "post_json", side_effect=[fail, fail, fail, ok]) as post, \
             patch.object(analyzer.time, "sleep") as sleep:
            analyzer.enrich_live(service, card)
        self.assertEqual(sleep.call_args_list, [call(0.8), call(2.0)])
        self.assertEqual(post.call_args.args[1]["model"], "gemini-3.5-flash-lite")
        self.assertEqual(card["planner_trace"]["llm_calls"], 4)
        self.assertEqual(card["model_status"], "ok")

    def test_reader_snapshot_budget(self):
        self.assertLess((ROOT / "assets/live_snapshot.json").stat().st_size, 600 * 1024)
