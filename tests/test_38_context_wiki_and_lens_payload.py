import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mangroo.collectors import wiki
from mangroo.engine import article_analyzer as analyzer, storm_bridge


class LensContextTests(unittest.TestCase):
    headline = "내년 산업 기상도, 반도체만 맑음…철강·석화 4년째 흐림"

    def test_pasted_excerpt_is_not_independent_evidence(self):
        text = "반도체 공급이 늘었다."
        source = {"body_text": f"제목\n{text} 추가 보도다.", "doc_id": "one"}
        self.assertEqual(analyzer._sources([source], text, None), [])
        self.assertFalse(analyzer._same(source["body_text"], text + " 독립적인 해석이다."))

    def test_industry_not_weather(self):
        card = analyzer.analyze_article(text=self.headline)
        self.assertEqual([row["term"] for row in card["wiki_entities"]], ["반도체", "철강", "석유화학"])
        self.assertEqual({row["title"] for row in card["related_reading"]["wiki_cards"]},
                         {"반도체", "철강", "석유화학"})
        self.assertEqual({key: len(rows) for key, rows in card["summary_presets"].items()},
                         {"easy": 3, "five_w": 3, "with_counter": 3})
        self.assertNotIn("어디: 기상도", card["summary_presets"]["five_w"])
        with patch.object(wiki, "fetch_url") as fetch:
            for term in "기상 맑음 흐림 안개 기상도 청신호 적신호 껑충 제자리 전망 예상 업종 키워드 11개 10대".split():
                self.assertIsNone(wiki.fetch_wiki_card_live(term), term)
            fetch.assert_not_called()
        with self.assertRaises(ValueError):
            wiki.wiki_summary("반도체", offline=False, fixture={"title": "기상", "extract": "대기 현상"})

    def test_bilingual_product_not_person_only(self):
        title = "머스크, '그록 4.8' 성능 공개...종합 지능 순위 26위서 6위로 껑충"
        article = title + "\n일론 머스크 CEO가 27일(한국시간) 그록을 공개했다. 순위가 20계단 상승했다."
        wiki_row = dict(title="Grok (chatbot)", extract="Grok is a chatbot.", url="https://en.wikipedia.org/wiki/Grok_(chatbot)")
        rows = [dict(title=name, snippet=name, source_name="보도", url=f"https://example.org/{i}")
                for i, name in enumerate(["머스크와 테슬라", "Grok benchmark limitations"])]
        with patch.object(analyzer, "search_wikipedia_live", return_value=[wiki_row]), \
             patch.object(analyzer, "_exa_hybrid", return_value=([], rows, "ok")):
            card = analyzer.analyze_article(text=article, live=True)
        self.assertEqual(card["counter_perspective"]["title"], rows[1]["title"])
        self.assertEqual(card["related_reading"]["wiki_cards"][0]["title"], wiki_row["title"])
        self.assertNotIn("어디: 한국시", card["summary_presets"]["five_w"])
        self.assertEqual([x["term"] for x in card["wiki_entities"]], ["일론 머스크", "그록 (챗봇)"])

    def test_short_source_hydrates_once(self):
        url = "https://www.yna.co.kr/view/context-test"
        body = "대한상공회의소는 내년 산업 조사 결과를 발표했다. 철강 수요가 감소할 것으로 전망했다."
        response = SimpleNamespace(status=200, error=None, text=body)
        with patch.object(analyzer, "_HYDRATE_CACHE", analyzer.OrderedDict()), \
             patch.object(analyzer, "fetch_url", return_value=response) as fetch:
            for _ in range(2):
                card = analyzer.analyze_article(text="산업 전망", url=url, fetcher=object())
                self.assertEqual(card["input"]["url"], url)
                self.assertEqual(card["input"]["authority_tier"], "T3")
                self.assertIn("대한상공회의소", card["input"]["excerpt"])
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(fetch.call_args.kwargs["timeout"], 5)

    def test_transient_retry_and_conservative_verdict(self):
        service = SimpleNamespace(ledger=SimpleNamespace(consume_llm_quota=lambda: True))
        for status in (503, 500, 502, 429):
            card = analyzer.analyze_article(text="반도체 공급이 늘었다.")
            data = {"claims": [{"id": 0, "nuance_summary": "공급 증가 폭은 독립 집계와 비교해야 합니다.",
                                "hidden_premise": "", "omissions": [], "verdict": "VERIFIED"}]}
            ok = SimpleNamespace(status=200, error=None, text=json.dumps({"choices": [{"message": {"content": json.dumps(data)}}]}))
            fail = SimpleNamespace(status=status, error="temporary")
            with patch.object(storm_bridge, "_fast_target", return_value=("mock", "mock", "mock")), \
                 patch.object(storm_bridge, "_take_quota", return_value=True), \
                 patch.object(storm_bridge, "post_json", side_effect=[fail, fail, ok]) as send, \
                 patch.object(analyzer.time, "sleep") as delay:
                analyzer.enrich_live(service, card)
            self.assertEqual(card["model_status"], "ok")
            self.assertEqual(delay.call_args_list, [call(0.8), call(2.0)])
            self.assertEqual(card["planner_trace"]["llm_calls"], 3)
            self.assertEqual(card["planner_trace"]["retries"], 2)
            self.assertEqual(card["claims"][0]["verdict"], "UNVERIFIABLE")
            for request in send.call_args_list:
                self.assertFalse({"frequency_penalty", "presence_penalty"} & request.args[1].keys())
