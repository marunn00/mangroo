"""Public evidence only. Run from v2 with ../.venv313/bin/python -m backend.journal_index."""
import argparse
import fcntl
import hashlib
import html
import json
import re
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timezone
from urllib.parse import urljoin

import requests
from lxml import html as markup

from . import dispatch, financial, hydrate, research, vectors

FIRST = 2000
DB = "public_journal.sqlite3"
HEADERS = {"User-Agent": "ResearchReader/2.0 (local data journalism)"}
RELEVANT = re.compile(r"은행|금융|금리|경제|물가|증권|환율|무역|수출|파산|위기|통화|주가|유로화|반도체|인공지능|인터넷|통신|컴퓨터|스마트폰|삼성|하이닉스|철강|전기차|배터리|에너지|석유|원유|관세|마이크로소프트|구글|아이폰|테슬라|애플사|챗GPT")
POLICY = ("Monetary Policy", "Banking and Consumer Regulatory Policy")


def get(url, **params):
    r = requests.get(url, headers=HEADERS, params=params, timeout=12, allow_redirects=False)
    r.raise_for_status()
    return r.content


def fed():
    for row in json.loads(get("https://www.federalreserve.gov/json/ne-press.json")):
        if row.get("pt") not in POLICY:
            continue
        day = datetime.strptime(row["d"].split()[0], "%m/%d/%Y").date().isoformat()
        yield ("Fed", day, html.unescape(row["t"]).strip(), row["pt"],
               urljoin("https://www.federalreserve.gov/", row["l"]))


def policy_archive(year):
    url = f"https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm"
    page = markup.fromstring(get(url))
    for link in page.xpath('//a[normalize-space()="Statement"]'):
        href = link.get("href","")
        stamp = re.search(rf"/({year}\d{{4}})(?:/|\.htm)",href)
        if stamp:
            day = datetime.strptime(stamp[1],"%Y%m%d").date().isoformat()
            yield "Fed",day,f"미 연방공개시장위원회 통화정책 성명 · {day}","FOMC statement",urljoin(url,href)


def wiki(year):
    url = f"https://ko.wikipedia.org/wiki/{year}년"
    page = markup.fromstring(get(url).decode())
    for node in page.xpath('//*[@id="사건"]/following::*[self::h2 or (self::li and not(.//li))]'):
        if node.tag == "h2":
            break
        text = re.sub(r"\[\d+\]", "", node.text_content()).strip()
        if not RELEVANT.search(text):
            continue
        match = re.match(r"(\d{1,2})월\s*(\d{1,2})일\s*[-–:]\s*(.+)", text)
        day = str(year)
        if match:
            day = date(year, int(match[1]), int(match[2])).isoformat()
            text = match[3]
        yield "위키백과", day, text, "", url+"#사건"


def tech(year):
    def epoch(y):
        return int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp())
    for term in ("artificial intelligence", "semiconductor", "machine learning", "GPU"):
        # HN points select a discussion window, never a fact verdict.
        items = json.loads(get("https://hn.algolia.com/api/v1/search", tags="story", query=term,
                               hitsPerPage=40, numericFilters=f"created_at_i>={epoch(year)},created_at_i<{epoch(year+1)},points>80"))
        for hit in items["hits"]:
            title = hit.get("title") or ""
            if hit.get("url") and re.search(r"\b(AI|GPU\w*|semiconductor\w*|machine learning|artificial intelligence|chips?|Nvidia|OpenAI|LLM\w*)\b", title, re.I):
                yield "HN", hit["created_at"][:10], title, "", hit["url"]


def feed(url):
    for row in dispatch._rss(url):
        title, excerpt = row["title"], row["excerpt"]
        if dispatch._press_topic(title, excerpt) and (dispatch.DISCLOSURE.search(excerpt) or dispatch.STATEMENT.search(excerpt)):
            yield "언론 RSS", row["published_at"][:10], title, excerpt, row["url"]


def official(url):
    for row in dispatch._rss(url):
        yield "기관 RSS", row["published_at"][:10], row["title"], row["excerpt"], row["url"]


def examples(accounts):
    book = json.loads((hydrate.ROOT/"v2/web/public/snapshot_v2.json").read_bytes())
    for item in book["analyses"] + book.get("claim_examples", []):
        for s in item["sources"]:
            if s.get("published_at") and s["url"] and not s.get("rss_only"):
                provider = "검색 발췌" if s.get("highlights_only") else "공개 사례"
                yield provider, s["published_at"][:10], s["title"], s["text"], s["url"]
        for company in item.get("financial_statements", []):
            for y in company["years"]:
                values = y["provenance"]
                record = annual(accounts, company["corp"], y["year"], y["url"],
                                values["revenue_krw"], values["op_profit_krw"])
                if record:
                    yield record


