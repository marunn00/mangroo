import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from datetime import date
from v2.backend import alternatives, api, backfill, financial, hydrate, research, synthesize, vectors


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

    def test_sse_cache(self):
        with patch.object(api, "research", side_effect=lambda a:([a],[])) as search, patch.dict(hydrate.KEYS, GEMINI_API_KEY=None):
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
                patch.object(hydrate.trafilatura,"bare_extraction",return_value=doc) as extract:
            article=hydrate._extract("https://example.org/news",10)
        extract.assert_called_once()
        self.assertTrue(extract.call_args.kwargs["include_tables"])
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
        with patch.object(api,"research",side_effect=lambda a:([a],[])), \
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
        self.assertIn("모델 한도",result["label"])
        self.assertEqual(len(result["pre_mortem"]),3)
        self.assertNotIn("5200",json.dumps(result["annual_facts"]))

    def test_vector_knn_uses_stored_article(self):
        with synthesize.db() as conn:
            conn.execute("INSERT INTO v2_1 VALUES(?,?,?)",("a",json.dumps(dict(article={"title":"첫째"},input="기사")),1))
            vectors.knn(conn,"a",[1.,0.]+[0.]*382)
            hits=vectors.knn(conn,"b",[.99,.01]+[0.]*382)
            self.assertEqual(hits[0]["id"],"a")
