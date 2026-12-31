import re
import sqlite3
import time
from datetime import date, timedelta

import requests

from .financial import METRICS
from .hydrate import RUNTIME, source, validate
from .research import BANNED, KEYS, MIRRORS, domain, nouns
from .synthesize import db

ROLES = ("upstream_primary","past_prediction_receipt","cross_sector_domino","steelman_counter")
SECTORS = {"반도체":("삼성전자","SK하이닉스"),"배터리":("LG에너지솔루션",),"철강":("POSCO홀딩스",),
           "석유화학":("LG화학",)}
OFFICIAL = ("korcham.net","kiet.re.kr","go.kr","krx.co.kr","bok.or.kr","kdi.re.kr")
AGENCIES = {"대한상공회의소":"korcham.net","한국은행":"bok.or.kr","KDI":"kdi.re.kr"}
PRESS = ("chosun.com","etnews.com","donga.com","fnnews.com","edaily.co.kr","ekn.kr","dailian.co.kr")


def excluded(article):
    hosts = list(BANNED+MIRRORS)
    if article.get("domain"):
        hosts.append(article["domain"])
    return hosts


def blocked(url, hosts):
    try:
        validate(url)
    except ValueError:
        return True
    host = domain(url)
    return any(host==item or host.endswith("."+item) for item in hosts)


def dated_row(url,title,text,published,kind,why,role):
    row = source(url,title,text,published,kind)
    return dict(row,role=role,why=why,published_at=published)


def official(url):
    host = domain(url)
    return any(host==item or host.endswith("."+item) for item in OFFICIAL)


def forecast_sentence(text):
    return next((line for line in text.splitlines() if re.search(r"전망|예상|예보",line) and re.search(r"\d",line)), "")


def semiconductor(article):
    return "반도체" in f"{article.get('title','')} {article.get('text','')}"


def repeated_release(item, article):
    return "산업기상도" in re.sub(r"\s+","",article.get("title","")) and "산업기상도" in re.sub(r"\s+","",item.get("title",""))


def topic_terms(article):
    return list(dict.fromkeys(term for term in nouns(article["title"]+" "+article["text"][:500])
                              if term.isalnum() and len(term)>=2))[:5]


def subject_query(article):
    return " ".join(topic_terms(article)[:4])


def relevant(item, terms):
    evidence = f"{item.get('title','')} {item.get('text','')}"
    return sum(term in evidence for term in terms)>=2


def primary(article, hosts, end):
    named = next(((name,host) for name,host in AGENCIES.items() if name in article["title"]+article["text"]),None)
    year = re.search(r"20\d{2}년",article["title"]+" "+article["text"][:300])
    query = f"{named[0] if named else ''} {year[0] if year else ''} {subject_query(article)} 공식 보고서"
    if time.monotonic()>=end or not KEYS["EXA_API_KEY"]:
        response = None
    else:
        try:
            response = requests.post("https://api.exa.ai/search",timeout=max(.1,end-time.monotonic()),allow_redirects=False,
                                 headers={"x-api-key":KEYS["EXA_API_KEY"]},
                                 json={"query":query,"type":"auto","category":"news","numResults":3,
                                       "excludeDomains":hosts,"contents":{"text":{"maxCharacters":900}}})
            response.raise_for_status()
        except (requests.RequestException,ValueError):
            response = None
    rows = []
    for item in response.json().get("results",[]) if response is not None else []:
        if blocked(item.get("url",""),hosts) or not item.get("text"):
            continue
        if not official(item["url"]) or not relevant(item,topic_terms(article)):
            continue
        published = str(item.get("publishedDate") or "")[:4]
        stated = year[0][:4] if year else ""
        label = "공식 기관 보고서입니다." if not stated or stated==published else f"{published}년 자료라 {stated}년 발표와 기간이 다릅니다."
        rows.append(dated_row(item["url"],item["title"],item["text"],str(item.get("publishedDate") or "")[:10],
                              "cross",label,"upstream_primary"))
    if rows:
        return rows[:2]
    with db() as conn:
        if conn.execute("SELECT name FROM sqlite_master WHERE name='corpus_archive'").fetchone():
            terms = [term for term in topic_terms(article) if term.isalnum()][:4]
            query = " OR ".join(f'"{term}"' for term in terms)
            found = conn.execute("""SELECT url,title,text,published_at FROM corpus_archive
                                    WHERE published_at<=? AND url IN (
                                      SELECT c.url FROM corpus_archive c JOIN corpus_archive_fts f ON f.rowid=c.rowid
                                      WHERE corpus_archive_fts MATCH ?)
                                    ORDER BY published_at DESC""",
                                 (str(article.get("published_at") or date.today())[:10],query)).fetchall() if query else []
        else:
            found = []
    for url,title,text,published in found:
        item = dict(url=url,title=title,text=text)
        if official(url) and relevant(item,topic_terms(article)) and not blocked(url,hosts):
            rows.append(dated_row(url,title,text[:900],published,"cross","같은 주제의 공식 저장 보고서입니다. 이번 발표 원문 자체는 아닙니다.","upstream_primary"))
    return rows[:2]


