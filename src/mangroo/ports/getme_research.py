"""Wikipedia research and the lazy term card. Fetches go through the HTTP gate."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from contextlib import contextmanager
from urllib.parse import quote, urlencode, urlsplit

from mangroo.collectors.http_gate import fetch_url
from mangroo.collectors.wiki import wiki_headers
from mangroo.ports.getme_text import article_text, clip, personalize, strings, trim, words
from mangroo.security import SecurityError, validate_url

CARD_LIMIT = 1500

DEMO = {
    "태양광": "햇빛을 에너지원으로 이용하는 방식입니다. 발전량은 일사량과 날씨에 따라 달라집니다.",
    "발전": "다른 형태의 에너지를 전기 에너지로 바꾸는 과정입니다.",
    "에너지": "물체나 계가 일을 할 수 있는 능력입니다.",
    "전력": "단위 시간에 전달되거나 소비되는 전기 에너지입니다.",
    "환경": "사람이나 생물을 둘러싼 자연과 생활 조건을 가리킵니다.",
}

_NEXT = ["역사", "사회", "과학", "경제", "문화", "환경", "기술"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cache(id TEXT PRIMARY KEY, value TEXT, created REAL);
CREATE TABLE IF NOT EXISTS embeddings(id TEXT PRIMARY KEY, vector TEXT);
CREATE TABLE IF NOT EXISTS profile(id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS notes(claim TEXT, note TEXT, url TEXT);
CREATE TABLE IF NOT EXISTS visits(name TEXT PRIMARY KEY);
"""


def prepare(db) -> None:
    db.executescript(_SCHEMA)


def safe_url(url: str) -> str:
    """Validated http(s) URL, or ''. Does not resolve DNS. Live DNS stays in the gate."""
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\x7f\\]", url):
        return ""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return ""
        if parts.username is not None or parts.password is not None or parts.port == 0:
            return ""
        return validate_url(url, resolve_dns=False)
    except (SecurityError, ValueError):
        return ""


def counter_query(topic: str) -> str:
    return f"{topic} 한계 반론"


def wiki(title: str) -> str:
    return safe_url("https://ko.wikipedia.org/wiki/" + quote(title, safe=""))


