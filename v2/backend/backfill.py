import json
import sqlite3
import time
from contextlib import closing
from datetime import date, timedelta
import requests

from .financial import FILING, METRICS, REPORTS, registry, request as dart_request
from .hydrate import BANNED, KEYS, RUNTIME, source, validate
from .research import MIRRORS, mirror
from .synthesize import db

COMPANIES = ("삼성전자","SK하이닉스","LG에너지솔루션","현대자동차","POSCO홀딩스",
             "LG화학","삼성바이오로직스","NAVER","카카오","한미반도체","기아","HD한국조선해양")
TOPICS = ("AI","semiconductors")
QUERIES = ("한국 반도체 배터리 철강 화학 산업", "한국은행 기준금리 환율",
           "AI 모델 인공지능 규제", "과거 전망 예측 실적")
EXCLUDED = list(BANNED + MIRRORS)


def corpus(conn):
    conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS historical_corpus(
            url TEXT PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL,
            published_at TEXT NOT NULL, domain TEXT NOT NULL, channel TEXT NOT NULL,
            topic TEXT NOT NULL, fetched_at TEXT NOT NULL);
        CREATE VIRTUAL TABLE IF NOT EXISTS historical_corpus_fts USING fts5(
            title, text, content='historical_corpus', content_rowid='rowid', tokenize='unicode61');
        CREATE TRIGGER IF NOT EXISTS historical_corpus_ai AFTER INSERT ON historical_corpus BEGIN
            INSERT INTO historical_corpus_fts(rowid,title,text) VALUES(new.rowid,new.title,new.text);
        END;
        CREATE TRIGGER IF NOT EXISTS historical_corpus_ad AFTER DELETE ON historical_corpus BEGIN
            INSERT INTO historical_corpus_fts(historical_corpus_fts,rowid,title,text)
            VALUES('delete',old.rowid,old.title,old.text);
        END;
        CREATE TRIGGER IF NOT EXISTS historical_corpus_au AFTER UPDATE ON historical_corpus BEGIN
            INSERT INTO historical_corpus_fts(historical_corpus_fts,rowid,title,text)
            VALUES('delete',old.rowid,old.title,old.text);
            INSERT INTO historical_corpus_fts(rowid,title,text) VALUES(new.rowid,new.title,new.text);
        END;
        CREATE VIRTUAL TABLE IF NOT EXISTS corpus_archive_fts USING fts5(title,text,tokenize='unicode61');
        CREATE TABLE IF NOT EXISTS corpus_archive(
            url TEXT PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL,
            published_at TEXT NOT NULL, domain TEXT NOT NULL, channel TEXT NOT NULL,
            topic TEXT NOT NULL, fetched_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS corp_financials(
            corp_code TEXT NOT NULL, fiscal_year INTEGER NOT NULL, metric TEXT NOT NULL,
            amount INTEGER NOT NULL, currency TEXT NOT NULL, receipt TEXT NOT NULL,
            filing_url TEXT NOT NULL, issuer TEXT NOT NULL, fetched_at TEXT NOT NULL,
            PRIMARY KEY(corp_code,fiscal_year,metric));
    """)


def dated(value):
    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def remember(conn, row, topic, when):
    published = dated(row.get("published_at"))
    if not published or not row.get("url") or not row.get("title") or not row.get("text"):
        return False
    validate(row["url"])
    conn.execute("""INSERT INTO historical_corpus VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(url) DO UPDATE SET title=excluded.title,text=excluded.text,
                    published_at=excluded.published_at,domain=excluded.domain,channel=excluded.channel,
                    topic=excluded.topic,fetched_at=excluded.fetched_at""",
                 (row["url"],row["title"],row["text"],published,row["domain"],row["kind"],topic,when))
    return True


def quarters(today):
    current = date(today.year, ((today.month-1)//3)*3+1, 1)
    return [date(current.year+(current.month-1-3*(3-i))//12, ((current.month-1-3*(3-i))%12)+1, 1) for i in range(4)]


def window_for(day):
    start = date(day.year, ((day.month-1)//3)*3+1, 1)
    end = date(start.year+(start.month+2)//12, (start.month+2)%12+1, 1)-timedelta(days=1)
    return start.isoformat(), end.isoformat()


def balance(rows):
    groups = {}
    for row in rows:
        groups.setdefault(window_for(date.fromisoformat(row["published_at"]))[0], []).append(row)
    if len(groups) < 4:
        return []
    ordered = [sorted(groups[key], key=lambda row: row["url"]) for key in sorted(groups)]
    chosen, seen = [], set()
    while len(chosen) < 100 and any(ordered):
        for group in ordered:
            if group and len(chosen) < 100:
                row = group.pop(0)
                if row["title"].casefold() not in seen:
                    seen.add(row["title"].casefold())
                    chosen.append(row)
    return chosen if 60 <= len(chosen) <= 100 else []


def collect_filings(codes, start, today, existing):
    gaps, rows, financials = [], [], []
    for name in COMPANIES:
        code = codes.get(name)
        if not code:
            gaps.append(f"{name}: corp code missing")
            continue
        for kind in ("A","B"):
            for offset in (0,90):
                end = today-timedelta(days=offset)
                begin = max(start,end-timedelta(days=89))
                try:
                    found = dart_request("list",time.monotonic()+8,corp_code=code,pblntf_ty=kind,page_no=1,page_count=100,
                                         bgn_de=begin.strftime("%Y%m%d"),end_de=end.strftime("%Y%m%d"))
                except (requests.RequestException,ValueError,KeyError) as exc:
                    gaps.append(f"{name} {kind} {begin.isoformat()}–{end.isoformat()}: {type(exc).__name__}")
                    continue
                for item in found:
                    receipt, filed = item.get("rcept_no"), dated(item.get("rcept_dt"))
                    url = FILING+receipt if receipt else ""
                    if item.get("corp_code")!=code or not filed or url in existing:
                        continue
                    title = f"{name} {item.get('report_nm','')}".strip()
                    try:
                        rows.append((source(url,title,title,filed,"dart"),name))
                        existing.add(url)
                    except ValueError:
                        continue
        complete = 0
        for year in range(today.year-1,today.year-8,-1):
            if complete==3:
                break
            if (code,year) in existing:
                complete += 1
                continue
            try:
                accounts = dart_request("fnlttSinglAcnt",time.monotonic()+8,corp_code=code,
                                        bsns_year=year,reprt_code=REPORTS[12][0])
            except (requests.RequestException,ValueError,KeyError) as exc:
                gaps.append(f"{name} {year}: {type(exc).__name__}")
                continue
            picked = {}
            for account in accounts:
                metric = str(account.get("account_nm","")).removesuffix("(손실)")
                if (account.get("fs_div")!="CFS" or account.get("sj_div")!="IS" or account.get("corp_code")!=code
                    or metric not in METRICS or account.get("currency")!="KRW" or not account.get("rcept_no")):
                    continue
                try:
                    amount = int(str(account["thstrm_amount"]).replace(",",""))
                except (KeyError,ValueError,AttributeError):
                    continue
                picked.setdefault(metric,(amount,account["rcept_no"]))
            if set(METRICS) <= set(picked):
                financials.append((code,year,name,picked))
                existing.add((code,year))
                complete += 1
    return rows, financials, gaps


def store_filings(conn, rows, financials, when):
    saved = 0
    for row, topic in rows:
        saved += remember(conn,row,topic,when)
    for code,year,name,picked in financials:
        for metric,(amount,receipt) in picked.items():
            conn.execute("""INSERT INTO corp_financials VALUES(?,?,?,?,?,?,?,?,?)
                            ON CONFLICT(corp_code,fiscal_year,metric) DO UPDATE SET
                            amount=excluded.amount,currency=excluded.currency,receipt=excluded.receipt,
                            filing_url=excluded.filing_url,issuer=excluded.issuer,fetched_at=excluded.fetched_at""",
                         (code,year,metric,amount,"KRW",receipt,FILING+receipt,name,when))
    return saved


def archived_articles(conn, today):
    rows = [dict(url=url,title=title,text=text,published_at=published,domain=host,kind="cross",topic=topic)
            for url,title,text,published,host,topic in conn.execute(
                "SELECT url,title,text,published_at,domain,topic FROM corpus_archive WHERE channel='cross'")]
    allowed = {day.isoformat() for day in quarters(today)}
    selected = balance([row for row in rows if window_for(date.fromisoformat(row["published_at"]))[0] in allowed])
    return rows, selected


def store_articles(conn, selected, when):
    current = {row[0] for row in conn.execute("SELECT url FROM historical_corpus WHERE channel='cross'")}
    chosen = {row["url"] for row in selected}
    removed = 0
    for url in current-chosen:
        conn.execute("DELETE FROM historical_corpus WHERE url=?", (url,))
        removed += 1
    for row in selected:
        remember(conn,row,row["topic"],when)
    return len(selected), removed


def incremental(conn, today, when):
    existing = {row[0] for row in conn.execute("""SELECT url FROM historical_corpus WHERE channel='dart'
                                                UNION SELECT url FROM corpus_archive WHERE channel='dart'""")}
    existing.update(conn.execute("SELECT DISTINCT corp_code,fiscal_year FROM corp_financials"))
    archived, selected = archived_articles(conn,today)
    return existing, archived, selected



def collect_stories(start):
    gaps, rows, seen = [], [], set()
    cutoff = int(time.mktime(start.timetuple()))
    for topic in TOPICS:
        page = 0
        while page < 4 and len(rows) < 250:
            try:
                response = requests.get("https://hn.algolia.com/api/v1/search_by_date",timeout=8,allow_redirects=False,
                                        params={"query":topic,"tags":"story","hitsPerPage":50,"page":page,
                                                "numericFilters":f"created_at_i>{cutoff},points>80"})
                response.raise_for_status()
                hits = response.json().get("hits",[])
            except (requests.RequestException,ValueError) as exc:
                gaps.append(f"HN {topic} page {page}: {type(exc).__name__}")
                break
            if not hits:
                break
            for hit in hits:
                url = hit.get("url") or ""
                if url in seen:
                    continue
                try:
                    validate(url)
                    row = source(url,hit.get("title") or "",hit.get("story_text") or hit.get("title") or "",
                                 str(hit.get("created_at") or "")[:10],"hn")
                except (ValueError,KeyError):
                    continue
                seen.add(url)
                row["topic"]=topic
                rows.append(row)
                if len(rows)==250:
                    break
            page += 1
    if len(rows) < 150:
        gaps.append(f"HN stories below target: {len(rows)}")
    return rows, gaps


def collect_articles(existing, today):
    gaps, rows = [], []
    if not KEYS["EXA_API_KEY"]:
        return rows,["Exa key missing"]
    seen = {row["url"] for row in existing}
    for start in quarters(today):
        end = min(today,date.fromisoformat(window_for(start)[1]))
        for query in QUERIES:
            if len(rows) >= 120:
                return rows, gaps
            try:
                response = requests.post("https://api.exa.ai/search",timeout=8,allow_redirects=False,
                                         headers={"x-api-key":KEYS["EXA_API_KEY"]},
                                         json={"query":query,"type":"auto","category":"news","numResults":8,
                                               "startPublishedDate":start.isoformat()+"T00:00:00Z",
                                               "endPublishedDate":end.isoformat()+"T00:00:00Z",
                                               "excludeDomains":EXCLUDED,
                                               "contents":{"text":{"maxCharacters":1600}}})
                response.raise_for_status()
                results = response.json().get("results",[])
            except (requests.RequestException,ValueError) as exc:
                gaps.append(f"Exa {start.isoformat()}–{end.isoformat()}: {type(exc).__name__}")
                continue
            for item in results:
                url = item.get("url") or ""
                if url in seen:
                    continue
                title, text = (item.get("title") or "").strip(), (item.get("text") or "").strip()
                published = dated(item.get("publishedDate"))
                if not title or not text or title == text or not start.isoformat() <= published <= end.isoformat():
                    continue
                try:
                    validate(url)
                    if mirror(url):
                        continue
                    row = source(url,title,text,published,"cross")
                except ValueError:
                    continue
                seen.add(url)
                row["topic"] = query
                rows.append(row)
    return rows, gaps


def summarize(conn):
    corpus_count = conn.execute("SELECT COUNT(*),MIN(published_at),MAX(published_at) FROM historical_corpus").fetchone()
    channels = dict(conn.execute("SELECT channel,COUNT(*) FROM historical_corpus GROUP BY channel"))
    financial_count = conn.execute("""SELECT COUNT(DISTINCT issuer||':'||fiscal_year),MIN(fiscal_year),MAX(fiscal_year)
                                      FROM corp_financials""").fetchone()
    with closing(sqlite3.connect(RUNTIME/"v2.sqlite3")) as probe:
        probe.row_factory = sqlite3.Row
        names = [row["name"] for row in probe.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') ORDER BY name")]
    return {"corpus":{"rows":corpus_count[0],"start":corpus_count[1],"end":corpus_count[2],"channels":channels},
            "financials":{"issuer_years":financial_count[0],"start":financial_count[1],"end":financial_count[2]},
            "schema":names,"journal":conn.execute("PRAGMA journal_mode").fetchone()[0]}


def main():
    today, when = date.today(), time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())
    path = RUNTIME/"corpCode.zip"
    codes = registry(path.stat().st_mtime_ns if path.exists() else 0)
    with db() as conn:
        corpus(conn)
        existing, archived, _ = incremental(conn,today,when)
    with db() as conn:
        story_count = conn.execute("SELECT COUNT(DISTINCT url) FROM historical_corpus WHERE channel='hn'").fetchone()[0]
    incoming_stories=[]
    story_gaps=[]
    if story_count<150:
        incoming_stories, story_gaps = collect_stories(today-timedelta(days=179))
    filings_found, financials, filing_gaps = collect_filings(codes,today-timedelta(days=179),today,existing)
    incoming, article_gaps = collect_articles(archived,today)
    allowed = {day.isoformat() for day in quarters(today)}
    selected = balance([row for row in archived+incoming if window_for(date.fromisoformat(row["published_at"]))[0] in allowed])
    if not selected:
        article_gaps.append("quarterly Exa coverage below 60 unique titles")
    with db() as conn:
        for row in incoming:
            conn.execute("""INSERT INTO corpus_archive VALUES(?,?,?,?,?,?,?,?)
                            ON CONFLICT(url) DO NOTHING""",
                         (row["url"],row["title"],row["text"],row["published_at"],row["domain"],"cross",row["topic"],when))
        current_stories={row[0] for row in conn.execute("SELECT url FROM historical_corpus WHERE channel='hn'")}
        for row in incoming_stories:
            topic=row["topic"]
            if row["url"] not in current_stories and len(current_stories)<250:
                remember(conn,row,topic,when)
                current_stories.add(row["url"])
        filing_count = store_filings(conn,filings_found,financials,when)
        conn.execute("DELETE FROM corpus_archive_fts")
        conn.execute("INSERT INTO corpus_archive_fts(rowid,title,text) SELECT rowid,title,text FROM corpus_archive")
        article_count, moved = store_articles(conn,selected,when) if selected else (0,0)
        conn.execute("INSERT INTO historical_corpus_fts(historical_corpus_fts) VALUES('rebuild')")
        report = summarize(conn)
    report.update(filings=filing_count,articles=article_count,archived=len(archived)+len(incoming),
                  moved=moved,quarters={key:sum(window_for(date.fromisoformat(row["published_at"]))[0]==key for row in selected)
                          for key in dict.fromkeys(window_for(date.fromisoformat(row["published_at"]))[0] for row in selected)},
                  gaps=filing_gaps+article_gaps)
    print(json.dumps(report,ensure_ascii=False,sort_keys=True))


if __name__=="__main__":
    main()
