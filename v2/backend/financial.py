import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from zipfile import BadZipFile, ZipFile

import requests
from lxml import etree

from .hydrate import KEYS, RUNTIME, source

METRICS = ("매출액","영업이익","당기순이익")
REPORTS = {3:("11013","1분기"),6:("11012","2분기"),9:("11014","3분기"),12:("11011","연간")}
FINANCIAL_VERSION = 3
FILING = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="


@lru_cache(maxsize=1)
def registry(mtime):
    codes = {"삼성전자":"00126380"}
    try:
        with ZipFile(RUNTIME/"corpCode.zip") as z, z.open("CORPCODE.xml") as xml:
            for _,node in etree.iterparse(xml,events=("end",),tag="list",resolve_entities=False,no_network=True):
                stock = node.findtext("stock_code","").strip()
                if stock.isdigit():
                    codes[node.findtext("corp_name").strip()] = node.findtext("corp_code")
                node.clear()
    except (OSError,BadZipFile,KeyError,etree.XMLSyntaxError):
        pass
    return codes


def request(endpoint,end,**params):
    remaining = end-time.monotonic()
    if remaining<=0:
        return []
    r = requests.get("https://opendart.fss.or.kr/api/"+endpoint+".json",timeout=remaining,allow_redirects=False,
                     params={"crtfc_key":KEYS["OPENDART_API_KEY"],**params})
    data = r.json()
    return data.get("list",[]) if data.get("status")=="000" else []


def comparable_periods(row,year,month):
    period = REPORTS[month][1]
    ranges = []
    for prefix, fiscal_year in (("thstrm",year),("frmtrm",year-1)):
        label = re.sub(r"\s+","",row.get(prefix+"_nm") or "")
        stated = re.search(r"\d분기|반기|연간",label)
        if stated and stated[0]!=period and not (month==6 and stated[0]=="반기"):
            return False
        dates = re.findall(r"(\d{4})[.-](\d{1,2})[.-](\d{1,2})",row.get(prefix+"_dt") or "")
        if len(dates)!=2 or any(int(y)!=fiscal_year for y,_,_ in dates):
            return False
        if month==12 and [int(d) for _,_,d in dates]!=[1,31]:
            return False
        ranges.append(tuple(int(m) for _,m,_ in dates))
    return ranges[0]==ranges[1] and ranges[0] in ((1,month),(month-2,month) if month!=12 else (1,12))


def financial_row(rows,name,code,year,month,filings):
    report,period = REPORTS[month]
    accounts = {}
    for row in rows:
        if row.get("fs_div")!="CFS" or row.get("sj_div")!="IS" or row.get("corp_code")!=code:
            continue
        if str(row.get("bsns_year",year))!=str(year) or row.get("reprt_code",report)!=report:
            continue
        if month==12 and row.get("currency")!="KRW":
            continue
        metric = (row.get("account_nm") or "").removesuffix("(손실)")
        if metric not in METRICS or not row.get("currency") or not row.get("rcept_no"):
            continue
        if not comparable_periods(row,year,month):
            continue
        try:
            current,previous = (int(row[k].replace(",","")) for k in ("thstrm_amount","frmtrm_amount"))
        except (KeyError,ValueError,AttributeError):
            continue
        # Interim IS *_amount is the quarter; *_add_amount covers the reported YTD dates.
        accounts.setdefault(metric,dict(metric=metric,account=row["account_nm"],current=current,previous=previous,
                                        current_period=f"{year}년 {period}",previous_period=f"{year-1}년 {period}",
                                        unit=row["currency"],receipt=row["rcept_no"],raw=dict(row)))
    if not accounts:
        return None
    first = next(iter(accounts.values()))
    receipt = first["receipt"]
    accounts = [accounts[m] for m in METRICS if m in accounts and
                all(accounts[m][k]==first[k] for k in ("receipt","unit","current_period","previous_period"))]
    title = f"{name} {year}년 {period} 연결 손익계산서"
    text = "\n".join(f"{name} 연결 {a['account']} {a['current_period']} {a['current']:,} {a['unit']} / "
                     f"{a['previous_period']} {a['previous']:,} {a['unit']}" for a in accounts)
    row = source(FILING+receipt,title,text,filings.get(receipt,""),"dart")
    return dict(row,issuer=name,corp_code=code,financials=accounts,report_code=report,year=year,
                period=period,via="OpenDART fnlttSinglAcnt / CFS IS")