def _encode(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _digest(value) -> str:
    return hashlib.sha256(_encode(value)).hexdigest()


def _hashed(text: str) -> list[int]:
    vector = [0] * 256
    for word in re.findall(r"\w+", text.casefold()):
        vector[int(_digest(word)[:2], 16)] += 1
    return vector


def _cosine(left, right) -> float:
    norm = math.hypot(*left) * math.hypot(*right)
    return sum(x * y for x, y in zip(left, right)) / norm if norm else 0


def _read_profile(db):
    row = db.execute("SELECT value FROM profile").fetchone()
    profile = (
        json.loads(row[0])
        if row
        else dict(interest="", depth="보통", tone="다정하게", recent=[], disputes=0)
    )
    profile.setdefault("style", "")
    return profile


def _change(db, click=None):
    if db.in_transaction:
        db.commit()
    db.execute("BEGIN IMMEDIATE")
    try:
        profile = _read_profile(db)
        if click:
            db.execute("INSERT OR IGNORE INTO visits VALUES(?)", (click,))
            profile["recent"] = list(dict.fromkeys([clip(click, 32), *profile["recent"]]))[:4]
        while len(_encode(profile)) > 300 and profile["recent"]:
            profile["recent"].pop()
        if len(_encode(profile)) > 300:
            raise ValueError
        db.execute("INSERT OR REPLACE INTO profile VALUES(1,?)", (_encode(profile),))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return profile


def rank(_run, profile, items):
    if not items:
        return []
    titles = [clip(item["title"], 60) for item in items]
    interests = [term for term in [profile["interest"], *profile["recent"]] if term]

    def score(index):
        return sum(_cosine(_hashed(titles[index]), _hashed(term)) for term in interests)

    return [items[index] for index in sorted(range(len(items)), key=score, reverse=True)]


class Run:
    """Local stand-in for getme Run. chat stays empty unless the caller injects one."""

    def __init__(self, db, limit=CARD_LIMIT, *, online=None, fetcher=None, chat=None):
        self.db = db
        self.limit = limit
        self.fetcher = fetcher
        self._chat = chat
        self.online = _env_online() if online is None else bool(online)
        self.used = 0
        self.hits = 0
        self.errors = []
        self.latency = {}
        self.start = time.perf_counter()

    @contextmanager
    def stage(self, name):
        start = time.perf_counter()
        try:
            yield
        finally:
            self.latency[name] = round((time.perf_counter() - start) * 1000, 3)

    def finish(self, result, total):
        self.latency[total] = round((time.perf_counter() - self.start) * 1000, 3)
        return dict(
            result,
            latency_ms=self.latency,
            failures=self.errors,
            tokens={"estimated": self.used, "limit": self.limit},
            cache_hits=self.hits,
            mock=self._chat is None,
        )

    def call(self, service, identity, operation, cost=0):
        del identity, cost
        try:
            return operation()
        except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
            self.errors.append(service + ": 연결 또는 응답 오류")
            return None

    def chat(self, instruction, data, parse):
        if self._chat is None:
            return None
        return self._chat(instruction, data, parse)


def _env_online() -> bool:
    return bool(
        os.getenv("LLM_API_KEY") or os.getenv("BRAVE_API_KEY") or os.getenv("GETME_WIKI") == "1"
    )


def _read_json(run, url, headers=None):
    checked = safe_url(url)
    if not checked:
        raise ValueError
    resp = fetch_url(
        checked,
        timeout=5,
        headers=dict(headers or {}),
        fetcher=run.fetcher,
        source_id="getme",
        attempts=1,
    )
    if getattr(resp, "error", None) and not getattr(resp, "text", ""):
        raise OSError("외부 요청 실패")
    return json.loads(resp.text or "")


def wikipedia(run, query, exact=False):
    if not run.online:
        return []
    params = dict(
        action="query",
        format="json",
        formatversion=2,
        prop="extracts",
        exintro=1,
        explaintext=1,
        exchars=200,
        exlimit=3,
        redirects=1,
    )
    if exact:
        params.update(titles=query)
    else:
        params.update(generator="search", gsrsearch=query, gsrlimit=3)
    url = "https://ko.wikipedia.org/w/api.php?" + urlencode(params)

    def search():
        data = _read_json(run, url, wiki_headers())
        if "error" in data:
            raise ValueError
        pages = data.get("query", {}).get("pages", [])
        return [
            dict(title=page["title"], url=wiki(page["title"]), snippet=page["extract"][:180])
            for page in pages
            if page.get("extract")
        ]

    return run.call("위키백과", url, search) or []


def research(run, obj):
    sources = {}
    for query in obj["queries"][:2]:
        for item in wikipedia(run, query):
            sources[item["url"]] = item
    key = os.getenv("BRAVE_API_KEY") if run.online else None
    if key:
        url = "https://api.search.brave.com/res/v1/web/search?" + urlencode(
            dict(q=obj["queries"][0], count=3)
        )

        def search():
            rows = _read_json(run, url, {"X-Subscription-Token": key})["web"]["results"]
            kept = []
            for row in rows:
                checked = safe_url(row.get("url") or "")
                if not checked:
                    continue
                kept.append(
                    dict(
                        title=row["title"][:80],
                        url=checked,
                        snippet=re.sub("<[^>]*>", "", row["description"])[:180],
                    )
                )
            return kept

        for item in run.call("웹 검색", url, search) or []:
            sources[item["url"]] = item
    return list(sources.values())


def related(obj, sources):
    items = sources or [
        dict(title=entity, url=wiki(entity), snippet="위키백과에서 찾아보기") for entity in obj["entities"]
    ]
    query = counter_query(obj["queries"][0])
    return items + [
        dict(
            title=query,
            url=safe_url("https://www.google.com/search?" + urlencode({"q": query})),
            snippet="다른 관점에서 검색하기",
            perspective="other",
        )
    ]


def ingest(run, raw):
    if re.fullmatch(r"https?://\S+", raw, re.I):
        return run.call("본문", raw, lambda: page(raw, fetcher=run.fetcher))
    return trim(raw)


def page(url, *, fetcher=None):
    checked = safe_url(url)
    if not checked:
        raise ValueError
    resp = fetch_url(
        checked,
        timeout=5,
        headers=wiki_headers(),
        fetcher=fetcher,
        source_id="getme",
        attempts=1,
    )
    if getattr(resp, "error", None) and not getattr(resp, "text", ""):
        raise OSError("외부 요청 실패")
    return article_text(resp.text or "")


def card(db, entity, context, *, fetcher=None, online=None):
    prepare(db)
    run = Run(db, CARD_LIMIT, fetcher=fetcher, online=online)
    with run.stage("profile"):
        profile = _change(db, click=entity)
    with run.stage("wiki"):
        pages = wikipedia(run, entity, exact=True)
        if not pages:
            pages = wikipedia(run, entity)
        fallback = "요약이 없습니다. 위키백과에서 직접 확인해 보세요."
        if entity in DEMO:
            fallback = "예시 설명: " + DEMO[entity]
        chosen = pages[0] if pages else dict(title=entity, url=wiki(entity), snippet=fallback)
    with run.stage("card"):
        line = None
        if pages:
            line = run.chat(
                "읽기 팁 한 문장 line.",
                [profile["tone"], profile["depth"], clip(chosen["snippet"], 300)],
                lambda obj: strings([obj["line"]], 1, 100)[0],
            )
        tip = personalize(profile, line or f"‘{entity}’의 의미가 원문과 같은지 살펴보세요.")
    with run.stage("memory"):
        candidates = words(chosen["snippet"]) if pages else []
        candidates += list(context) + list(DEMO) + _NEXT
        visited = {name for name, in db.execute("SELECT name FROM visits")}
        options = [dict(title=term) for term in dict.fromkeys(candidates) if term not in visited][:8]
        hops = [item["title"] for item in rank(run, profile, options)[:5]]
    return run.finish(dict(**chosen, tip=tip, entities=hops), "card_total")
