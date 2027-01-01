import sqlite3
import unittest
from unittest.mock import MagicMock, Mock, patch

from v2.backend import alternatives, financial, research
from v2.backend.hydrate import source


def annual(year, code="00126380"):
    return [dict(corp_code=code, bsns_year=str(year), reprt_code="11011",
                 fs_div="CFS", sj_div="IS", currency="KRW", account_nm=metric,
                 thstrm_dt=f"{year}.01.01 ~ {year}.12.31", frmtrm_dt=f"{year-1}.01.01 ~ {year-1}.12.31",
                 thstrm_amount=f"{amount*10**12:,}", frmtrm_amount=f"{(amount-1)*10**12:,}",
                 rcept_no=f"{year+1}0301{code[-6:]}")
            for metric,amount in (("매출액",year-2020),("영업이익(손실)",-1))]


class Annual(unittest.TestCase):
    def test_sector_disclosures_and_dedup(self):
        codes = {"삼성전자":"00126380","SK하이닉스":"00000002"}

        def request(endpoint,end,corp_code,**kwargs):
            if endpoint=="list":
                return [dict(corp_code=corp_code,rcept_no=annual(2025,corp_code)[0]["rcept_no"],
                             report_nm="사업보고서 (2025.12)",rcept_dt="20260301")]
            self.assertEqual(kwargs["reprt_code"],"11011")
            return annual(kwargs["bsns_year"],corp_code)

        for mode in ("article","claim"):
            article = dict(source("","반도체","반도체 전망"),mode=mode)
            with patch.object(financial,"RUNTIME",MagicMock()), patch.object(financial,"registry",return_value=codes), \
                    patch.object(financial,"request",request):
                rows = financial.disclosures(article,research.issuer_mentioned,10**12)
            header = dict(rows[0], financials=[])
            kept,_,_ = research.deduplicate([article,header,*rows,*rows])
            self.assertEqual(len(kept),7)
            statements = financial.financial_statements(kept)
            self.assertEqual([r["corp"] for r in statements],list(codes))
            for company in statements:
                years = company["years"]
                self.assertEqual([r["year"] for r in years],[2025,2024,2023])
                self.assertEqual(years[0]["revenue_trillion"],5)
                self.assertEqual(years[0]["op_profit_trillion"],-1)
                self.assertEqual(years[0]["yoy_pct"],25)
                self.assertEqual(years[0]["provenance"]["previous_url"],years[1]["url"])
                self.assertEqual(years[2]["provenance"]["previous_url"],years[2]["url"])

    def test_reject_incompatible_accounts(self):
        revenue,profit = annual(2025)
        for override in (dict(currency="USD"),dict(fs_div="OFS"),dict(reprt_code="11012"),
                         dict(rcept_no="20260301000002"),dict(thstrm_dt="2025.01.02 ~ 2025.12.31")):
            row = financial.financial_row([revenue,dict(profit,**override)],"삼성전자","00126380",2025,12,{})
            self.assertEqual(financial.financial_statements([row]),[])

    def test_snapshot_and_local_years(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE corp_financials (issuer,fiscal_year,metric,amount,currency,filing_url,receipt)")
        for year in (2025,2024,2023):
            receipt = annual(year)[0]["rcept_no"]
            for metric,value in (("매출액",0 if year==2024 else 10**12),("영업이익",1)):
                conn.execute("INSERT INTO corp_financials VALUES(?,?,?,?,?,?,?)",
                             ("삼성전자",year,metric,value,"KRW",financial.FILING+receipt,receipt))
        with patch.object(alternatives,"db",return_value=conn):
            context = alternatives.financial_context(["삼성전자"])
            filings = alternatives.local_filings("삼성전자")
        snapshot = financial.financial_statements([],financial_context=context)
        self.assertEqual(financial.financial_statements(filings),snapshot)
        self.assertEqual([y["yoy_pct"] for y in snapshot[0]["years"]],[None,-100,None])
        context[0]["years"][1]["currency"]="USD"
        context[0]["years"][2]["url"]="https://example.org/"
        self.assertEqual(len(financial.financial_statements([],context)[0]["years"]),1)

    def test_support_and_counter_queries(self):
        article = dict(source("","반도체 수출","반도체 수출 전망"),mode="claim")
        payloads = []

        def post(url,**kwargs):
            query = kwargs["json"]["query"]
            payloads.append(query)
            stance = "우려" if "반론" in query else "증가"
            response = Mock()
            response.json.return_value = {"results":[
                dict(title="반도체 수출 "+stance,text="반도체 수출 "+stance,url="https://example.org/"+stance),
                dict(title="무관",text="다른 주제",url="https://other.org/story")]}
            return response

        with patch.dict(research.KEYS,EXA_API_KEY=True), patch.object(research.requests,"post",post), \
                patch.dict(alternatives.JOBS,{},clear=True),patch.object(research,"dart",return_value=[]), \
                patch.object(research,"wiki",return_value=[]),patch.object(alternatives,"history",return_value=[]), \
                patch.object(alternatives,"local_filings",return_value=[]):
            rows,_ = research.research(article)
        self.assertEqual(len(payloads),2)
        self.assertTrue(any("뒷받침" in p for p in payloads))
        self.assertTrue(any("반론" in p for p in payloads))
        self.assertEqual([r["kind"] for r in rows[1:] if not r["highlights_only"]],["cross","opposition"])
        self.assertTrue(all(r["highlights_only"] for r in rows if r.get("relevance")=="candidate"))

    def test_complete_sentences(self):
        self.assertEqual(research.wiki_summary("한 문장이다. 다음은"),"")
        self.assertEqual(research.wiki_summary("첫 문장이다. 둘째다. 잘린"),"첫 문장이다. 둘째다.")
        self.assertEqual(research.wiki_summary("첫째다. 둘째다. 셋째다. 넷째다."),"첫째다. 둘째다. 셋째다.")