def predictions(article, hosts, end):
    today = date.today()
    start, stop = today-timedelta(days=548), today-timedelta(days=183)
    terms = nouns(article["title"]+" "+article["text"][:500])[:5]
    query = " ".join(terms)
    rows = []
    with db() as conn:
        if conn.execute("SELECT name FROM sqlite_master WHERE name='historical_corpus'").fetchone():
            found = conn.execute("""SELECT c.url,c.title,c.text,c.published_at FROM historical_corpus c
                                    JOIN historical_corpus_fts f ON f.rowid=c.rowid
                                    WHERE historical_corpus_fts MATCH ? AND c.published_at BETWEEN ? AND ?
                                    ORDER BY rank LIMIT 4""",
                                 (" OR ".join(f'"{term}"' for term in terms if term.isalnum()),start.isoformat(),stop.isoformat())).fetchall()
            for url,title,text,published in found:
                quote = forecast_sentence(text)
                if quote and not blocked(url,hosts):
                    rows.append(dated_row(url,title,quote,published,"cross","과거 전망 문장입니다. 확정 실적이 아닙니다.","past_prediction_receipt"))
    if rows or time.monotonic()>=end or not KEYS["EXA_API_KEY"]:
        return rows[:2]
    response = requests.post("https://api.exa.ai/search",timeout=max(.1,end-time.monotonic()),allow_redirects=False,
                             headers={"x-api-key":KEYS["EXA_API_KEY"]},
                             json={"query":query+" 전망 예측","type":"auto","category":"news","numResults":3,
                                   "startPublishedDate":start.isoformat()+"T00:00:00Z",
                                   "endPublishedDate":stop.isoformat()+"T00:00:00Z","excludeDomains":hosts,
                                   "contents":{"text":{"maxCharacters":900}}})
    response.raise_for_status()
    for item in response.json().get("results",[]):
        if blocked(item.get("url",""),hosts) or not item.get("text"):
            continue
        quote = forecast_sentence(item["text"])
        if quote and official(item["url"]):
            rows.append(dated_row(item["url"],item["title"],quote,str(item.get("publishedDate") or "")[:10],
                              "cross","기관 자료의 과거 전망 문장입니다.","past_prediction_receipt"))
    return rows[:2]


def domino(article, hosts, end):
    if time.monotonic()>=end or not KEYS["EXA_API_KEY"]:
        return []
    terms = topic_terms(article)
    sector = semiconductor(article)
    query = "반도체 수요 AI 데이터센터 전력망 전기" if sector else subject_query(article)+" 인접 산업 영향"
    response = requests.post("https://api.exa.ai/search",timeout=max(.1,end-time.monotonic()),allow_redirects=False,
                             headers={"x-api-key":KEYS["EXA_API_KEY"]},
                             json={"query":query,"type":"neural","category":"news","numResults":4,"excludeDomains":hosts+list(PRESS),
                                   "contents":{"text":{"maxCharacters":900}}})
    response.raise_for_status()
    rows = []
    for item in response.json().get("results",[]):
        need = r"전력|데이터센터|전력망" if sector else "|".join(map(re.escape,topic_terms(article)[:2]))
        if blocked(item.get("url",""),hosts+list(PRESS)) or repeated_release(item,article) or not re.search(need,item.get("text","")):
            continue
        why = "반도체 수요와 데이터센터 전력 수요가 본문에서 함께 확인됩니다." if sector else f"{topic_terms(article)[0]}의 인접 영향이 본문에 있습니다."
        rows.append(dated_row(item["url"],item["title"],item["text"],str(item.get("publishedDate") or "")[:10],
                              "cross",why,"cross_sector_domino"))
    return rows[:2]


def counter(article, hosts, end):
    if time.monotonic()>=end or not KEYS["EXA_API_KEY"]:
        return []
    response = requests.post("https://api.exa.ai/search",timeout=max(.1,end-time.monotonic()),allow_redirects=False,
                             headers={"x-api-key":KEYS["EXA_API_KEY"]},
                             json={"query":("AI 설비투자 둔화 메모리 공급과잉 하방" if semiconductor(article) else subject_query(article)+" 하방 위험"),"type":"neural","category":"news","numResults":3,
                                   "excludeDomains":hosts,"contents":{"text":{"maxCharacters":900}}})
    response.raise_for_status()
    rows = []
    for item in response.json().get("results",[]):
        evidence = re.search(r"[^\n]*(?:둔화|공급\s*과잉|과잉)[^\n]*",item.get("text",""))
        if blocked(item.get("url",""),hosts+list(PRESS)) or repeated_release(item,article) or not evidence:
            continue
        rows.append(dated_row(item["url"],item["title"],item["text"],str(item.get("publishedDate") or "")[:10],
                              "opposition",f"하방 근거: {evidence[0][:80]}","steelman_counter"))
    return rows[:2]