def financial_statements(sources, financial_context=()):
    companies = {}
    for company in financial_context:
        for item in company.get("years", []):
            if item.get("currency")=="KRW":
                companies.setdefault(company["issuer"], {})[item["year"]] = item
    for row in sources:
        if (row.get("kind")!="dart" or row.get("period")!="연간" or row.get("report_code","11011")!="11011"
                or not row.get("issuer") or type(row.get("year")) is not int):
            continue
        year, url = row["year"], row["url"]
        item = dict(year=year,url=url)
        for a in row.get("financials") or []:
            if (a.get("unit")!="KRW" or url!=FILING+str(a.get("receipt"))
                    or a.get("current_period")!=f"{year}년 연간" or a.get("metric") not in METRICS):
                continue
            item[a["metric"]] = a.get("current")
            if a["metric"]=="매출액" and a.get("previous_period")==f"{year-1}년 연간":
                item.update(previous=a.get("previous"),previous_url=a.get("previous_url",url))
        if all(type(item.get(m)) is int for m in METRICS[:2]):
            companies.setdefault(row["issuer"], {})[year] = item
    result = []
    for corp, items in companies.items():
        valid = {year:item for year,item in items.items() if type(year) is int
                 and re.fullmatch(re.escape(FILING)+r"\d{14}",item.get("url") or "")
                 and all(type(item.get(m)) is int for m in METRICS[:2])}
        years = []
        for year in sorted(valid,reverse=True)[:3]:
            item = valid[year]
            revenue, profit = item["매출액"], item["영업이익"]
            prior = valid.get(year-1,{})
            base = prior.get("매출액",item.get("previous"))
            base_url = prior.get("url",item.get("previous_url"))
            if type(base) is not int or not re.fullmatch(re.escape(FILING)+r"\d{14}",base_url or ""):
                base = base_url = None
            years.append(dict(year=year,url=item["url"],revenue_trillion=revenue/10**12,
                              op_profit_trillion=profit/10**12,
                              yoy_pct=round((revenue-base)*100/base,2) if base else None,
                              provenance=dict(revenue_krw=revenue,op_profit_krw=profit,
                                              previous_revenue_krw=base,previous_url=base_url,
                                              calculation="원 ÷ 10¹², (매출액 − 전년 매출액) ÷ 전년 매출액 × 100")))
        if years:
            result.append(dict(corp=corp,years=years))
    return result


def disclosures(article,mentioned,end):
    from .alternatives import sector_issuers
    path = RUNTIME/"corpCode.zip"
    codes = registry(path.stat().st_mtime_ns if path.exists() else 0)
    text = article["title"]+"\n"+article["text"]
    names = sorted((n for n in codes if n in text and mentioned(n,article)),key=text.index)
    names = list(dict.fromkeys([*names,*(n for n in sector_issuers(article) if n in codes)]))
    if not names:
        return []
    with ThreadPoolExecutor() as pool:
        jobs = [pool.submit(issuer_disclosures,name,codes[name],end) for name in names]
        return [row for job in jobs for row in job.result()]


