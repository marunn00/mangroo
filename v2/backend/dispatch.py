import html
import json
import logging
import re
import sqlite3
import subprocess
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from threading import Lock
from urllib.parse import parse_qsl, urlsplit


FEEDS = {
    "한국경제": "https://www.hankyung.com/feed/economy",
    "아시아경제": "https://www.asiae.co.kr/rss/all.htm",
    "조선비즈": "https://biz.chosun.com/arc/outboundfeeds/rss/?outputType=xml",
}
PRESS_FEEDS = {
    "한국경제": [FEEDS["한국경제"]] + ["https://www.hankyung.com/feed/" + section
             for section in ("finance", "it", "international", "realestate", "politics", "society")],
    "아시아경제": [FEEDS["아시아경제"]] + ["https://www.asiae.co.kr/rss/" + section + ".htm"
             for section in ("economy", "stock", "realestate", "world", "politics", "society")],
    "경향신문": ["https://www.khan.co.kr/rss/rssdata/" + section + ".xml"
             for section in ("total_news", "economy_news", "kh_world")],
    "전자신문": [f"https://rss.etnews.com/Section{section}.xml" for section in (901, 902, 903, 904)],
}
press_lock = Lock()
KST = timezone(timedelta(hours=9))
STOP = set("속보 단독 종합 올해 내년 지난해 국내 한국 미국 시장 기업 산업 정부 전망 예상 가능성 추진 검토 계획 발표 관련 신규 사상 최대 최근 증가 감소 상승 하락 확대 규모 투자 실적 매출 영업이익 주가 분기".split())
SIGNAL = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%p?|조원?|억원?|만원|원|달러|bp|건|대|주(?!년)|톤|배)"
    r"|체결|수주|승인|허가|가결|부결|확정|시행|착공|준공|가동|양산|출시|철회|취소|중단|해지|동결|인하|인상"
    r"|흑자전환|적자전환|분기보고서|반기보고서|사업보고서|잠정실적|주요사항보고서", re.I)


def url_key(url):
    p = urlsplit(url)
    query = sorted((k, v) for k, v in parse_qsl(p.query)
                   if not k.startswith("utm_") and k not in ("ref", "fbclid", "gclid"))
    return (p.hostname or "").removeprefix("www.").removeprefix("m."), p.path.rstrip("/"), query


def _words(title):
    return re.findall(r"[가-힣a-z0-9]+", title.casefold())


def duplicate(candidate: dict, previous: list[dict]) -> bool:
    key = url_key(candidate["url"])
    words = _words(candidate["title"])
    tokens = set(words)
    for row in previous:
        if candidate["url"] and key == url_key(row.get("url") or ""):
            return True
        other = _words(row["title"])
        if tokens and (len(tokens.intersection(other)) / len(tokens.union(other)) >= .72
                       or SequenceMatcher(None, "".join(words), "".join(other)).ratio() >= .88):
            return True
    return False


def _when(value):
    try:
        dt = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(KST) if dt.tzinfo else dt.replace(tzinfo=KST)


def _plain(text):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", text)).split())


def _rss(url):
    raw = subprocess.run(
        ["curl", "-q", "-fsS", "--max-time", "5", "--max-filesize", "1000000", url],
        capture_output=True, check=True, timeout=6).stdout
    if b"<!DOCTYPE" in raw:
        raise ValueError("Unexpected RSS doctype")
    rows = []
    host = url_key(url)[0].removeprefix("rss.")
    for item in ET.fromstring(raw).findall("./channel/item")[:120]:
        title = _plain(item.findtext("title", ""))
        link = item.findtext("link", "").strip()
        try:
            p = urlsplit(link)
            if (not title or len(title) > 300 or p.scheme != "https" or p.username is not None
                    or p.port not in (None, 443) or re.search(r"[\\%\s]", p.netloc)
                    or not ("." + (p.hostname or "")).endswith("." + host)):
                continue
            stamp = item.findtext("pubDate")
            dt = parsedate_to_datetime(stamp) if stamp else _when(item.findtext("{*}date"))
            if dt and dt.tzinfo:
                excerpt = _plain(item.findtext("description", ""))[:300]
                rows.append(dict(title=title, url=link, published_at=dt.astimezone(KST).isoformat(), excerpt=excerpt))
        except (ValueError, TypeError, OverflowError):
            continue
    if not rows:
        raise ValueError("No dated RSS entries")
    return rows


def _database():
    from .synthesize import RUNTIME
    return RUNTIME / "v2.sqlite3"


STATEMENT = re.compile(
    r"(?<![가-힣A-Za-z])(한국은행|한은(?!행)|금융통화위원회|금통위|국가데이터처|통계청|관세청|산업통상부|산업통상자원부|"
    r"금융위원회|금융감독원|한국거래소|대한상공회의소|대한상의|한국개발연구원|KDI)"
    r"(?:에 따르면|(?:은|는|이|가|에서|의)?\s+(?:[^.!?\n]|\d\.\d)*?(?:발표|따르면|밝혔|결정|의결|공개|집계|승인|시행|말했다))")
