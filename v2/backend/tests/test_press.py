import json
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import patch

from fastapi.testclient import TestClient
from v2.backend import alternatives, api, dispatch, hydrate, press_vectors, research, synthesize


def item(title, key, description="", day="02"):
    return (f"<item><title>{title}</title><link>https://www.example.org/{key}</link>"
            f"<description><![CDATA[{description}]]></description>"
            f"<pubDate>{day} Jan 2024 21:00:00 +0000</pubDate></item>")


class TestPress(unittest.TestCase):
    path = "/api/v2/press"
    origin = "http://127.0.0.1:8766"

    def setUp(self):
        runtime = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(synthesize, "RUNTIME", runtime))
        self.enterContext(patch.object(dispatch, "PRESS_FEEDS", {"공개신문": ["https://rss.example.org/feed"]}))
        self.client = TestClient(api.app, base_url=self.origin, headers={"origin": self.origin},
                                 client=("127.0.0.1", 8000))
        self.addCleanup(self.client.close)

    def refresh(self, items):
        feed = CompletedProcess([], 0, f"<rss><channel>{items}</channel></rss>".encode())
        with patch.object(dispatch.subprocess, "run", return_value=feed):
            response = self.client.post(self.path + "/refresh")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_public_feed_accumulates_once_and_searches_offline(self):
        with synthesize.db() as conn:
            conn.execute("INSERT INTO v2_1 VALUES('private','{}',0)")
        excerpt = "산업통상부 발표, 수출 12% 증가"
        rows = item("메모리반도체 수출 12%", "1", excerpt.replace("수출", "<b>수출</b>")) + item("수출 12% 증가", "1?utm_source=test", excerpt)
        rows += item("메모리반도체 수출 12%!", "2", excerpt) + item("수출 12% 날짜 오류", "3", excerpt, day="bad")
        rows += item("수출 12% 외부 사이트", "4", excerpt).replace("www.example.org", "evil.example.net")
        first = self.refresh(rows)
        reason = first["items"][0]["reason"]
        self.assertIn("산업통상부", reason)
        self.assertEqual(first, {"total": 1, "matched": 1, "items": [
            {"title": "메모리반도체 수출 12%", "publisher": "공개신문", "url": "https://www.example.org/1",
             "date": "2024-01-03", "excerpt": excerpt, "reason": reason}]})
        self.assertEqual(first, self.refresh(rows))
        latest = self.refresh(item("산업활동 2% 증가", "5", "산업통상부 발표, 산업활동과 반도체 수출 2% 증가", "03")
                              + item("금리 동결 결정", "6", "한국은행은 기준금리 동결을 결정했다."))
        self.assertEqual(latest["items"][0]["url"], "https://www.example.org/5")
        with patch.object(dispatch.subprocess, "run", side_effect=TimeoutExpired([], 5)):
            failed = self.client.post(self.path + "/refresh")
            self.assertEqual(failed.status_code, 503)
            self.assertEqual(failed.json(), latest)
            hits = self.client.get(self.path, params={"q": "도체 수출", "limit": 1})
            self.assertEqual(hits.json(), {"total": 3, "matched": 2, "items": first["items"]})
            self.assertEqual(self.client.get(self.path, params={"q": "금리 수출"}).json()["matched"], 0)

    def test_refresh_rejects_remote_origins_before_network(self):
        with patch.object(dispatch.subprocess, "run") as fetch:
            response = self.client.post(self.path + "/refresh", headers={"origin": "https://example.org"})
            self.assertEqual(response.status_code, 403)
            fetch.assert_not_called()

    def test_semantic_expansion_keeps_exact_first_and_rejects_unrelated_news(self):
        import numpy as np
        self.refresh(item("한국은행 물가 2% 발표", "1", "한국은행은 물가가 2% 올랐다고 발표했다.")
                     + item("한은 금리 동결", "2", "한은은 기준금리 동결을 결정했다.")
                     + item("수출 5%", "3", "산업통상부 발표, 수출 5% 상승"))
        (synthesize.RUNTIME / "fastembed").mkdir()
        with patch.object(press_vectors, "encoder") as model:
            model.return_value.embed.side_effect = lambda texts, **kw: iter(
                np.array([1, 0] if t.startswith("한국은행 물가") else [0, 1]) for t in texts)
            press_vectors.index_press()
            press_vectors.index_press()
            rows = self.client.get(self.path, params={"q":"한국은행","semantic":True}).json()
            self.assertEqual(rows["indexed"], 3)
            self.assertEqual(rows["matched"], 1)
            self.assertEqual([r["title"] for r in rows["items"]], ["한국은행 물가 2% 발표", "한은 금리 동결"])
            self.assertFalse(press_vectors.related_press("반도체", 2)["items"])

    def test_rss_compares_numeric_claim_locally_not_as_independent_proof(self):
        self.refresh(item("수출 12% 통계 발표", "1", "통계청 발표. 반도체 수출 증가율은 12%였다.")
                     + item("반도체 수출 12% 미래", "2", "통계청 발표. 반도체 수출 증가율은 12%였다.", "04"))
        article = hydrate.source("https://first.org/article", "반도체 수출 동향", "반도체 수출은 12% 증가했다.", "2024-01-03")
        with patch.object(api, "hydrate", return_value=dict(article, via="test")), \
                patch.object(api, "related_articles", return_value=dict(related=[])), \
                patch.object(research, "wiki", return_value=[]), patch.object(research, "exa", return_value=[]), \
                patch.object(research, "dart", return_value=[]), patch.dict(alternatives.JOBS, clear=True), \
                patch.object(synthesize, "generate", side_effect=RuntimeError("offline")) as model:
            result = json.loads(list(api.stream("반도체 수출 동향"))[-1].split("data: ")[1])
        self.assertEqual([r["url"] for r in result["sources"]], [article["url"], "https://www.example.org/1"])
        self.assertNotIn("통계 발표", model.call_args.args[0])
        claim = result["claims"][0]
        self.assertEqual(claim["verdict"], "불확실")
        self.assertEqual(claim["evidence_indices"], [])
        self.assertEqual(claim["citations"][1]["role"], "comparison")
        self.assertIn("반도체 수출 증가율은 12%였다.", result["story"]["story_beats"][1]["body"])
        self.assertEqual(result["viz"]["source_audit"]["kpi"]["independent"], 0)

    def test_press_holds_promotions_and_preserves_other_publishers(self):
        title = "소비자물가 2.7% 상승"
        excerpt = "국가데이터처에 따르면 소비자물가가 2.7% 올랐다."
        rows = item("건강빵 이어 초코츄러스 돌풍", "1", "올해 누적 판매량 3800만개를 돌파했다.")
        rows += item("추천 메뉴", "2", "신제품 출시, 가격 20% 할인") + item(title, "3")
        rows += item(title, "4", excerpt) + item("기준금리 동결설", "5", "업계는 3%를 예상했다.")
        rows += item("신한은행 대출 상품", "7", "신한은행은 대출 213억원을 공급한다고 밝혔다.")
        rows += item("불티나게 팔린다는 이 아이스크림", "8", "관세청에 따르면 수출액이 30% 증가했다.")
        self.assertEqual(self.refresh(rows)["total"], 1)
        self.assertEqual(dispatch.search_press("초코츄러스")["matched"], 0)
        with patch.object(dispatch, "PRESS_FEEDS", {"다른신문": ["https://rss.example.org/feed"]}):
            result = self.refresh(item(title, "6", excerpt))
        self.assertEqual({row["publisher"] for row in result["items"]}, {"공개신문", "다른신문"})
        front = self.client.get(self.path, params={"front": True}).json()
        self.assertEqual(front["total"], 2)
        self.assertEqual(len(front["items"]), 1)

    def test_ad_ineligible_and_rate_decision_shown_once(self):
        decision = "한국은행은 기준금리 동결을 결정했다."
        rows = item("주택 대출 특별 할인", "1", "한국은행 기준금리 동결 소식에 맞춰 신규 주택 대출 고객에게 2% 우대 금리를 제공한다고 발표했다.")
        rows += item("가계부채 여파 속 기준금리 동결", "2", decision)
        rows += item("기준금리 동결, 가계부채에 영향", "3", decision)
        rows += item("수출 12% 증가", "4", "산업통상부 발표, 수출 112% 증가")
        self.assertEqual(self.refresh(rows)["total"], 2)
        self.assertEqual(len(dispatch.search_press(front=True)["items"]), 1)

    def test_offline_followup_excludes_rss_without_renumbering(self):
        result = {"sources": [dict(title="원문", text="주택 가격이 올랐다."),
                              dict(title="발췌", text="기준금리 동결을 결정했다.", rss_only=True),
                              dict(title="공식", text="기준금리 결정문이다.")]}
        with patch.object(synthesize, "generate", side_effect=RuntimeError("offline")):
            answer = list(api.followup_events(api.Followup(id="test", question="기준금리"), result))[-1]
        self.assertIn("[3]", answer)
        self.assertNotIn("[2]", answer)

    def test_unquantified_news_needs_no_history_or_counter(self):
        article = hydrate.source("", "정책 논의", "정부가 정책을 논의했다.")
        story = synthesize.fallback_story(article, [article])
        for beat in story["story_beats"][:2]:
            beat["highlight_key"] = "정책"
        story["story_beats"][2].update(body="", highlight_key="")
        accepted = synthesize.accept_story(story, article, [article])
        self.assertEqual(accepted["hero_numbers"], [])
        self.assertIn("별도 출처는 없습니다", accepted["story_beats"][2]["body"])
        draft = dict(counter=dict(index=0, lines=[]), story_blueprint=story)
        with patch.object(synthesize, "generate", return_value=iter([json.dumps(draft)])):
            with self.assertRaises(StopIteration) as done:
                next(synthesize.synthesize([article]))
        self.assertIsNone(done.exception.value["counter_perspective"])
        self.assertEqual(done.exception.value["claims"], [])