def annual(accounts, name, year, url, revenue, profit):
    if not re.fullmatch(re.escape(financial.FILING)+r"\d{14}", url) or not all(
            type(n) is int for n in (year,revenue,profit)):
        return None
    receipt = url[-14:]
    day = datetime.strptime(receipt[:8], "%Y%m%d").date().isoformat()
    if day > date.today().isoformat():
        return None
    accounts.extend((name,year,metric,amount,"KRW",url,receipt)
                    for metric,amount in zip(financial.METRICS[:2],(revenue,profit)))
    return ("OpenDART", day, f"{name} {year}년 연결 실적",
            f"매출 {revenue/10**12:,}조 원, 영업이익 {profit/10**12:,}조 원",url)


def dart(ledger):
    from .backfill import collect_filings
    from .financial import registry, FILING
    from datetime import timedelta
    archive = hydrate.RUNTIME/"corpCode.zip"
    codes = registry(archive.stat().st_mtime if archive.is_file() else 0)
    today = date.today()
    rows, accounts, gaps = collect_filings(codes, today-timedelta(days=179), today, set())
    for _, year, name, values in accounts:
        revenue, receipt = values["매출액"]
        profit, other = values["영업이익"]
        if receipt == other:
            record = annual(ledger,name,year,FILING+receipt,revenue,profit)
            if record:
                yield record
    for row, _ in rows:
        yield "OpenDART", row["published_at"], row["title"], "", row["url"]
    if gaps:
        print("DART gaps", len(gaps), flush=True)


def exa(year):
    from .backfill import QUERIES, EXCLUDED
    for query in QUERIES:
        payload = dict(query=query, category="news", numResults=10, excludeDomains=EXCLUDED,
                       startPublishedDate=f"{year}-01-01T00:00:00Z", endPublishedDate=f"{year}-12-31T23:59:59Z")
        r = requests.post("https://api.exa.ai/search", headers={"x-api-key":hydrate.KEYS["EXA_API_KEY"]},
                          json=payload, timeout=10, allow_redirects=False)
        r.raise_for_status()
        for hit in r.json()["results"]:
            if hit.get("publishedDate") and hit.get("title"):
                yield "Exa", hit["publishedDate"][:10], hit["title"], "", hit["url"]


def collect(job):
    fn, *args = job
    rows = []
    try:
        rows.extend(fn(*args))
    except (requests.RequestException, ValueError, KeyError, OSError, subprocess.SubprocessError, dispatch.ET.ParseError) as e:
        print("gap", fn.__name__, type(e).__name__, flush=True)
    return rows


def identity(row):
    provider, day, title, _, url = row
    try:
        hydrate.validate(url)
        if len(day) != 4:
            date.fromisoformat(day)
        if research.mirror(url) or not FIRST <= int(day[:4]) <= date.today().year or day > date.today().isoformat():
            return None
        # One wiki page contains many separate events. Repeated FOMC titles describe different meetings.
        return json.dumps(dispatch.url_key(url) if provider!="위키백과" else [day,title],ensure_ascii=False)
    except ValueError:
        return None


def public_snapshot(conn, runtime, generation):
    rows = conn.execute("""SELECT rowid,provider,day,title,excerpt,url,vector
                           FROM records WHERE model=? ORDER BY rowid""", (vectors.MODEL,)).fetchall()
    digest = hashlib.sha256(vectors.MODEL.encode())
    for row in rows:
        digest.update(json.dumps(row[:-1], ensure_ascii=False).encode())
        digest.update(row[-1])
    return rows, runtime/f"public_journal.lean-{generation}-{digest.hexdigest()}.sqlite3"


