import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from datetime import date
from v2.backend import alternatives, api, backfill, financial, hydrate, media, research, synthesize, vectors, viz


class TestNews(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.enterContext(patch.object(synthesize, "RUNTIME", Path(work.name)))
        self.client = TestClient(api.app)

    def test_context(self):
        context = "기상 맑음 기상도 청신호 적신호 흐림 껑충 제자리 11개 10대 반도체 철강"
        self.assertEqual(research.entities(context), ["반도체", "철강"])
        self.assertFalse(research.related("반도체", "대기의 날씨와 강수량", context))
        self.assertTrue(research.related("반도체", "전기 전도성이 있는 소자", context))

    def test_count(self):
        for t in ("11개 업종", "10대 산업"):
            self.assertEqual(synthesize.classify(t), "noise")
        self.assertEqual(synthesize.classify("11개 업종 중 반도체만 맑음으로 예보했다"), "forecast")
        self.assertEqual(synthesize.classify("성능 평가 6위"), "benchmark")

    def test_domain(self):
        self.assertEqual(hydrate.domain("https://m.www.yna.co.kr/x"), "yna.co.kr")
        self.assertEqual(hydrate.tier("https://www.yna.co.kr/x"), "T3")
        self.assertEqual(hydrate.tier("https://opendart.fss.or.kr/"), "T1")
        self.assertEqual(hydrate.tier("https://huggingface.co/"), "T2")

    def test_system_trust_only_for_missing_macos_defaults(self):
        with patch.object(hydrate.sys, "platform", "darwin"), patch.dict(hydrate.os.environ, {}, clear=True), \
                patch.object(hydrate.ssl, "get_default_verify_paths", return_value=Mock(cafile=None, capath=None)) as paths, \
                patch.object(Path, "is_file", return_value=True):
            self.assertEqual(hydrate._system_roots(), "/etc/ssl/cert.pem")
            for key in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
                with patch.dict(hydrate.os.environ, {key:"custom"}):
                    self.assertIsNone(hydrate._system_roots())
            paths.return_value.cafile = "configured"
            self.assertIsNone(hydrate._system_roots())

    def test_blocked(self):
        with patch("socket.getaddrinfo") as lookup:
            text = self.client.post("/api/v2/analyze/stream", json={"input":"https://n.news.naver.com/a"}).text
            self.assertIn("naver_paste_guide", text)
            self.assertRaises(hydrate.Rejected, hydrate.hydrate, "https://namu.wiki./a")
            lookup.assert_not_called()
            lookup.return_value = [(0,0,0,"",("127.0.0.1",80))]
            self.assertRaises(hydrate.Rejected, hydrate.hydrate, "https://example.com")

    def test_backoff(self):
        ok = Mock(status_code=200)
        ok.json.return_value = {"candidates":[{"content":{"parts":[{"text":"ok"}]}}]}
        with patch.dict(hydrate.KEYS, GEMINI_API_KEY="test"), patch("time.sleep") as wait, \
                patch("requests.post", side_effect=[Mock(status_code=503),ok]):
            self.assertEqual(synthesize.gemini("test"), "ok")
            wait.assert_called_once_with(1)
        with synthesize.db() as conn:
            self.assertEqual(conn.execute("SELECT calls FROM usage").fetchone()[0], 2)

    def test_no_independent_source(self):
        text = "성능 평가 6위"
        article = hydrate.hydrate(text)
        claim = synthesize.checked_claim(dict(text=text, verdict="사실", evidence_indices=[1,4], quotes=[text,text]), [article])
        self.assertEqual(claim["verdict"], "불확실")
        self.assertFalse(claim["evidence_indices"])

    def test_collection_rejects_unusable_archive_rows(self):
        item = dict(title="기사",text="수출은 12% 증가했다.",publishedDate="2026-12-01")
        rows = [dict(item,url="https://example.org/news"),
                dict(item,url="https://example.org/future",publishedDate="2026-12-31"),
                dict(item,url="https://example.org/nodate",publishedDate=""),
                dict(item,url="https://example.org/headline",text="기사"),
                dict(item,url="https://mirror.example.org/copy")]
        response = Mock()
        response.json.return_value = {"results":rows}
        with patch.dict(hydrate.KEYS,EXA_API_KEY="test"), patch("requests.post",return_value=response):
            found,gaps = backfill.collect_articles([],date(2026,12,29))
        self.assertFalse(gaps)
        self.assertEqual([r["url"] for r in found],["https://example.org/news"])

    def test_local_sources_reach_synthesis_but_not_verdict(self):
        article = hydrate.source("https://first.org/x","분기 동향","반도체 수출은 12% 증가했다.","2026-12-01")
        stored = hydrate.source("https://other.org/s","시장 통계","반도체 수출 증가율은 12%다.","2026-11-30","cross")
        similar = hydrate.source("https://third.org/s","거래 현황","반도체 수출 규모가 12% 늘었다.","2026-11-28")
        with synthesize.db() as conn:
            backfill.corpus(conn)
            backfill.remember(conn,stored,"시장","")
            backfill.remember(conn,dict(stored,url="https://future.org/x",published_at="2026-12-02"),"시장","")
            for key,value in (("similar",similar["url"]),("pasted","비공개 입력")):
                conn.execute("INSERT INTO v2_1 VALUES(?,?,0)",(key,json.dumps(dict(input=value,article=similar))))
        hits = dict(status="ready",related=[dict(id="similar"),dict(id="pasted")])
        with patch.object(api,"hydrate",return_value=dict(article,via="test")), \
                patch.object(api,"related_articles",return_value=hits) as knn, \
                patch.object(research,"wiki",return_value=[]), patch.object(research,"exa",return_value=[]), \
                patch.object(research,"dart",return_value=[]),patch.dict(alternatives.JOBS,clear=True), \
                patch.object(synthesize,"generate",side_effect=RuntimeError("offline")) as model:
            data = json.loads(list(api.stream("분기 동향"))[-1].split("data: ")[1])
        knn.assert_called_once()
        self.assertEqual({r["url"] for r in data["sources"]},{article["url"],stored["url"],similar["url"]})
        for row in (stored,similar):
            self.assertIn(row["text"],model.call_args.args[0])
        claim = data["claims"][0]
        self.assertEqual(claim["verdict"],"불확실")
        self.assertFalse(claim["evidence_indices"])
        self.assertEqual([r["role"] for r in claim["citations"]],["original","comparison"])
        self.assertFalse(any(r["claim_refs"] for r in data["viz"]["source_audit"]["rows"][1:]))
        self.assertIn("독립 검증 아님",data["story"]["story_beats"][1]["body"])

    def test_wrong_quote_and_unrelated_brief_never_become_proof(self):
        article = hydrate.source("https://first.org/x","수출","반도체 수출은 12% 증가했다.")
        row = hydrate.source("https://other.org/y","경제","연락처 1234. 철강 수요가 12% 증가했다.","","cross")
        for quote in ("철강 수요가 12% 증가했다.","반도체 수출은 12% 늘었다.",123):
            claim = synthesize.checked_claim(dict(text=article["text"],verdict="사실",evidence_indices=[2],quotes=[quote]),[article,row])
            self.assertEqual([c["role"] for c in claim["citations"]],["original"])
            self.assertEqual(claim["verdict"],"불확실")
        draft = dict(action_deck=dict(one_paragraph_brief="연락처 1234 [2]"),summary=dict(easy=["연락처 1234 [2]"]))
        with patch.object(synthesize,"generate",return_value=iter([json.dumps(draft)])):
            with self.assertRaises(StopIteration) as response:
                next(synthesize.synthesize([article,row]))
        data = response.exception.value
        self.assertNotIn("1234",str(data["summary"]))
        self.assertNotIn("[2]",data["decision"]["action_deck"]["one_paragraph_brief"])
        self.assertNotIn("[2]",data["story"]["story_beats"][1]["body"])

    def test_unavailable_samples_use_v2_public_articles(self):
        saved = json.loads((Path(__file__).parents[2]/"web/public/snapshot_v2.json").read_text())["analyses"]
        by_url = {s["article"]["url"]: s["article"] for s in saved}
        with patch.object(hydrate, "_extract", side_effect=OSError):
            for url in hydrate.SAMPLES:
                article = hydrate.hydrate(url)
                self.assertEqual(article, dict(by_url[url], via="저장 발췌"))
                self.assertNotEqual(article["text"], article["title"])
            with self.assertRaises(hydrate.Rejected):
                hydrate.hydrate("https://example.org/nonsample")

    def test_real_article_excerpts_roundtrip_offline(self):
        samples = json.loads((Path(__file__).parents[2]/"web/public/snapshot_v2.json").read_text())["analyses"]
        with synthesize.db() as conn:
            backfill.corpus(conn)
            for sample in samples:
                for row in sample["sources"][1:]:
                    if row["kind"] in ("cross","opposition"):
                        backfill.remember(conn,dict(row,kind="cross"),"sample","")
        for sample in samples:
            article = sample["article"]
            with self.subTest(domain=article["domain"]),patch.object(synthesize,"generate",side_effect=RuntimeError("offline")):
                hits = alternatives.history(article,alternatives.excluded(article))
                sources = research.deduplicate([article,*hits])[0]
                with self.assertRaises(StopIteration) as response:
                    next(synthesize.synthesize(sources))
                data = response.exception.value
                brief = data["decision"]["action_deck"]["one_paragraph_brief"]
                self.assertEqual(brief,data["story"]["story_beats"][1]["body"])
                self.assertNotIn("사업자등록번호",brief)
                refs = [ref for c in data["claims"] for ref in c["citations"]]
                self.assertTrue(any(ref["role"]=="comparison" for ref in refs))
                self.assertFalse(any(c["evidence_indices"] for c in data["claims"]))
                for ref in refs:
                    row = sources[ref["source_index"]-1]
                    self.assertEqual(row["url"],ref["url"])
                    self.assertEqual(row[ref["field"]][ref["start"]:ref["end"]],ref["quote"])
                    self.assertIn(ref["quote"],brief)

    def test_cached_current_visuals_without_citations(self):
        sentence = "반도체 수출이 지난해보다 20% 증가했다."
        article = hydrate.source("https://example.org/news", "반도체 수출 증가", sentence)
        data = dict(id="uncited", input=article["url"], article=article, sources=[article],
                    summary={"easy":[sentence+" [1]"]}, trace=[], counter_perspective=None, wiki_cards=[],
                    claims=[dict(text=sentence, category="primary", verdict="사실", evidence_indices=[1], nuance=[])],
                    viz={"source_audit":{}}, viz_version=api.VIZ_VERSION, story_version=api.STORY_VERSION,
                    decision={"action_deck":{"one_paragraph_brief":"근거 없는 이전 요약"}})
        with synthesize.db() as conn:
            conn.execute("INSERT INTO v2_1 VALUES(?,?,?)", ("uncited",json.dumps(data),0))
        result = api.cached("uncited")
        claim = result["claims"][0]
        self.assertEqual(claim.get("citations"), [dict(source_index=1, url=article["url"], field="text",
                                                       start=0, end=len(sentence), quote=sentence, role="original")])
        self.assertEqual(claim["verdict"], "불확실")
        self.assertIn(sentence, result["decision"]["action_deck"]["one_paragraph_brief"])
        self.assertEqual(api.cached("uncited"), result)

    def test_cached_public_claim_repairs_stale_quotes_and_verdict(self):
        samples = json.loads((Path(__file__).parents[2]/"web/public/snapshot_v2.json").read_bytes())["analyses"]
        data = next(d for d in samples if any(len(c["citations"]) > 1 for c in d["claims"]))
        claim = next(c for c in data["claims"] if len(c["citations"]) > 1)
        original, other = claim["citations"]
        data.update(viz_version=api.VIZ_VERSION, story_version=api.STORY_VERSION)
        for refs in ([], [dict(original,start=original["start"]+1)], [original,dict(other,role="filing")]):
            with self.subTest(refs=len(refs)):
                claim.update(citations=refs,verdict="사실",evidence_indices=[other["source_index"]])
                data["decision"]["action_deck"]["one_paragraph_brief"] = "오래된 공시 판정"
                with synthesize.db() as conn:
                    conn.execute("INSERT OR REPLACE INTO v2_1 VALUES(?,?,0)",(data["id"],json.dumps(data)))
                result = api.cached(data["id"])
                repaired = next(c for c in result["claims"] if c["text"] == claim["text"])
                self.assertEqual(repaired["verdict"],"불확실")
                self.assertEqual(repaired["evidence_indices"],[])
                self.assertEqual(repaired["citations"][0],original)
                self.assertFalse(synthesize.missing_citations(result))
                self.assertNotIn("오래된 공시 판정",result["story"]["story_beats"][1]["body"])
                self.assertEqual(result["viz"]["source_audit"]["kpi"]["verified_ratio"],0)

    def test_sse_cache(self):
        with patch.object(api, "research", side_effect=lambda a,related:([a],[])) as search, patch.dict(hydrate.KEYS, GEMINI_API_KEY=None):
            for _ in range(2):
                r = self.client.post("/api/v2/analyze/stream",json={"input":"성능 평가 6위"})
                self.assertEqual([line[7:] for line in r.text.splitlines() if line.startswith("event:")],
                                 ["stage","sources","summary","analysis","done"])
            search.assert_called_once()
        self.assertEqual(len(self.client.get("/api/v2/history").json()),1)

    def test_group_title_and_block_mirror(self):
        headline = "내년 산업 기상도, 반도체만 맑음…철강·석화 4년째 흐림"
        rows = [hydrate.source("https://www.yna.co.kr/x",headline+" | 연합뉴스","원문"),
                hydrate.source("https://fnnews.com/y",headline+" - 파이낸셜뉴스","전재",kind="cross"),
                hydrate.source("https://collector.com.tr/z","다른 제목","수집",kind="cross"),
                hydrate.source("https://example.org/u","가격 하락과 철강 생산량","독립",kind="cross")]
        kept,removed,mapping = research.deduplicate(rows)
        self.assertEqual(kept,[rows[0],rows[3]])
        self.assertEqual(removed,["fnnews.com","collector.com.tr"])
        self.assertEqual(mapping,{1:1,2:1,4:2})

    def test_claims_and_visual_metadata(self):
        original = hydrate.source("https://www.yna.co.kr/a","반도체 전망 | 연합뉴스",
                                  "박초롱 기자 = 한국반도체산업협회는 수요 증가에 따른 반도체 수출 증가를 전망했다. 철강은 4년째 부진하다.","2026-12-28")
        original["author"]="박초롱"
        copy = dict(original,url="https://fnnews.com/b",domain="fnnews.com",title="반도체 전망 - 파이낸셜뉴스")
        external = hydrate.source("https://example.org/x","반도체 설비투자 증가","반도체 수출 수요가 늘었다.","2026-12-27","cross")
        claims = [dict(text=t,nuance=["동일한 비교 기준입니다.","같은 설문을 비교하세요."],
                       verdict="불확실",category="forecast",evidence_indices=[]) for t in ("반도체 수출 29% 전망","철강은 4년째 부진")]
        synthesize.distinct_claims(claims,[original])
        self.assertEqual(len({line for c in claims for line in c["nuance"]}),4)
        data = dict(sources=[original,copy,external],claims=claims,summary={"easy":["비교 [3]"]},
                    trace=[],counter_perspective=None,wiki_cards=[])
        upgraded = synthesize.upgrade_snapshot(data)
        self.assertEqual(upgraded["summary"]["easy"],["비교 [2]"])
        viz = upgraded["viz"]
        self.assertEqual(set(viz),{"warning_poster","source_audit","swimlane","relation_sankey","breakdown_pl","keyword_basket"})
        self.assertEqual(sum(b["count"] for b in viz["warning_poster"]["bands"]),2)
        self.assertEqual(viz["source_audit"]["kpi"],dict(total=3,independent=1,deduped=1,verified_ratio=0))
        self.assertEqual(viz["source_audit"]["rows"][0]["reporter_or_org"],"박초롱")
        self.assertEqual(len(viz["swimlane"]["lanes"]),4)
        self.assertEqual(sum(t["count"] for t in viz["swimlane"]["trend"]),2)
        self.assertTrue(viz["breakdown_pl"]["waterfall"])
        self.assertTrue(viz["keyword_basket"])
        self.assertTrue(viz["relation_sankey"]["links"])
        levels = {n["name"]:["요인","분야","관계자"].index(n["group"]) for n in viz["relation_sankey"]["nodes"]}
        for link in viz["relation_sankey"]["links"]:
            self.assertEqual(levels[link["target"]]-levels[link["source"]],1)
        flow = viz["relation_sankey"]
        self.assertEqual(sum(link["value"] for link in flow["links"]),2)
        self.assertEqual(flow["evidence"][0]["actor"],"한국반도체산업협회")
        self.assertEqual(flow["evidence"][0]["sector"],"반도체")
        self.assertEqual(flow["evidence"][0]["kind"],"영향 서술")
        self.assertIn(flow["evidence"][0]["excerpt"],original["text"])
        self.assertNotIn("example.org",levels)

    def test_disclosure_context_and_stale_viz(self):
        article = hydrate.source("https://yna.co.kr/a","반도체 전망","주요 업종 보고서에 따르면 한국전자는 수출 확대를 전망했다.")
        response = Mock()
        response.json.return_value = {"status":"000","list":[
            dict(corp_name=name,corp_code=str(i),report_nm="주요 사업보고서",rcept_dt="20261228",rcept_no=str(i))
            for i,name in enumerate(["피노","신보2023제15차유동화전문유한회사","한국전자"])]}
        with patch.dict(hydrate.KEYS,OPENDART_API_KEY="test"),patch("requests.get",return_value=response), \
                patch.object(financial,"registry",return_value={"한국전자":"2"}):
            rows = research.dart(article)
        self.assertEqual([r["issuer"] for r in rows],["한국전자"])
        unrelated = hydrate.source("https://dart.fss.or.kr/b","피노 임원ㆍ주요주주특정증권등소유상황보고서","피노",kind="dart")
        data = dict(id="old",input="반도체",article=article,sources=[article,unrelated,*rows],claims=[],
                    summary={"easy":["원문 [1] 관련 [3]"]},trace=["전자공시 2건"],counter_perspective=None,
                    wiki_cards=[],viz={"source_audit":{"deduped_outlets":["fnnews.com"]}})
        with synthesize.db() as conn:
            conn.execute("INSERT INTO v2_1 VALUES(?,?,?)",("old",json.dumps(data),0))
        upgraded = api.cached("old")
        self.assertEqual(upgraded["viz_version"],api.VIZ_VERSION)
        self.assertEqual(api.cached("old"),upgraded)
        self.assertEqual(api.history()[0]["input"],"반도체")
        self.assertEqual(upgraded["sources"],[article,*rows])
        self.assertEqual(upgraded["summary"]["easy"],["원문 [1] 관련 [2]"])
        self.assertEqual(upgraded["viz"]["source_audit"]["kpi"]["total"],3)
        self.assertNotIn("피노",json.dumps(upgraded,ensure_ascii=False))

    def test_distinct_forecast_bands_and_language(self):
        claims=[dict(category="forecast",verdict="불확실",evidence_indices=[],text=t,nuance=lines)
                for t,lines in [("반도체만 2년 연속 호황 전망",["반도체만의 연도별 전망을 살펴보세요."]),
                                ("내년 반도체 수출 6천700억달러 전망",["물량과 단가를 구분하세요.","출하량과 가격을 나누세요."])]]
        article=hydrate.hydrate("반도체 수출 전망")
        result=synthesize.upgrade_snapshot(dict(sources=[article],claims=claims,summary={},trace=[],counter_perspective=None,wiki_cards=[]))
        poster=result["viz"]["warning_poster"]
        self.assertEqual(poster["total_claims"],2)
        self.assertEqual([b["count"] for b in poster["claim_bands"]],[0,2,0,0])
        self.assertNotIn("반도체만의",str(result["claims"]))
        self.assertIn("확정 실적",result["claims"][1]["nuance"][0])
        self.assertIn("출하량",result["claims"][1]["nuance"][1])

    def test_storm_timeout_and_offline_fallback(self):
        rows = [hydrate.hydrate("반도체 수출 전망")]
        body = {"topic":"반도체 수출","sources":rows}
        with patch.dict(hydrate.KEYS,GEMINI_API_KEY="test"), \
                patch.object(synthesize.subprocess,"run",side_effect=subprocess.TimeoutExpired("storm",149)) as runner, \
                patch.object(synthesize,"gemini",side_effect=RuntimeError("quota")):
            first = self.client.post("/api/v2/storm",json=body)
            second = self.client.post("/api/v2/storm",json=body)
        self.assertEqual(first.status_code,200)
        self.assertEqual(first.json()["markdown"],second.json()["markdown"])
        self.assertTrue(second.json()["cached"])
        self.assertEqual(first.json()["mode"],"extractive")
        self.assertIn("[1]",first.json()["markdown"])
        self.assertTrue(145<runner.call_args.kwargs["timeout"]<150)
        self.assertEqual(runner.call_count,2)

    def test_last_call_reserved_for_fallback(self):
        with patch.object(synthesize,"DAILY_LLM_CALL_CAP",2):
            synthesize.reserve(hold="report")
            synthesize.reserve()
            self.assertRaises(RuntimeError,synthesize.reserve)
            synthesize.reserve(redeem="report")
            self.assertRaises(RuntimeError,synthesize.reserve)
            with synthesize.db() as conn:
                self.assertEqual(conn.execute("SELECT calls FROM usage").fetchone()[0],2)
                self.assertEqual(conn.execute("SELECT count(*) FROM fallback_slots").fetchone()[0],0)

    def test_grouped_report_citations(self):
        rows = [hydrate.hydrate("첫째"),hydrate.hydrate("둘째")]
        intro = "\n".join(synthesize.PERSONAS)
        for citation,mode in [("[1, 2] [99](https://example.org)","multi_perspective_gemini"),
                              ("[1] [2, 3]","extractive"),("[0, 2]","extractive")]:
            with patch.object(synthesize,"gemini",return_value=intro+"\n"+citation):
                self.assertEqual(synthesize.perspective_report("주제",rows,"slot")["mode"],mode)

    def test_sector_and_investment_spelling(self):
        article = hydrate.hydrate("한국반도체산업협회는 설비 투자를 전망했다. 한국자동차모빌리티산업협회는 설비투자를 발표했다.")
        data = api.visualize(dict(sources=[article],claims=[],wiki_cards=[]),[])
        evidence = data["relation_sankey"]["evidence"]
        self.assertEqual([e["sector"] for e in evidence],["반도체","자동차"])
        self.assertEqual({e["cause"] for e in evidence},{"설비투자"})

    def test_timeout_multiple_perspectives_and_concurrent_storage(self):
        rows = [hydrate.hydrate("기사 내용")]
        markdown = "\n".join(f"## {p}\n기사 내용 [1]" for p in synthesize.PERSONAS)
        with synthesize.db():
            pass
        with patch.dict(hydrate.KEYS,GEMINI_API_KEY="test"),patch.object(synthesize,"bounded_storm",side_effect=subprocess.TimeoutExpired("storm",149)), \
                patch.object(synthesize,"gemini",return_value=markdown), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _:synthesize.report("기사",rows),range(2)))
        self.assertEqual(results[0],results[1])
        self.assertEqual(results[0]["mode"],"multi_perspective_gemini")
        with synthesize.db() as conn:
            persisted = conn.execute("SELECT result FROM reports").fetchall()
        self.assertEqual([json.loads(row[0]) for row in persisted],results[:1])

    def test_storm_error_does_not_generate_interviews(self):
        rows=[hydrate.hydrate("기사 내용")]
        with patch.dict(hydrate.KEYS,GEMINI_API_KEY="test"),patch.object(synthesize,"bounded_storm",side_effect=RuntimeError()), \
                patch.object(synthesize,"perspective_report") as fallback:
            result=synthesize.report("기사",rows)
        fallback.assert_not_called()
        self.assertEqual(result["mode"],"extractive")
        self.assertFalse(result.get("conversation_log"))

    def test_quota_reuses_prior_report_after_metadata_refresh(self):
        original=hydrate.source("https://www.yna.co.kr/view/x","제목","원문")
        cached=dict(mode="multi_perspective_gemini",topic="제목",markdown="원문 [1]",sources=[original],personas=[])
        with synthesize.db() as conn:
            conn.execute("INSERT INTO reports VALUES(?,?)",("prior",json.dumps(cached)))
            conn.execute("INSERT INTO usage VALUES(?,40)",(synthesize.budget_day(),))
        with patch.dict(hydrate.KEYS,GEMINI_API_KEY="test"), patch.object(synthesize,"bounded_storm") as runner:
            result=synthesize.report("제목",[dict(original,author="작성자")])
            self.assertEqual(result["markdown"],cached["markdown"])
            self.assertTrue(result["cached"])
            self.assertNotIn("conversation_log",result)
            runner.assert_not_called()

    def test_storm_per_call_budget_and_downgrade(self):
        provider=Mock()
        failed=RuntimeError()
        failed.status_code=503
        reply=Mock()
        reply.choices=[Mock()]
        reply.choices[0].message.content="인터뷰"
        provider.completion.side_effect=[failed,failed,reply]
        with patch("time.sleep"):
            text=synthesize.storm_completion(provider,"gemini/"+synthesize.SYNTH,"질문")
        self.assertEqual(text,"인터뷰")
        self.assertEqual(provider.completion.call_args.kwargs["model"],"gemini/"+synthesize.FAST)
        with synthesize.db() as conn:
            self.assertEqual(conn.execute("SELECT calls FROM usage").fetchone()[0],3)
        self.assertEqual(synthesize.mapped_citations("근거 [1, 2] [8]",{1:4,2:1}),"근거 [4][1] ")

    def test_metadata_and_exa_apis(self):
        doc=Mock(text="반도체 수출 "*30,date="2026-12-28",title="반도체",author="작성자",sitename="언론사",tags=["반도체"])
        with patch.object(hydrate,"_get",return_value=("https://example.org/news",b"html")), \
                patch.object(media.trafilatura,"bare_extraction",return_value=doc) as extract:
            article=hydrate._extract("https://example.org/news",10)
        extract.assert_called_once()
        self.assertTrue(extract.call_args.kwargs["include_tables"])
        self.assertTrue(extract.call_args.kwargs["with_metadata"])
        self.assertTrue(extract.call_args.kwargs["favor_precision"])
        self.assertTrue(extract.call_args.kwargs["deduplicate"])
        self.assertEqual(article["author"],"작성자")
        self.assertEqual(article["tags"],["반도체"])
        mocked=Mock()
        mocked.json.return_value={"results":[{"title":"보도","url":"https://other.org/x","highlights":["발췌"]}]}
        with patch.dict(hydrate.KEYS,EXA_API_KEY="test"),patch("requests.post",return_value=mocked) as call:
            for similar in [True,False]:
                rows=research.exa(article,similar=similar)
                self.assertEqual(rows[0]["text"],"발췌")
                self.assertTrue(call.call_args.args[0].endswith("findSimilar" if similar else "search"))
                self.assertEqual(call.call_args.kwargs["json"]["contents"]["highlights"]["numSentences"],3)

    def test_dart_fiscal_actuals_only(self):
        text="삼성전자 2026년 3분기 연결 매출액 100억원"
        article=hydrate.hydrate(text)
        data=dict(fs_div="CFS",sj_div="IS",corp_code="00126380",account_nm="매출액",currency="KRW",
                  thstrm_dt="2026.07.01 ~ 2026.09.30",frmtrm_dt="2025.07.01 ~ 2025.09.30",
                  thstrm_amount="10,000,000,000",frmtrm_amount="8,000,000,000",rcept_no="20261111000001")
        report=financial.financial_row([data],"삼성전자","00126380",2026,9,{})
        self.assertEqual(financial.actuals(text,[article,report]),2)
        for a,b in [("100","101"),("억원","원"),("삼성전자","한국전자"),("2026","2025"),("매출액","영업이익")]:
            self.assertIsNone(financial.actuals(text.replace(a,b),[article,report]))
        self.assertEqual(financial.profit_loss(report,2)["tree"][0]["delta_note"],"+2,000,000,000")

    def test_interim_income_period_and_verification(self):
        raw=dict(fs_div="CFS",sj_div="IS",corp_code="00126380",account_nm="매출액",currency="KRW",
                 thstrm_nm="제 58 기3분기",frmtrm_nm="제 57 기3분기",
                 thstrm_dt="2026.01.01 ~ 2026.09.30",frmtrm_dt="2025.01.01 ~ 2025.09.30",
                 thstrm_amount="195,253,209,000,000",frmtrm_amount="86,061,747,000,000",
                 thstrm_add_amount="500,626,123,000,000",frmtrm_add_amount="239,768,567,000,000",rcept_no="1")
        def row(data,month=9):
            return financial.financial_row([data],"삼성전자","00126380",2026,month,{})
        report=row(raw)
        self.assertEqual(report["financials"][0]["raw"],raw)
        self.assertNotIn("2026.01.01",report["text"])
        self.assertEqual(financial.profit_loss(report,2)["period"],"2026년 3분기")
        text="삼성전자 2026년 3분기 연결 매출액은 195,253,209,000,000원이다."
        sources=[hydrate.hydrate(text),report]
        claim=synthesize.checked_claim(dict(text=text),sources)
        synthesize.distinct_claims([claim],sources)
        self.assertEqual(claim["verdict"],"사실")
        self.assertEqual(claim["citations"][1]["role"],"filing")
        self.assertIn(claim["citations"][1]["quote"],report["text"])
        self.assertIn("공시 수치 일치 [2]",synthesize.claim_line(claim))
        self.assertIn("195,253,209,000,000원",claim["nuance"][0])
        self.assertIn("2025년 3분기",claim["nuance"][1])
        self.assertIn("109,191,462,000,000원 증가",claim["nuance"][1])
        self.assertTrue(all("[2]" in line for line in claim["nuance"]))
        for invalid in (text.replace(raw["thstrm_amount"],raw["thstrm_add_amount"]),
                        text.replace("3분기","3분기 누적"), text.replace("3분기","2분기와 3분기"),
                        text.replace("매출액은","매출액과 영업이익은")):
            self.assertIsNone(financial.actuals(invalid,sources))
        split=text.replace("이다.","이며 영업이익은 10억원이다.")
        partial=synthesize.checked_claim(dict(text=text.split("이다.")[0]),[hydrate.hydrate(split),report])
        self.assertEqual(partial["verdict"],"불확실")
        self.assertIsNone(row(dict(raw,frmtrm_nm="제 57 기1분기")))
        half=row(dict(raw,thstrm_nm="제 58 기 반기",frmtrm_nm="제 57 기 반기",
                      thstrm_dt="2026.01.01 ~ 2026.06.30",frmtrm_dt="2025.01.01 ~ 2025.06.30"),6)
        self.assertEqual(half["period"],"2분기")
        self.assertIsNone(financial.actuals(text.replace("3분기","반기"),[half]))
        self.assertEqual(financial.actuals(text.replace("3분기","2분기"),[half]),1)

    def test_financial_cache_only(self):
        with synthesize.db() as conn:
            for key,source in (("old",{"financials":[{}]}),("other",{})):
                conn.execute("INSERT INTO v2_1 VALUES(?,?,?)",(key,json.dumps({"sources":[source]}),0))
        self.assertIsNone(api.cached("old"))
        self.assertIsNotNone(api.cached("other"))

    def test_stream_fragments_and_followup(self):
        with patch.object(api,"research",side_effect=lambda a,related:([a],[])), \
                patch.object(synthesize,"generate",return_value=iter(['{"summary":{"easy":["원','문 [1]"]}}'])) as generate:
            result=self.client.post("/api/v2/analyze/stream",json={"input":"원문"})
        generate.assert_called_once()
        parts=[json.loads(s[6:]) for s in result.text.splitlines() if s.startswith("data: ")]
        self.assertEqual("".join(p.get("token","") for p in parts),"원문 [1]")
        with patch.object(synthesize,"generate",return_value=iter(["후속 [1]"])) as answer:
            response=self.client.post("/api/v2/followup/stream",json={"id":parts[-1]["id"],"question":"더보기",
                                    "history":[{"question":"이전 질문","answer":"이전 답변 [1]"}]})
        self.assertIn("이전 답변",answer.call_args.args[0])
        self.assertIn("후속 [1]",response.text)

    def test_quarterly_balance_and_incremental_filings(self):
        filing = hydrate.source(financial.FILING+"123","공시","공시","2026-10-01","dart")
        with synthesize.db() as conn:
            backfill.corpus(conn)
            backfill.store_filings(conn,[(filing,"발행사")],[],"")
            existing,_,_ = backfill.incremental(conn,date(2026,12,29),"")
        self.assertIn(filing["url"],existing)
        rows=[]
        for quarter,day in ((1,15),(4,20),(7,10),(10,5)):
            for index in range(20):
                rows.append(dict(url=f"https://example.org/{quarter}/{index}",title=f"제목 {quarter}-{index}",text="본문",
                                 published_at=date(2026,quarter,day).isoformat(),domain="example.org",kind="cross",topic="산업"))
        selected=backfill.balance(rows)
        self.assertEqual(len(selected),80)
        self.assertEqual({row["published_at"][5:7] for row in selected},{"01","04","07","10"})
        old=dict(rows[-1],url="https://example.org/old",published_at="2025-12-31")
        self.assertEqual(backfill.quarters(date(2026,1,2)),[date(2025,4,1),date(2025,7,1),date(2025,10,1),date(2026,1,1)])
        allowed={day.isoformat() for day in backfill.quarters(date(2026,12,29))}
        filtered=backfill.balance([row for row in rows+[old] if backfill.window_for(date.fromisoformat(row["published_at"]))[0] in allowed])
        self.assertTrue(all(row["published_at"][:4]=="2026" for row in filtered))
        calls=[]
        def fake_request(endpoint,_end,**params):
            calls.append((endpoint,params["pblntf_ty"] if endpoint=="list" else params["bsns_year"]))
            return []
        with patch.object(backfill,"dart_request",fake_request):
            backfill.collect_filings({"삼성전자":"00126380"},date(2026,7,3),date(2026,12,29),set())
        self.assertIn(("list","B"),calls)
        self.assertNotIn(("fnlttSinglAcnt",2026),calls)

    def test_sector_comparators_are_not_evidence(self):
        article=hydrate.hydrate("대한상공회의소는 반도체 업황을 전망했다.")
        with patch.object(alternatives,"db") as database:
            database.return_value.__enter__.return_value.execute.return_value.fetchall.return_value=[(2025,"매출액",1,"https://dart.fss.or.kr/x")]
            rows=alternatives.sector_context(article)
        self.assertEqual([row["issuer"] for row in rows],["삼성전자","SK하이닉스"])
        self.assertTrue(all(row["role"]=="sector_comparator" for row in rows))

    def test_backfill_repeat_is_bounded(self):
        work=Path(self.client.base_url and tempfile.mkdtemp())
        self.enterContext(patch.object(backfill,"RUNTIME",work))
        self.enterContext(patch.object(synthesize,"RUNTIME",work))
        hit=dict(url="https://example.org/hn",title="AI",story_text="본문",created_at="2026-12-01")
        response=Mock(status_code=200)
        response.json.return_value={"hits":[hit]*300}
        response.raise_for_status.return_value=None
        self.enterContext(patch.object(backfill.requests,"get",return_value=response))
        self.enterContext(patch.object(backfill,"collect_filings",return_value=([],[],[])))
        article=dict(url="https://example.org/exa",title="testphrase",text="testphrase",published_at="2026-02-01",
                     domain="example.org",kind="cross",topic="산업")
        self.enterContext(patch.object(backfill,"collect_articles",return_value=([article],[])))
        self.enterContext(patch.object(backfill,"registry",return_value={}))
        for _ in range(2):
            backfill.main()
        with synthesize.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(DISTINCT url) FROM historical_corpus WHERE channel='hn'").fetchone()[0],1)
            self.assertEqual(conn.execute("""SELECT COUNT(*) FROM corpus_archive_fts f JOIN corpus_archive c ON c.rowid=f.rowid
                                             WHERE corpus_archive_fts MATCH 'testphrase'""").fetchone()[0],1)

    def test_footer_does_not_match_issuer(self):
        self.assertEqual(alternatives.local_filings("실적이다. 제보는 카카오톡 okjebo <저작권"),[])

    def test_annual_chart_uses_three_years(self):
        years=[dict(year=year,currency="KRW",url=f"https://dart.fss.or.kr/{year}",매출액=year,영업이익=1,당기순이익=1) for year in (2025,2024,2023)]
        data=dict(sources=[hydrate.hydrate("기사")],claims=[],wiki_cards=[],financial_context=[dict(issuer="삼성전자",years=years)])
        chart=api.visualize(data,[])["breakdown_pl"]["annual"][0]
        self.assertEqual([(row["name"],row["kind"],row["delta"]) for row in chart["waterfall"]],
                         [(str(year),metric,year if metric=="매출액" else 1) for metric in ("매출액","영업이익","당기순이익") for year in (2023,2024,2025)])
        self.assertEqual(chart["tree"][0]["children"][0]["amount"],2023)
        pack = synthesize.decision_pack({}, data["sources"][0], data["sources"], data["financial_context"])
        self.assertEqual(pack["annual_facts"], [])

    def test_currency_rate_and_sentence_boundaries(self):
        amount=hydrate.hydrate("시장은 5,200억달러와 29% 성장을 전망했다.")
        money=synthesize.decision_pack({},amount,[amount,hydrate.hydrate("비교 자료는 30%다.")],[])
        self.assertEqual(money["what_if"]["baseline"],520_000_000_000)
        self.assertEqual(money["what_if"]["base"],"670,800,000,000달러")
        self.assertLess(money["what_if"]["down"],money["what_if"]["base"])
        self.assertLess(money["what_if"]["base"],money["what_if"]["up"])
        self.assertEqual(money["what_if"]["down"],"592,800,000,000달러")
        self.assertEqual(money["what_if"]["up"],"748,800,000,000달러")
        rate=hydrate.hydrate("기준금리는 2.5%다.")
        percent=synthesize.decision_pack({},rate,[rate],[])
        self.assertIn("기준금리는 2.5%다",percent["action_deck"]["one_paragraph_brief"])
        plain=hydrate.hydrate("정부는 계획을 발표했다.")
        other=hydrate.hydrate("비교 기관은 별도 수치를 제시했다.")
        text=synthesize.decision_pack({},plain,[plain,other],[])["action_deck"]["one_paragraph_brief"]
        self.assertIn("정부는 계획을 발표했다. [1]",text)
        self.assertIn("비교 기관은 별도 수치를 제시했다. [2]",text)
        kept=synthesize.decision_pack({},hydrate.hydrate("출하는 12% 성장했다."),[],[])
        self.assertEqual(kept["what_if"]["base"],"12.0%")
        synthesize.decision_pack(dict(pre_mortem=None),hydrate.hydrate("본문"),[],[])

    def test_percent_assumption_has_no_invented_baseline(self):
        result=synthesize.decision_pack({},hydrate.hydrate("금리는 2.5%다."),[],[])
        self.assertEqual(result["what_if"]["unit"],"%p")
        self.assertNotIn("baseline",result["what_if"])

    def test_malformed_decision_draft_uses_content_sentence(self):
        article=hydrate.hydrate("기관 바로가기\n반도체 출하는 12% 증가했다.")
        draft=dict(pre_mortem=[dict(scenario="",trigger_signal="",affected_party="")]*3,
                   action_deck=dict(sharp_questions=["같은 질문"]*3,one_paragraph_brief="",verify_checklist=["같은 점검"]*3),
                   what_if=dict(assumption="",base="",down="",up=""))
        result=synthesize.decision_pack(draft,article,[article],[])
        brief=result["action_deck"]["one_paragraph_brief"]
        self.assertIn("12%",brief)
        self.assertNotIn("바로가기",brief)
        self.assertEqual(result["what_if"]["base"],"12.0%")
        self.assertEqual(result["what_if"]["down"],"-3.0%")
        self.assertEqual(result["what_if"]["up"],"27.0%")
        self.assertIn("시뮬레이션",result["what_if"]["assumption"])

    def test_decision_pack_distinguishes_projection(self):
        article=hydrate.hydrate("시장은 5,200억달러와 29% 성장 전망을 제시했다.")
        result=synthesize.decision_pack({},article,[article],[])
        self.assertEqual(result["label"], "")
        self.assertEqual(len(result["pre_mortem"]),3)
        self.assertNotIn("5200",json.dumps(result["annual_facts"]))

    def test_vector_knn_uses_stored_article(self):
        with synthesize.db() as conn:
            conn.execute("INSERT INTO v2_1 VALUES(?,?,?)",("a",json.dumps(dict(article={"title":"첫째"},input="기사")),1))
            vectors.knn(conn,"a",[1.,0.]+[0.]*382)
            hits=vectors.knn(conn,"b",[.99,.01]+[0.]*382)
            self.assertEqual(hits[0]["id"],"a")

    def test_media_keeps_real_article_photos_only(self):
        html = """<html><head>
        <meta property="og:image" content="https://img4.yna.co.kr/photo/a.jpg">
        <meta name="twitter:image" content="http://cdn.example/t.jpg">
        <meta property="og:image" content="https://cdn.example/logo.png">
        <meta name="author" content="박초롱">
        </head><body>
        <aside><figure><img src="https://img.example/side.jpg"><figcaption>옆 기사</figcaption></figure></aside>
        <figure><a href="https://www.yna.co.kr/view/AKR999"><img src="https://img.example/other.jpg"></a><figcaption>다른 기사</figcaption></figure>
        <figure><img src="https://img4.yna.co.kr/photo/a_T2.jpg" alt="작은"><figcaption>반도체 팹 [SK하이닉스 제공]</figcaption></figure>
        <figure><img src="https://img3.yna.co.kr/etc/AKR20261228061100003_chart.jpg" width="800" height="600"><figcaption>대한상의 제공</figcaption></figure>
        <img src="https://127.0.0.1/x.jpg">
        <table><caption>업종</caption><tr><th>업종</th><th>전망</th></tr><tr><td>반도체</td><td>원문</td></tr></table>
        </body></html>"""
        photos, tables, _ = media.photos_from(html, "https://www.yna.co.kr/view/AKR20261228061100003")
        self.assertEqual([item["url"] for item in photos], [
            "https://img4.yna.co.kr/photo/a.jpg",
            "https://img3.yna.co.kr/etc/AKR20261228061100003_chart.jpg"])
        self.assertEqual(photos[0]["credit"], "반도체 팹 [SK하이닉스 제공]")
        self.assertEqual(tables[0]["rows"], [["반도체","원문"]])
        self.assertEqual(media.safe_https("https://namu.wiki/a.jpg"), "")
        self.assertEqual(media.safe_https("https://collector.com.tr/a.jpg"), "")

    def test_story_fallback_is_grounded(self):
        text = "내년 반도체 수출 6천700억달러 전망\n철강과 석유화학은 4년 연속 흐림으로 전망됐다.\n배터리와 조선, 바이오, 디스플레이는 예보됐다.\n내년 수출은 29% 증가한 6천700억달러로 전망됐다.\n자동차 수출은 2.1% 줄어든다."
        article = hydrate.source("https://www.yna.co.kr/view/AKR20261228061100003","내년 산업 기상도", text, "2026-12-28")
        story = synthesize.story_pack(None, article, [article], {})
        self.assertEqual(story["visual_type"], "sector_matrix")
        self.assertEqual([beat["step"] for beat in story["story_beats"]], ["01","02","03"])
        self.assertEqual([beat["title"] for beat in story["story_beats"]], ["한눈에 보는 판세","근거·숫자 검증","6~12개월 연혁과 파급"])
        self.assertEqual([hero["label"] for hero in story["hero_numbers"]], ["내년 수출 전망", "예상 증가율", "예상 감소율"])
        self.assertEqual(len({hero["delta_note"] for hero in story["hero_numbers"]}), 3)
        notes = [row["note"] for row in story["adaptive_data"]["sectors"]]
        self.assertGreater(len(notes), 1)
        self.assertEqual(len(notes), len(set(notes)))
        for hero in story["hero_numbers"]:
            self.assertIn(hero["value"], text)
            self.assertLessEqual(len(hero["delta_note"]), 48)
        upgraded = synthesize.upgrade_snapshot(dict(sources=[article], claims=[], summary={"easy":[]}, trace=[],
                                                    counter_perspective=None, wiki_cards=[{"term":"맑음","summary":"날씨","url":"https://ko.wikipedia.org/wiki/x","questions":[]}]))
        self.assertEqual(upgraded["story_version"], 1)
        self.assertEqual(upgraded["story_blueprint"], upgraded["story"])
        packed = synthesize.attach_story(dict(upgraded, decision={"what_if":{"assumption":"기사 금액","base":"1달러","down":"0달러","up":"2달러"}}))
        self.assertEqual(packed["story"]["what_if"]["base"], "1달러")
        self.assertEqual(packed["story_blueprint"], packed["story"])
        self.assertEqual(upgraded["wiki_cards"], [])
        self.assertNotIn("VERIFIED", json.dumps(upgraded["story"]))
        grok = "\n".join([
            "이에 따르면 그록 4.8은 56.8점을 기록했다. 기존 '그록 4.7'의 34.4점에서 무려 22.4점 상승한 것으로, 전체 순위 26위에서 6위로 올라서는 성능이다.",
            "그록 사용 비중은 지난 8월 39%에서 11월 19%로 떨어졌다.",
            "커서 이용 비중은 지난 4월 13.8%에서 11월 8.4%로 하락했으며, 같은 기간 '클로드 코드'는 15.1%에서 38%로 상승했다.",
        ])
        grok_article = hydrate.source("https://www.aitimes.com/news/articleView.html?idxno=218906", "그록 4.8", grok, "2026-12-27")
        self.assertEqual(synthesize.story_visual(grok), "delta_diff")
        pairs = {(row["before"], row["after"]) for row in synthesize.delta_rows(grok)}
        self.assertIn(("34.4점", "56.8점"), pairs)
        self.assertIn(("26위", "6위"), pairs)
        self.assertIn(("39%", "19%"), pairs)
        for row in synthesize.delta_rows(grok):
            self.assertIn(row["label"], grok)
            self.assertIn(row["before"], grok)
            self.assertIn(row["after"], grok)
        blank = synthesize.fallback_story(grok_article, [grok_article])
        blank["adaptive_data"] = dict(blank["adaptive_data"], rows=[])
        filled = synthesize.finish_story({"article": grok_article, "sources": [grok_article]}, blank)
        self.assertTrue(filled["adaptive_data"]["rows"])
        self.assertIn(("26위", "6위"), {(row["before"], row["after"]) for row in filled["adaptive_data"]["rows"]})
        self.assertNotEqual(synthesize.claim_key({"category":"forecast","text":"수출 6% 전망"}),
                            synthesize.claim_key({"category":"benchmark","text":"성능 6%"}))

    def test_swimlane_uses_dated_industry_history(self):
        article = hydrate.source("https://www.yna.co.kr/view/AKR1", "산업", "반도체 수출", "2026-12-28")
        wiki = hydrate.source("https://ko.wikipedia.org/wiki/반도체", "반도체", "위키 수정", "2026-03-02", kind="wiki")
        with synthesize.db() as conn:
            backfill.corpus(conn)
            conn.execute("INSERT INTO historical_corpus VALUES(?,?,?,?,?,?,?,?)",
                         ("https://example.org/old", "반도체 수출 전망", "반도체 산업", "2026-03-01", "example.org", "cross", "산업", "2026-03-02"))
        lane = viz.swimlane([article, wiki], today=date(2026, 12, 29))
        self.assertTrue(any(event["url"]=="https://example.org/old" for event in lane["events"]))
        self.assertTrue(any(event["url"]=="https://example.org/old" for event in lane["business"]))
        self.assertTrue(all(event["lane"]!="배경·위키" for event in lane["business"]))
        self.assertFalse(any("wikipedia.org" in event["url"] for event in lane["business"]))

    def test_dart_windows_hn_topics_and_prediction_span(self):
        self.assertEqual(backfill.TOPICS, ("AI","semiconductors"))
        self.assertEqual((alternatives.PAST_MIN_DAYS, alternatives.PAST_MAX_DAYS), (183, 548))
        calls=[]
        def fake(endpoint, _end, **params):
            if endpoint=="list":
                calls.append((params["bgn_de"], params["end_de"]))
            return []
        with patch.object(backfill,"dart_request", fake):
            backfill.collect_filings({"삼성전자":"00126380"}, date(2026,7,3), date(2026,12,29), set())
        self.assertEqual(sorted(set(calls)), [("20260703","20260930"),("20261001","20261229")])
        response=Mock(status_code=200)
        response.json.return_value={"hits":[]}
        response.raise_for_status.return_value=None
        with patch.object(backfill.requests,"get", return_value=response) as get:
            backfill.collect_stories(date(2026,7,3))
        self.assertEqual([call.kwargs["params"]["query"] for call in get.call_args_list], ["AI","semiconductors"])
        self.assertIn("points>80", get.call_args_list[0].kwargs["params"]["numericFilters"])

    def test_images_and_parallel_exa(self):
        mocked=Mock()
        mocked.json.return_value={"results":[{"title":"보도","url":"https://other.org/x","text":"본문",
                                              "image":"https://cdn.example/a.jpg","favicon":"http://cdn.example/f.ico"}]}
        article=hydrate.hydrate("반도체 전기 소자")
        with patch.dict(hydrate.KEYS, EXA_API_KEY="test"), patch("requests.post", return_value=mocked):
            rows=research.exa(article)
        self.assertEqual(rows[0]["image"], "https://cdn.example/a.jpg")
        self.assertNotIn("favicon", rows[0])
        payload={"type":"standard","extract":"전기 전도성이 있는 소자","timestamp":"2026-01-01",
                 "content_urls":{"desktop":{"page":"https://ko.wikipedia.org/wiki/%EB%B0%98%EB%8F%84%EC%B2%B4"}},
                 "thumbnail":{"source":"https://upload.wikimedia.org/wikipedia/commons/a.jpg"}}
        response=Mock(status_code=200)
        response.json.return_value=payload
        with patch("requests.get", return_value=response):
            wiki=research.wiki(dict(article, title="반도체", text="반도체 전기 소자 "*4), 10**12)
        self.assertEqual(wiki[0]["thumbnail"], payload["thumbnail"]["source"])
        with patch.object(research,"exa", return_value=[]) as exa, patch.object(research,"wiki", return_value=[]), \
                patch.object(research,"dart", return_value=[]), \
                patch.dict(alternatives.JOBS, {name:(lambda *_args: []) for name in alternatives.JOBS}):
            _rows, trace = research.research(article)
        self.assertEqual(exa.call_count, 2)
        self.assertTrue(any(line.startswith("Exa 검색") for line in trace))

    def test_isolated_storm_pythonpath(self):
        home=Path(tempfile.mkdtemp())
        (home/"storm110"/"knowledge_storm").mkdir(parents=True)
        def fake(args, **kwargs):
            self.assertEqual(kwargs["env"]["PYTHONPATH"], str(home/"storm110"))
            Path(args[-1], "report.json").write_text('{"mode":"storm"}', encoding="utf-8")
            return Mock()
        with patch.object(synthesize,"RUNTIME", home), patch.object(synthesize.subprocess,"run", side_effect=fake):
            self.assertEqual(synthesize.bounded_storm("주제", [])["mode"], "storm")
        empty=Path(tempfile.mkdtemp())
        def bare(args, **kwargs):
            self.assertNotIn("env", kwargs)
            Path(args[-1], "report.json").write_text('{"mode":"storm"}', encoding="utf-8")
            return Mock()
        with patch.object(synthesize,"RUNTIME", empty), patch.object(synthesize.subprocess,"run", side_effect=bare):
            synthesize.bounded_storm("주제", [])
