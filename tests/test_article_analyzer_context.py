"""Public vault context is separate from proof of an individual claim."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mangroo.engine.article_analyzer import analyze_article
from mangroo.storage.chunker import chunk_document, validate_provenance
from mangroo.storage.ledger import BiTemporalLedger
from mangroo.storage.vector_store import HybridChunkStore


class ArticleContextTests(unittest.TestCase):
    def test_wiki_english_alias_after_korean_miss(self):
        from mangroo.collectors.wiki import search_wikipedia_live
        from mangroo.engine.article_analyzer import _core_entities

        response = {"title": "Grok", "extract": "Grok is a chatbot.",
                    "url": "https://en.wikipedia.org/wiki/Grok_(chatbot)", "offline": False}
        with patch("mangroo.collectors.wiki.wiki_summary", side_effect=[ValueError(), response]) as get:
            cards = search_wikipedia_live(_core_entities("그록 Grok"))
        self.assertEqual([c.kwargs["lang"] for c in get.call_args_list], ["ko", "en"])
        self.assertEqual(get.call_args.args[0], "Grok_(chatbot)")
        self.assertEqual(cards[0]["url"], response["url"])

    def test_live_hybrid_evidence_stays_out_of_the_feed(self):
        import json
        from mangroo.api.server import MangrooService

        service = MangrooService(db_path=":memory:")
        self.addCleanup(service.close)
        claim = "머스크가 그록 성능을 공개했다."
        snippet = claim + " 평가 조건은 미공개다."
        result = {"title": "그록 성능", "url": "https://example.org/elon-musk-grok",
                  "publishedDate": "2026-06-01T00:00:00Z", "highlights": [snippet]}
        resp = SimpleNamespace(error=None, text=json.dumps({"results": [
            result, {**result, "url": "https://news.naver.com/test"},
            {**result, "url": "https://example.org/bad", "highlights": ["password: private"]},
        ]}))
        wiki = {"title": "일론 머스크", "url": "https://ko.wikipedia.org/wiki/Musk",
                "extract": "기업가이다.", "offline": False}
        with patch.dict("os.environ", {"EXA_API_KEY": "test"}, clear=True), \
             patch("mangroo.engine.article_analyzer.search_wikipedia_live", return_value=[wiki]) as lookup, \
             patch("mangroo.collectors.http_gate.post_json", return_value=resp) as post:
            request = {"text": claim + " 이 부분은 비공개다."}
            card = service.analyze(request)
            self.assertTrue(service.analyze(request)["cached"])
            self.assertEqual(post.call_count, 2)
            lookup.assert_called_once()
            self.assertTrue(all("비공개" not in c.args[1]["query"] for c in post.call_args_list))
        self.assertEqual(len(card["related_reading"]["external_sources"]), 1)
        self.assertEqual({row["origin"] for row in card["chronology"]}, {"external", "wiki"})
        check = card["claim_checks"][0]
        self.assertEqual(check["verdict"], "UNVERIFIABLE")
        self.assertFalse(check["evidence_spans"])
        self.assertEqual(check["matched_sources"][0]["url"], result["url"])
        self.assertFalse(service.ledger.list_events())

    def setUp(self):
        ledger = BiTemporalLedger(":memory:")
        self.addCleanup(ledger.close)
        store = HybridChunkStore(":memory:")
        self.addCleanup(store.close)
        self.chunks = {}
        self.service = SimpleNamespace(ledger=ledger, vector_store=store, _chunks_for=lambda key: self.chunks.get(key, []))

    def add(self, key, title, body, *, day=1, source="rss", mode="live", url=None, indexed=False):
        stamp = f"2025-03-{day:02d}T09:00:00Z"
        url = url or f"https://example.com/{key}"
        meta = {"collection_mode": mode, "source_name": f"매체{key}", "source_id": source,
                "authority_tier": "T1" if source == "dart" else "T3", "facets": {"domain": ["CORP"]}}
        self.service.ledger.ingest_document({
            "doc_id": key, "source": source, "external_id": key, "event_id": key, "event_seq": "1",
            "title": title, "summary": title, "raw_text": body, "url": url,
            "published_at": stamp, "meta": meta, "facts": {},
        }, ingested_at=stamp)
        if indexed:
            info = {**meta, "source_url": url, "doc_id": key, "event_id": key, "published_at": stamp,
                    "ingested_at": stamp, "issue_tracker_id": "test:issue"}
            parsed = chunk_document(body, meta=info)
            self.chunks[key] = parsed["sentences"]
            self.service.vector_store.index_document(key, body, meta=info, parsed=parsed)

    def test_reader_searches_beyond_recent_events_without_padding_or_verifying_topic_matches(self):
        first = "한빛반도체는 평택 공장 증설에 500억원을 투자할 계획이다."
        second = "제주 해상풍력 사업은 주민 동의가 전제다."
        self.add("now", "산업계 소식", f"{first}\n{second}\n" + "별도 부록 자료입니다. " * 80, day=4, indexed=True)
        for i in range(45):
            self.add(f"noise{i}", "한빛반도체 야구단 시합", "오늘 야구 경기가 열렸다.", day=3)
        self.add("old", "한빛반도체 평택 공장 증설", "증설을 반대하는 주민 단체가 있다.", indexed=True)
        self.add("filing", "한빛반도체 평택 공장", "평택 공장 증설에 관한 공시다.", source="dart")
        self.add("wind", "제주 해상풍력 사업", "해상풍력 사업을 위한 토론회가 열렸다.")
        self.add("fake", "한빛반도체 평택 공장", f"{first} 실습 자료다.", mode="fixture", indexed=True)
        self.add("other", "한빛반도체 평택 공장", f"{first} 같은 주소다.", url="https://example.com/now", indexed=True)
        self.add("future", "한빛반도체 평택 공장", f"{first} 이후 기사다.", day=5, indexed=True)
        self.add("private", "한빛반도체 평택 공장", f"{first} 개인 자료다.", source="rumor")
        card = analyze_article(event_id="now", service=self.service)
        reading = card["related_reading"]
        self.assertEqual({row["event_id"] for row in reading["vault_related"]}, {"old", "wind", "filing"})
        self.assertTrue(any(row["url"] == "https://example.com/old" and not row["search_slot"]
                            for row in reading["counter_perspectives"]))
        self.assertTrue(any(row["url"] in {"https://example.com/filing", "https://example.com/old"}
                            and row["lift"] > 0 for row in reading["mba_keywords"]))
        self.assertTrue(any(row["when"] == "2025-03-01" and row["source_url"] == "https://example.com/filing"
                            for row in card["chronology"]))
        self.assertEqual(card["input"]["title"], "산업계 소식")
        self.assertEqual(card["input"]["source_name"], "매체now")
        self.assertEqual(card["input"]["authority_tier"], "T3")
        self.assertEqual(card["input"]["published_at"], "2025-03-04T09:00:00Z")
        self.assertIn(first, card["input"]["paragraphs"])
        self.assertLess(len("".join(card["input"]["paragraphs"])), 500)
        one, two = card["claim_checks"][:2]
        self.assertEqual(one["input_span"]["quote"], first)
        self.assertEqual(one["verdict"], "UNVERIFIABLE")
        self.assertEqual(one["evidence_spans"], [])
        self.assertEqual({row["event_id"] for row in one["matched_sources"]}, {"old", "filing"})
        self.assertEqual(
            [{k: row[k] for k in ("event_id", "title", "source_name", "url")} for row in two["matched_sources"]],
            [{"event_id": "wind", "title": "제주 해상풍력 사업",
              "source_name": "매체wind", "url": "https://example.com/wind"}],
        )
        self.assertIn("제주", two["nuance_summary"])
        self.assertNotIn(second, two["hidden_premise"])
        self.assertEqual(two["omissions"], [])

    def test_original_chunk_proof_and_no_padding(self):
        claim = "소나무 에너지 발전소가 전력을 생산했다."
        self.add("earlier", "발전소 운영 공시", f"{claim} 운영 기간은 한 달이다.", source="dart", indexed=True)
        card = analyze_article(text=f"{claim} 생산량은 조사 중이다.", service=self.service)
        self.assertEqual(len(card["related_reading"]["vault_related"]), 1)
        check, other = card["claim_checks"]
        self.assertEqual(check["verdict"], "VERIFIED")
        self.assertEqual(check["evidence_spans"][0]["provenance"]["issue_tracker_id"], "test:issue")
        self.assertEqual(len(check["evidence_spans"]), 1)
        self.assertEqual(other["matched_sources"], [])

    def test_headlines_require_subject_and_scope_even_when_bodies_share_words(self):
        self.add("bank", "한국은행 세종 이전 논의", "세종시 이전에 노조가 반발했다.")
        self.add("rates", "한국은행 금리 결정", "지방 이전 이후 정부의 대응을 중심으로 연구했다.")
        self.add("scope", "다른 기관 지방이전 입법 대응", "한은 등 여러 기관을 언급했다.")
        self.add("now", "한은, 지방이전 대응 TF 가동", "한국은행은 정부의 이전 계획에 대응할 TF를 구성했다.", day=3)
        result = analyze_article(event_id="now", service=self.service)
        self.assertEqual([r["event_id"] for r in result["related_reading"]["vault_related"]], ["bank"])
        check = result["claim_checks"][0]
        self.assertEqual([r["event_id"] for r in check["matched_sources"]], ["bank"])
        self.assertNotIn("한국은행 세종 이전 논의", check["nuance_summary"])

    def test_mixed_script_particles_and_generic_research_terms(self):
        self.add("model", "오픈AI의 내부 모델 성능", "모델 평가는 따로 진행됐다.")
        self.add("noise", "토지 자산에 관한 연구", "개발 목적과 연구 결과를 공개했다.")
        body = "오픈AI가 내부 모델 7종의 성능 평가 결과를 공개했다. 개발 목적에 관한 연구도 언급했다."
        result = analyze_article(text=body, service=self.service)
        self.assertEqual([r["event_id"] for r in result["related_reading"]["vault_related"]], ["model"])
        first, second = result["claim_checks"]
        self.assertIn("7종", first["nuance_summary"])
        self.assertEqual(second["matched_sources"], [])

    def test_forecast_label_alone_is_not_a_shared_sector(self):
        self.add("outlook", "반도체 호황과 디스플레이 시장", "성장률 전망을 발표했다.")
        self.add("housing", "아파트 공급 내년 전망 흐림", "내년 전망은 흐림으로 나타났다.")
        self.add("now", "산업 기상도, 반도체만 맑음…철강은 흐림", "반도체는 맑음으로 예보됐다.", day=3)
        result = analyze_article(event_id="now", service=self.service)
        self.assertEqual([r["event_id"] for r in result["related_reading"]["vault_related"]], ["outlook"])

    def test_each_collected_claim_has_a_single_line_highlight_including_last(self):
        lines = ["공공기관 노동조합이 한자리에 모여 의견을 나눈다.",
                 "주최 측은 직원과 가족 등 5천명 이상이 참석할 것으로 예상했다.",
                 "조합은 다음 주에 협의회를 열어 대책을 논의한다."]
        body = "부제목과 기사 분류\n추가 머리말\n" + "\n".join(lines)
        self.add("meeting", "공공기관 공동 회의", body, indexed=True)
        card = analyze_article(event_id="meeting", service=self.service)
        self.assertEqual(card["input"]["paragraphs"], lines)
        self.assertEqual(len(card["claim_checks"]), 3)
        for row, line in zip(card["claim_checks"], lines):
            span = row["input_span"]
            validate_provenance(span["provenance"], body)
            self.assertEqual(span["quote"], line)
        summary = card["claim_checks"][1]["nuance_summary"]
        self.assertIn("5천명 이상", summary)
        self.assertNotIn("통계", summary)

    def test_large_counts_are_not_currency(self):
        card = analyze_article(text="항목 1조8000억개에 대한 평가에서 56.8점을 기록했다.")
        summary = card["claim_checks"][0]["nuance_summary"]
        self.assertIn("1조8000억개", summary)
        self.assertIn("56.8점", summary)
        self.assertNotIn("금액", summary)

    def test_live_exa_uses_current_public_title_not_private_content(self):
        self.add("old", "한빛반도체 평택 공장", "평택 공장의 부지가 정해졌다.")
        self.add("now", "한빛반도체 평택 공장 증설", "비공개 본문만의 표현이다.", day=4)
        self.add("unsafe", "비밀번호: 비공개", "본문을 검색하지 않는다.")
        with patch("mangroo.engine.article_analyzer.os.environ", {"EXA_API_KEY": "test"}), \
             patch("mangroo.engine.article_analyzer.search_wikipedia_live", return_value=[]), \
             patch("mangroo.collectors.http_gate.post_json", return_value=SimpleNamespace(error=None, text="{}")) as post:
            result = analyze_article(event_id="now", live=True, service=self.service)
            self.assertEqual(result["related_reading"]["exa_status"], "invalid_response")
            queries = [c.args[1]["query"] for c in post.call_args_list]
            self.assertEqual(len(queries), 2)
            self.assertTrue(any("한계 반론" in q for q in queries))
            self.assertTrue(all("비공개 본문" not in q for q in queries))
            analyze_article(event_id="unsafe", live=True, service=self.service)
            self.assertEqual(post.call_count, 2)

    def test_enrichment_is_live_only_before_save_and_survives_cache(self):
        class Store:
            saved = None

            def get_for_analysis(self, digest, *, live):
                return self.saved if live else None

            def save(self, card):
                self.saved = dict(card)
                return self.saved

        store = Store()
        calls = []

        def enrich(card):
            calls.append(card["input"]["live"])
            card["model_status"] = {"state": "ready"}

        text = "계획을 아직 확정하지 않았다."
        analyze_article(text=text, enrich=enrich)
        with patch.dict("os.environ", {}, clear=True), \
             patch("mangroo.engine.article_analyzer.search_wikipedia_live", return_value=[]):
            first = analyze_article(text=text, live=True, store=store, enrich=enrich)
            second = analyze_article(text=text, live=True, store=store, enrich=enrich)
        self.assertEqual(calls, [True])
        self.assertEqual(first["model_status"], {"state": "ready"})
        self.assertEqual(second["model_status"], first["model_status"])
        self.assertTrue(second["cached"])