def publish_vault(runtime):
    from . import lean_vault

    with closing(sqlite3.connect((runtime/DB).as_uri()+"?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        generation = conn.execute("SELECT generation FROM revision").fetchone()[0]
        rows, target = public_snapshot(conn, runtime, generation)
    if not rows:
        raise ValueError("공개 색인에 현재 모델의 기록이 없습니다.")
    records = (dict(id=i, provider=p, day=d, title=t, excerpt=e, url=u, vector=v)
               for i,p,d,t,e,u,v in rows)
    try:
        lean_vault.build(target, records)
    except FileExistsError:
        lean_vault.prepare_roles(target, expected=rows)
    return target


def index(conn, rows, cache, accounts=()):
    conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS records(key TEXT PRIMARY KEY,provider TEXT,day TEXT,title TEXT,excerpt TEXT,url TEXT,
          model TEXT,vector BLOB,UNIQUE(day,title));
        CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(title,excerpt,tokenize='unicode61');
        CREATE TABLE IF NOT EXISTS revision(generation INTEGER NOT NULL);
        INSERT INTO revision SELECT 0 WHERE NOT EXISTS(SELECT 1 FROM revision);
        CREATE TABLE IF NOT EXISTS corp_financials(issuer TEXT,fiscal_year INTEGER,metric TEXT,amount INTEGER,
          currency TEXT,filing_url TEXT,receipt TEXT,PRIMARY KEY(issuer,fiscal_year,metric));
    """)
    with conn:
        conn.executemany("""INSERT INTO corp_financials VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(issuer,fiscal_year,metric) DO UPDATE SET
            amount=excluded.amount,filing_url=excluded.filing_url,receipt=excluded.receipt
            WHERE excluded.receipt>=corp_financials.receipt""", accounts)
    known = {r[0]:r[1:] for r in conn.execute("SELECT key,provider,day,title,excerpt,model FROM records")}
    changed = {}
    seen = set()
    for row in rows:
        key = identity(row)
        if not key or not row[2].strip() or key in seen:
            continue
        seen.add(key)
        if known.get(key)!=(*row[:4],vectors.MODEL):
            changed[key] = row
    items = list(changed.items())
    batch = 32  # Same inference memory envelope as press_vectors.index_press.
    for offset in range(0,len(items),batch):
        part = items[offset:offset+batch]
        embeddings = list(vectors.encoder(cache).embed([r[2]+"\n"+r[3][:600] for _,r in part],batch_size=batch))
        with conn:
            conn.execute("UPDATE revision SET generation=generation+1")
            for (key,row), vector in zip(part,embeddings,strict=True):
                record = conn.execute("""INSERT INTO records VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(key) DO UPDATE SET provider=excluded.provider,day=excluded.day,title=excluded.title,excerpt=excluded.excerpt,url=excluded.url,
                    model=excluded.model,vector=excluded.vector
                    ON CONFLICT(day,title) DO NOTHING RETURNING rowid""",
                    (key,*row,vectors.MODEL,vector.astype("<f4").tobytes())).fetchone()
                if record:
                    conn.execute("INSERT OR REPLACE INTO terms(rowid,title,excerpt) VALUES(?,?,?)",(record[0],*row[2:4]))
    return conn.execute("SELECT provider,count(*),min(day),max(day) FROM records GROUP BY provider").fetchall()


def update(full=False):
    runtime = hydrate.RUNTIME
    runtime.mkdir(exist_ok=True)
    year = date.today().year
    with (runtime/"journal-index.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        saved, live = [], []
        jobs = [(examples,saved), (fed,), (official,"https://www.federalreserve.gov/feeds/press_all.xml"),
                (official,"https://www.sec.gov/news/pressreleases.rss"),(feed,"https://www.yna.co.kr/rss/economy.xml")]
        jobs += [(feed,url) for urls in dispatch.PRESS_FEEDS.values() for url in urls]
        if full:
            # The Fed's machine-readable press archive starts in 2006.
            jobs += [(policy_archive,y) for y in range(FIRST,2006)]
        jobs += [(wiki,y) for y in range(FIRST if full else year,year+1)]
        jobs += [(tech,y) for y in range(2007 if full else year,year+1)]
        if hydrate.KEYS["OPENDART_API_KEY"]:
            jobs.insert(0,(dart,live))
        if hydrate.KEYS["EXA_API_KEY"]:
            jobs += [(exa,y) for y in range(FIRST if full else year,year+1)]
        with ThreadPoolExecutor(3) as pool:
            rows = [row for group in pool.map(collect,jobs) for row in group]
        print("candidates",len(rows),flush=True)
        with closing(sqlite3.connect(runtime/DB,timeout=5)) as conn:
            print(index(conn,rows,runtime/"fastembed",saved+live),flush=True)
        print(publish_vault(runtime), flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true")
    mode.add_argument("--vault-only", action="store_true", help="기존 공개 색인만 읽어 네 역할 사본 발행")
    args = parser.parse_args()
    if args.vault_only:
        print(publish_vault(hydrate.RUNTIME))
    else:
        update(args.full)