DISCLOSURE = re.compile(r"공시(?:했다|하였다|한 바|에 따르면|를 통해)")
ECONOMIC = re.compile(
    r"물가|금리|수출|수입액|무역수지|경상수지|환율|산업생산|산업활동|고용률|실업률|경제성장|"
    r"성장률|국내총생산|대출|연체율|가계부채|반도체|배터리|철강|석유화학|설비투자|규제|관세|"
    r"산업기술인력|상장|유상증자|출자|매출액|영업이익|당기순이익|공급계약|인수|설비|장비 도입|자금이체|비정상이체")
MEASURE = re.compile(r"(?<![\d.,])[-+]?\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%[pP]?|조\s*원|억\s*원|달러|bp|만\s*명)|동결|인하|인상|의결|시행|승인")


def _press_topic(title, excerpt):
    topics = set(ECONOMIC.findall(title))
    values = {value.replace(" ", "") for value in MEASURE.findall(title)}
    if not topics or not values:
        return None
    for line in re.split(r"(?<=[!?。])|(?<!\d)\.|\.(?!\d)|\n", excerpt):
        if values.intersection(value.replace(" ", "") for value in MEASURE.findall(line)):
            for topic in ECONOMIC.findall(line):
                if topic in topics:
                    return topic
    return None


def _admit(conn, title, url, publisher, date, excerpt, rowid=None):
    topic = _press_topic(title, excerpt)
    if not topic:
        return
    if DISCLOSURE.search(excerpt):
        source = "공시 인용"
    elif statement := STATEMENT.search(excerpt):
        source = statement[1] + " 언급"
    else:
        return
    reason = f"제목과 발췌에 ‘{topic}’ 관련 수치나 결정이 같이 나오며 발췌에 {source}이 있습니다. 원자료와는 아직 대조하지 않았습니다."
    inserted = conn.execute("""INSERT OR IGNORE INTO press
        (rowid,url_key,headline,title,url,publisher,date,excerpt,reason,topic) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (rowid, json.dumps(url_key(url)), "".join(_words(title)), title, url, publisher, date, excerpt, reason, topic))
    if inserted.rowcount:
        conn.execute("INSERT INTO press_fts(rowid,title,excerpt) VALUES(?,?,?)",
                     (inserted.lastrowid, _characters(title), _characters(excerpt)))


def _prepare_press(conn):
    if conn.execute("PRAGMA user_version").fetchone()[0] >= 2:
        return
    conn.execute("BEGIN IMMEDIATE")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= 2:
        conn.commit()
        return
    legacy = conn.execute("SELECT 1 FROM sqlite_master WHERE name='press'").fetchone()
    archive = "press_provisional" if version == 1 else "press_original"
    if legacy:
        conn.execute(f"ALTER TABLE press RENAME TO {archive}")
        conn.execute(f"ALTER TABLE press_fts RENAME TO {archive}_fts")
    conn.execute("""CREATE TABLE press(
        url_key TEXT PRIMARY KEY, headline TEXT NOT NULL, title TEXT NOT NULL,
        url TEXT NOT NULL, publisher TEXT NOT NULL, date TEXT NOT NULL, excerpt TEXT NOT NULL,
        reason TEXT NOT NULL, topic TEXT NOT NULL, date_day TEXT AS (substr(date,1,10)), UNIQUE(publisher, headline, date_day))""")
    conn.execute("CREATE INDEX press_v2_date ON press(date DESC)")
    conn.execute("CREATE VIRTUAL TABLE press_fts USING fts5(title,excerpt,content='')")
    if legacy:
        for row in conn.execute(f"SELECT title,url,publisher,date,excerpt,rowid FROM {archive}"):
            _admit(conn, *row)
    conn.execute("PRAGMA user_version=2")
    conn.commit()


@contextmanager
def _press_db():
    path = _database().with_name("public-press.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=.5)) as conn, conn:
        conn.row_factory = sqlite3.Row
        _prepare_press(conn)
        yield conn


def _characters(text):
    # Index individual syllables for Korean substring phrases, including two-syllable terms.
    return " gap ".join(" ".join(word) for word in _words(text))


def sync_press():
    if not press_lock.acquire(blocking=False):
        return
    try:
        batches = []
        feeds = [(name, url) for name, urls in PRESS_FEEDS.items() for url in urls]
        with ThreadPoolExecutor(len(feeds)) as pool:
            jobs = [(name, url, pool.submit(_rss, url)) for name, url in feeds]
            for name, url, job in jobs:
                try:
                    batches.append((name, job.result()))
                except (OSError, subprocess.SubprocessError, ET.ParseError, ValueError, LookupError):
                    logging.getLogger(__name__).warning("공개 뉴스 수집 실패: %s", url)
        if not batches:
            raise OSError("공개 뉴스에 연결할 수 없습니다. 저장된 기사는 계속 검색할 수 있습니다.")
        now = datetime.now(KST)
        with _press_db() as conn:
            for name, rows in batches:
                for row in rows:
                    title, url, published = row["title"], row["url"], row["published_at"]
                    if _when(published) > now or not re.search("[가-힣]", title):
                        continue
                    _admit(conn, title, url, name, published, row["excerpt"])
    finally:
        press_lock.release()


def search_press(q="", limit=30, *, through=None, front=False):
    terms = list(dict.fromkeys(_words(q)))
    with _press_db() as conn:
        conn.execute("BEGIN")
        total = conn.execute("SELECT count(*) FROM press").fetchone()[0]
        params = []
        table = "press p"
        order = "p.date DESC,p.rowid DESC"
        if terms:
            table += " JOIN press_fts ON press_fts.rowid=p.rowid WHERE press_fts MATCH ?"
            joiner = " OR " if through else " AND "
            params.append(joiner.join('"' + " ".join(word) + '"' for word in terms))
            order = "bm25(press_fts,5,1)," + order
            if through:
                table += " AND p.date_day<=?"
                params.append(through)
        elif q.strip():
            return dict(total=total, matched=0, items=[])
        matched = conn.execute("SELECT count(*) FROM " + table, params).fetchone()[0] if terms else total
        rows = conn.execute("SELECT p.title,p.url,p.publisher,p.date_day AS date,p.excerpt,p.reason,p.topic FROM " + table
                            + " ORDER BY " + order, params)
        items, topics = [], set()
        for row in rows:
            if front:
                topic = row["topic"]
                if topic in topics:
                    continue
                topics.add(topic)
            items.append({key: row[key] for key in row.keys() if key != "topic"})
            if len(items) == limit:
                break
        return dict(total=total, matched=matched, items=items)


def _local(path, since):
    end = time.monotonic() + 1
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.5)) as conn:
        conn.set_progress_handler(lambda: time.monotonic() > end, 1000)
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='historical_corpus'").fetchone():
            return None
        rows = conn.execute("""SELECT url,title,published_at,domain,channel FROM historical_corpus
            WHERE channel IN ('dart','cross') AND published_at > ? AND url LIKE 'https://%'
            ORDER BY published_at DESC, url LIMIT 300""", (since,))
        return [dict(url=url, title=title, published_at=date, outlet="전자공시" if kind == "dart" else domain)
                for url, title, date, domain, kind in rows]


def _terms(title):
    words = {re.sub(r"(?<=..)(?:에서|으로|의|가|을|를|에|이|는|은|과|와)$", "", w)
             for w in _words(title) if len(w) >= 2 and not w[0].isdigit()}
    return words - STOP - {w for w in words if SIGNAL.fullmatch(w)}


def _signals(text):
    return set(SIGNAL.findall(re.sub(r"[\s,]", "", text.casefold())))


def collect(articles: list[dict]) -> dict:
    result = {"items": [], "failed": [], "checked": []}
    now = datetime.now(KST)
    sources = [(a, dt) for a in articles if (dt := _when(a.get("published_at"))) and dt < now]
    if not sources:
        return result
    rows = []
    with ThreadPoolExecutor(len(FEEDS) + 1) as pool:
        jobs = {name: pool.submit(_rss, url) for name, url in FEEDS.items()}
        path = _database()
        if path.is_file():
            jobs["공시·보도 자료"] = pool.submit(_local, path, min(dt.date() for _, dt in sources).isoformat())
        for name, job in jobs.items():
            try:
                batch = job.result()
            except (OSError, subprocess.SubprocessError, sqlite3.Error, ET.ParseError, ValueError, LookupError):
                result["failed"].append(name)
                continue
            if batch is not None:
                result["checked"].append(name)
                rows.extend({"outlet": name, **row} for row in batch)

    candidates = [(dt, row, _terms(row["title"]), _signals(row["title"])) for row in rows
                  if (dt := _when(row["published_at"])) and dt <= now]
    candidates.sort(key=lambda item: item[0], reverse=True)
    for source, start in sources:
        terms = _terms(source["title"])
        known = _signals(source["title"]) | _signals(source.get("text") or "")
        selected = []
        for dt, row, words, signals in candidates:
            if dt <= start or (len(source["published_at"]) == 10 and dt.date() == start.date()):
                continue
            common = terms & words
            new = sorted(signals - known)
            if not new or (len(common) < 2 and not (row["outlet"] == "전자공시" and common)):
                continue
            if duplicate(row, [source, *selected]):
                continue
            shared = "·".join(sorted(common)[:2])
            selected.append(dict(row, article_id=source["id"],
                                 reason=f"후속 후보 · 공통어 {shared} · 새 제목 단서 ‘{new[0]}’"))
        result["items"].extend(selected)
    return result
