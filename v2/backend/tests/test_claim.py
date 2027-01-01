import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from v2.backend import api, financial, hydrate, synthesize


class AnalysisModes(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(synthesize, "RUNTIME", self.home))
        self.enterContext(patch.object(api, "related_articles", return_value={"related": []}))
        self.enterContext(patch.object(api, "SNAPSHOT", self.home / "snapshot.json", create=True))
        self.original_generate = synthesize.generate
        self.model = self.enterContext(patch.object(synthesize, "generate", side_effect=RuntimeError()))
        self.client = TestClient(api.app)
        self.text = "가상장비의 가격은 반드시 오른다."
        self.row = hydrate.source("https://example.org/news", "가격 조사", "장비 가격은 작년에 내렸다.", kind="opposition")
        self.research = self.enterContext(patch.object(api, "research", side_effect=lambda article, related: ([article, self.row], [])))

    def analyze(self, **kwargs):
        response = self.client.post("/api/v2/analyze/stream", json={"input": self.text, **kwargs})
        self.assertEqual(response.status_code, 200)
        return {event.splitlines()[0][7:]: json.loads(event.splitlines()[1][6:])
                for event in response.text.strip().split("\n\n")}

    def test_claim_is_not_evidence_and_cache_is_separate(self):
        self.text += "\n" + "가격 인상 전망. " * 30
        article = self.analyze()["done"]
        claim = self.analyze(mode="claim")["done"]
        self.assertNotEqual(article["id"], claim["id"])
        self.assertEqual(self.research.call_args.args[0]["mode"], "claim")
        self.assertEqual(self.research.call_args.args[0]["text"], self.text.strip())
        self.assertEqual(claim["sources"], [self.row])
        self.assertEqual(claim["claims"], [])
        self.assertEqual(claim["claim_audit"]["counter_arguments"], [])
        self.assertIn("degraded", claim)
        self.assertNotIn("story", synthesize.upgrade_snapshot(claim))
        self.assertEqual({r["mode"] for r in api.history()}, {"claim", "article"})
        self.analyze(mode="claim")
        self.assertEqual(self.research.call_count, 3)
        self.assertEqual(self.client.post("/api/v2/analyze/stream", json={"input": self.text, "mode": "other"}).status_code, 422)

    def test_audit_only_accepts_exact_quotes_and_source_tiers(self):
        valid = dict(point="하락 사례도 있다.", quote=self.row["text"], source_url=self.row["url"], tier="T1", attack_type="UNDERCUT")
        support = hydrate.source("https://example.net/price", "올해 조사", "올해 장비 가격은 올랐다.", kind="cross")
        self.research.side_effect = lambda article, related: ([article, self.row, support], [])
        draft = dict(hidden_premises=[dict(premise="가격 인상이 계속된다.", omission="시점이 빠졌다."),
                                      dict(premise="모든 장비에 적용된다.", omission="품목이 빠졌다.")],
                     counter_arguments=[valid, dict(valid, quote=self.text), dict(valid, source_url="https://example.org/fake"),
                                        dict(valid, point="가격이 500% 내렸다."), dict(valid, attack_type="")],
                     steelman_balance=dict(support=[dict(point="올해 상승", quote=support["text"], source_url=support["url"])]),
                     refined_claim="올해 가격 인상만으로 추세를 단정할 수 없다.")
        self.model.side_effect = None
        self.model.return_value = iter([json.dumps(draft)])
        events = self.analyze(mode="claim")
        audit = events["analysis"]["claim_audit"]
        self.assertEqual(audit, events["done"]["claim_audit"])
        self.assertEqual(audit["counter_arguments"], [dict(valid, tier="T3", start=0, end=len(self.row["text"]),
                                                            source_sha256=hashlib.sha256(self.row["text"].encode()).hexdigest())])
        self.assertEqual(audit["steelman_balance"]["counter"], audit["counter_arguments"])
        self.assertEqual(audit["steelman_balance"]["support"][0]["quote"], support["text"])
        self.assertEqual(audit["refined_claim"], draft["refined_claim"])
        self.assertEqual(audit["hidden_premises"], draft["hidden_premises"])
        self.assertEqual(events["done"]["financial_statements"], [])
        self.assertEqual(self.analyze(mode="claim")["done"]["claim_audit"], audit)
        self.model.assert_called_once()
        self.assertTrue(self.model.call_args.kwargs["schema"])

    def test_duplicate_premise_is_not_a_full_audit(self):
        draft = dict(hidden_premises=[dict(premise="인상 지속", omission="시점이 빠졌다.")] * 2,
                     counter_arguments=[dict(point="하락 사례", quote="작년에 내렸다.", source_url=self.row["url"], attack_type="ATTACK")],
                     refined_claim="모든 가격이 오른다.")
        self.model.side_effect = None
        self.model.return_value = iter([json.dumps(draft)])
        result = self.analyze(mode="claim")["done"]
        self.assertIn("degraded", result)
        self.assertFalse(result["claim_audit"]["hidden_premises"])
        self.assertNotEqual(result["claim_audit"]["refined_claim"], draft["refined_claim"])

    def test_saved_example_only_for_exact_claim(self):
        example = dict(mode="claim", input=self.text, id="example", article={"text": self.text}, sources=[], trace=[])
        api.SNAPSHOT.write_text(json.dumps(dict(claim_examples=[example], analyses=[])))
        self.research.side_effect = lambda article, related: ([article], [])
        self.assertTrue(self.analyze(mode="claim")["done"]["saved_example"])
        self.assertFalse(self.analyze()["done"].get("saved_example"))
        self.text += "?"
        result = self.analyze(mode="claim")["done"]
        self.assertFalse(result.get("saved_example"))
        self.assertFalse(result["claim_audit"]["steelman_balance"]["support"])
        self.assertNotIn("사실", result["claim_audit"]["refined_claim"])

    def test_article_lenses_and_opposition_use_source_material(self):
        wiki = hydrate.source("https://ko.wikipedia.org/wiki/가격", "가격", "하나다. 둘이다. 셋이다. 넷이다.", kind="wiki")
        self.research.side_effect = lambda article, related: ([article, self.row, wiki], [])
        self.model.side_effect = None
        self.model.return_value = iter([json.dumps({"lens_insights":{"종합":"가격 전망의 근거가 있나요?", "산업·영업":"500% 오를까요? [1]"}})])
        with patch.object(financial, "financial_statements", return_value=[dict(corp="가상장비", years=[])], create=True):
            result = self.analyze()["done"]
        self.assertEqual(result["financial_statements"][0]["corp"], "가상장비")
        self.assertEqual(set(result["lens_insights"]), {"종합", "산업·영업", "리스크 감사", "AI 기술"})
        self.assertIn("가격 전망의 근거가 있나요?", result["lens_insights"]["종합"])
        self.assertNotIn("500%", result["lens_insights"]["산업·영업"])
        self.assertEqual(result["counter_perspective"]["url"], self.row["url"])
        self.assertEqual(result["alternatives"][0]["role"], "steelman_counter")
        self.assertEqual(result["wiki_cards"][0]["summary"], "하나다. 둘이다. 셋이다.")
        self.assertIsInstance(result["summary"], dict)

    def test_storm_timeout_uses_cited_questions_not_extractive_interviews(self):
        markdown = "\n".join(f"## {p}\n무엇을 확인했나요?\n장비 가격은 작년에 내렸다. [1]" for p in synthesize.PERSONAS)
        with patch.dict(hydrate.KEYS, GEMINI_API_KEY=True), \
                patch.object(synthesize, "bounded_storm", side_effect=subprocess.TimeoutExpired("storm", 150)), \
                patch.object(synthesize, "gemini", return_value=markdown):
            report = synthesize.report("가격", [self.row])
        self.assertEqual(report["mode"], "multi_perspective_gemini")
        self.assertEqual([log["perspective"] for log in report["conversation_log"]], synthesize.PERSONAS)
        for log in report["conversation_log"]:
            turn = log["dlg_turns"][0]
            self.assertEqual(turn["user_utterance"], "무엇을 확인했나요?")
            self.assertIn("[1]", turn["answer"])
        self.assertNotIn("conversation_log", synthesize.extractive_report("가격", [self.row]))
        with patch.dict(hydrate.KEYS, GEMINI_API_KEY=None):
            extractive = self.client.post("/api/v2/storm", json=dict(topic="조사", sources=[self.row])).json()
        self.assertEqual(extractive["mode"], "extractive")
        self.assertIn(self.row["text"], extractive["conversation_log"][0]["dlg_turns"][0]["answer"])

    def test_native_interviews_remap_each_answer_to_input_sources(self):
        logs = [dict(perspective=p, dlg_turns=[dict(user_utterance="가격은?", agent_utterance="내렸다. [1]",
                                                        search_results=[self.row])]) for p in synthesize.PERSONAS]
        (self.home/"conversation_log.json").write_text(json.dumps(logs))
        (self.home/"url_to_info.json").write_text(json.dumps({"url_to_unified_index":{self.row["url"]:1}}))
        (self.home/"storm_gen_outline.txt").write_text("가격")
        (self.home/"storm_gen_article.txt").write_text("가격이 내렸다. [1]")
        data = synthesize.native_report(self.home, "가격", [hydrate.hydrate("본문"), self.row])
        self.assertEqual(data["mode"], "storm")
        self.assertEqual(data["conversation_log"][0]["dlg_turns"][0]["answer"], "내렸다. [2]")

    def test_one_structured_request_retries_transient_responses(self):
        ok = Mock(status_code=200)
        ok.json.return_value = {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
        with patch.dict(hydrate.KEYS, GEMINI_API_KEY=True), patch("time.sleep"), \
                patch("requests.post", side_effect=[Mock(status_code=n) for n in (429, 503, 429)] + [ok]) as post:
            self.assertEqual("".join(self.original_generate("test", schema={"type": "OBJECT"})), "{}")
        self.assertEqual(post.call_count, 4)
        self.assertIn("gemini-3.5-flash-lite", post.call_args.args[0])
        self.assertEqual(set(post.call_args.kwargs["json"]["generationConfig"]), {"temperature", "responseMimeType", "responseSchema"})