def issuer_disclosures(name,code,end):
    def fetch(endpoint,**params):
        try:
            return request(endpoint,end,corp_code=code,**params)
        except (requests.RequestException, ValueError):
            return []

    today = date.today()
    reports = fetch("list",page_count=100,pblntf_ty="A",
                      bgn_de=(today-timedelta(days=455)).strftime("%Y%m%d"))
    filings,periods,rows = {},[],[]
    for item in reports:
        if item.get("corp_code")!=code:
            continue
        receipt = item["rcept_no"]
        filings[receipt] = date.fromisoformat(item["rcept_dt"]).isoformat()
        title = name+" "+item["report_nm"]
        rows.append(dict(source(FILING+receipt,title,title,filings[receipt],"dart"),issuer=name,corp_code=code,via="OpenDART list"))
        match = re.search(r"\((\d{4})\.(03|06|09|12)\)",title)
        if match:
            periods.append((int(match[1]),int(match[2])))
    if not periods:
        periods = [(y,m) for y in (today.year,today.year-1) for m in REPORTS if (y,m)<(today.year,today.month)]
    latest = max((y for y,m in periods if m==12),default=today.year-1)
    annual = []
    for year in range(latest,latest-4,-1):
        accounts = fetch("fnlttSinglAcnt",bsns_year=year,reprt_code=REPORTS[12][0])
        if result:=financial_row(accounts,name,code,year,12,filings):
            annual.append(result)
            if len(annual)==3:
                break
    for year,month in sorted(set(periods),reverse=True):
        if month==12 or (annual and year<=annual[0]["year"]):
            break
        accounts = fetch("fnlttSinglAcnt",bsns_year=year,reprt_code=REPORTS[month][0])
        if result:=financial_row(accounts,name,code,year,month,filings):
            annual.insert(0,result)
            break
    urls = {row["url"] for row in annual}
    return annual+[row for row in rows if row["url"] not in urls][:2 if annual else 3]


def actuals(text,sources):
    for i,row in enumerate(sources,1):
        if not row.get("financials"):
            continue
        match = re.fullmatch(
            rf"{re.escape(row['issuer'])}(?:는|가|의|은|이)?\s+{row['year']}년\s*{row['period']}\s+연결(?:\s*기준)?\s+"
            r"(매출액|영업이익|당기순이익)(?:은|는|이|가)?\s*(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
            r"(조|억|만)?\s*원(?:이다|입니다|이었다|을 기록했다)?[.]?", text.strip())
        if not match:
            continue
        amount = Decimal(match[2].replace(",",""))*{None:1,"조":10**12,"억":10**8,"만":10**4}[match[3]]
        for a in row["financials"]:
            if match[1]==a["metric"] and a["unit"]=="KRW" and amount==a["current"]:
                return i
    return None


def verified_nuance(text,row,index):
    account = next(a for a in row["financials"] if a["metric"] in text)
    if account["previous"] is None:
        return [f"{row['issuer']} {account['current_period']} 연결 {account['metric']}은 공시 금액 {account['current']:,}원과 일치합니다. [{index}]",
                f"전년 비교 금액은 확인되지 않았습니다. [{index}]"]
    delta = account["current"]-account["previous"]
    change = f"{abs(delta):,}원 {'증가' if delta>0 else '감소'}했습니다" if delta else "변동이 없습니다"
    return [f"{row['issuer']} {account['current_period']} 연결 {account['metric']}은 공시 금액 {account['current']:,}원과 일치합니다. [{index}]",
            f"{account['previous_period']} {account['previous']:,}원과 비교해 {change}. [{index}]"]


def profit_loss(row,index):
    accounts = row["financials"]
    def label(a,key):
        return f"{a[key]:,} {a['unit']}" if a[key] is not None else "미확인"
    tree = [dict(category=a["metric"],prev_label=label(a,"previous"),curr_label=label(a,"current"),
                 delta_note=f"{a['current']-a['previous']:+,}" if a["previous"] is not None else "미확인",children=[
                     dict(name=f"[{index}] {a['account']}",status="연결",
                          note=f"{a['previous_period']} → {a['current_period']} / 접수 {a['receipt']}")]) for a in accounts]
    steps = []
    for i,a in enumerate(accounts):
        if i:
            steps.append(dict(name="차이",delta=a["current"]-accounts[i-1]["current"],kind="delta"))
        steps.append(dict(name=a["metric"],delta=a["current"],kind="total"))
    return dict(tree=tree,waterfall=steps,issuer=row["issuer"],url=row["url"],source_index=index,
                period=accounts[0]["current_period"],unit=accounts[0]["unit"])