JOBS = {"upstream_primary":primary,"past_prediction_receipt":predictions,
        "cross_sector_domino":domino,"steelman_counter":counter}


def alternatives(article, end):
    hosts = excluded(article)
    rows = []
    for fn in JOBS.values():
        try:
            rows.extend(fn(article,hosts,end))
        except (requests.RequestException,ValueError,KeyError,sqlite3.Error):
            continue
    return rows


def sector_context(article):
    with db() as conn:
        if not conn.execute("SELECT name FROM sqlite_master WHERE name='corp_financials'").fetchone():
            return []
    text = article["title"]+"\n"+article["text"]
    rows = []
    for sector,issuers in SECTORS.items():
        if sector not in text:
            continue
        for issuer in issuers:
            if issuer in text:
                continue
            with db() as conn:
                found = conn.execute("""SELECT fiscal_year,metric,amount,filing_url FROM corp_financials
                                        WHERE issuer=? ORDER BY fiscal_year DESC,metric""",(issuer,)).fetchall()
            if found:
                rows.append(dict(sector=sector,issuer=issuer,role="sector_comparator",
                                 financials=[dict(year=year,metric=metric,amount=amount,url=url) for year,metric,amount,url in found]))
    return rows


def history(article, hosts):
    terms = [term for term in nouns(article["title"]) if term.isalnum()][:4]
    if not terms:
        return []
    today = date.today()
    with db() as conn:
        if not conn.execute("SELECT name FROM sqlite_master WHERE name='historical_corpus'").fetchone():
            return []
        found = conn.execute("""SELECT c.url,c.title,c.text,c.published_at FROM historical_corpus c
                                JOIN historical_corpus_fts f ON f.rowid=c.rowid
                                WHERE historical_corpus_fts MATCH ? AND c.published_at>=?
                                ORDER BY c.published_at LIMIT 8""",
                             (" OR ".join(f'"{term}"' for term in terms),(today-timedelta(days=365)).isoformat())).fetchall()
    rows=[]
    for url,title,text,published in found:
        if not blocked(url,hosts):
            rows.append(dated_row(url,title,text[:500],published,"cross","저장된 과거 자료입니다.","historical_context"))
    return rows


def local_filings(text):
    rows=[]
    with db() as conn:
        if not conn.execute("SELECT name FROM sqlite_master WHERE name='corp_financials'").fetchone():
            return []
        body = text.split("제보는 카카오톡",1)[0]
        issuers = [row[0] for row in conn.execute("SELECT DISTINCT issuer FROM corp_financials")
                   if re.search(rf"(?<!\w){re.escape(row[0])}(?:은|는|이|가|을|를|의|과|와|도)?(?!\w)",body)]
        for issuer in issuers:
            found = conn.execute("""SELECT fiscal_year,metric,amount,filing_url FROM corp_financials
                                    WHERE issuer=? ORDER BY fiscal_year DESC""",(issuer,)).fetchall()
            grouped={}
            for year,metric,amount,url in found:
                grouped.setdefault(year,dict(url=url))[metric]=amount
            for year,item in list(grouped.items())[:3]:
                prior=grouped.get(year-1,{})
                accounts=[]
                for metric in METRICS:
                    if metric in item and metric in prior:
                        accounts.append(dict(metric=metric,account=metric,current=item[metric],previous=prior[metric],
                                              current_period=f"{year}년 연간",previous_period=f"{year-1}년 연간",unit="KRW",receipt=item["url"].rpartition("=")[2]))
                if accounts:
                    filing=source(item["url"],f"{issuer} {year}년 연간 연결 손익계산서",
                                  "\n".join(f"{issuer} {year}년 연간 연결 {a['metric']}은 {a['current']:,}원이다." for a in accounts),"","dart")
                    rows.append(dict(filing,issuer=issuer,year=year,period="연간",financials=accounts,role="local_annual"))
    return rows


def financial_context(issuers):
    rows = []
    with db() as conn:
        if not conn.execute("SELECT name FROM sqlite_master WHERE name='corp_financials'").fetchone():
            return []
        for issuer in issuers:
            found = conn.execute("""SELECT fiscal_year,metric,amount,currency,filing_url FROM corp_financials
                                    WHERE issuer=? ORDER BY fiscal_year DESC""",(issuer,)).fetchall()
            years = {}
            for year,metric,amount,currency,url in found:
                years.setdefault(year,dict(year=year,currency=currency,url=url))[metric] = amount
            if years:
                rows.append(dict(issuer=issuer,years=[years[year] for year in sorted(years,reverse=True)[:3]]))
    return rows
