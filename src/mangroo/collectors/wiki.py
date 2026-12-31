"""Wikipedia REST summary and Wikidata aliases. Offline never opens a socket."""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any, Callable

from mangroo.collectors.http_gate import fetch_url
from mangroo.collectors.rss import gate_not_modified, gate_text
from mangroo.config import FETCH_TIMEOUT_SEC

# Wikimedia blocks clients with no identifying agent.
WIKI_USER_AGENT = "MANGROO/0.1 (local research; +https://marunn00.github.io/mangroo/)"


def wiki_headers() -> dict[str, str]:
    """Live Wikimedia calls must identify this client or they are rejected."""
    return {
        "User-Agent": WIKI_USER_AGENT,
        "Api-User-Agent": WIKI_USER_AGENT,
    }


def _offline_extract(title: str, lang: str) -> str:
    if lang == "ko":
        return f"{title}에 대한 오프라인 로컬 색인이다. 네트워크를 열지 않는다."
    return f"Offline local index for {title}. This fallback does not open a socket."


def _as_json(fixture: Any) -> Any:
    if isinstance(fixture, (dict, list)):
        return fixture
    if isinstance(fixture, bytes):
        return json.loads(fixture.decode("utf-8"))
    return json.loads(fixture)


def wiki_summary(
    title: str,
    *,
    lang: str = "ko",
    offline: bool = True,
    fixture: dict[str, Any] | bytes | str | None = None,
    fetcher: Callable[..., Any] | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> dict[str, Any]:
    """REST page summary. Live URL is /api/rest_v1/page/summary/{title}."""
    if blocked_wiki_query(title):
        raise ValueError("blocked wiki query")
    if offline and fixture is None:
        return _accept_wiki_page(title, {
            "title": title,
            "lang": lang,
            "extract": _offline_extract(title, lang),
            "description": "",
            "url": f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}",
            "offline": True,
        })

    if fixture is not None:
        data = _as_json(fixture)
    else:
        url = (
            f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/"
            f"{urllib.parse.quote(title, safe='')}"
        )
        resp = fetch_url(url, timeout=timeout, headers=wiki_headers(), fetcher=fetcher, source_id="wiki", attempts=1)
        if gate_not_modified(resp):
            return _accept_wiki_page(title, {
                "title": title,
                "lang": lang,
                "extract": "",
                "description": "",
                "url": url,
                "offline": False,
            })
        err = getattr(resp, "error", None)
        text = gate_text(resp)
        if err and not text:
            raise RuntimeError(str(err))
        data = json.loads(text or "{}")
    if isinstance(data, dict) and data.get("type") == "disambiguation":
        raise ValueError("Ambiguous Wikipedia page")

    desktop: dict[str, Any] = {}
    content_urls = data.get("content_urls") if isinstance(data, dict) else None
    if isinstance(content_urls, dict) and isinstance(content_urls.get("desktop"), dict):
        desktop = content_urls["desktop"]
    return _accept_wiki_page(title, {
        "title": str(data.get("title") or "") if isinstance(data, dict) else "",
        "lang": lang,
        "extract": str(data.get("extract") or "") if isinstance(data, dict) else "",
        "description": str(data.get("description") or "") if isinstance(data, dict) else "",
        "url": str(desktop.get("page") or ""),
        "published_at": str(data.get("timestamp") or "") if isinstance(data, dict) else "",
        "offline": False,
    })


def _aliases_from_payload(data: Any, entity_id: str) -> list[str]:
    if isinstance(data, list):
        return [str(item) for item in data]
    if not isinstance(data, dict):
        return []
    entities = data.get("entities")
    if isinstance(entities, dict):
        entity = entities.get(entity_id) or {}
    else:
        entity = data.get(entity_id) or data
    if not isinstance(entity, dict):
        return []
    found: list[str] = []
    aliases = entity.get("aliases")
    if isinstance(aliases, dict):
        for values in aliases.values():
            if not isinstance(values, list):
                continue
            for item in values:
                if isinstance(item, str):
                    found.append(item)
                elif isinstance(item, dict) and item.get("value"):
                    found.append(str(item["value"]))
    elif isinstance(aliases, list):
        found.extend(str(item) for item in aliases)
    labels = entity.get("labels")
    if isinstance(labels, dict):
        for item in labels.values():
            if isinstance(item, dict) and item.get("value"):
                found.append(str(item["value"]))
            elif isinstance(item, str):
                found.append(item)
    seen: set[str] = set()
    unique: list[str] = []
    for name in found:
        if name in seen:
            continue
        seen.add(name)
        unique.append(name)
    return unique


def wikidata_aliases(
    entity_id: str,
    *,
    offline: bool = True,
    fixture: dict[str, Any] | bytes | str | list[str] | None = None,
    fetcher: Callable[..., Any] | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> list[str]:
    """Alias list. Live uses wikidata wbgetentities. Offline returns the fixture list."""
    if fixture is not None:
        return _aliases_from_payload(_as_json(fixture), entity_id)
    if offline:
        return []

    params = urllib.parse.urlencode(
        {
            "action": "wbgetentities",
            "ids": entity_id,
            "props": "aliases|labels",
            "format": "json",
        }
    )
    url = f"https://www.wikidata.org/w/api.php?{params}"
    resp = fetch_url(url, timeout=timeout, headers=wiki_headers(), fetcher=fetcher, source_id="wikidata")
    if gate_not_modified(resp):
        return []
    err = getattr(resp, "error", None)
    text = gate_text(resp)
    if err and not text:
        raise RuntimeError(str(err))
    return _aliases_from_payload(json.loads(text or "{}"), entity_id)


_WIKI_LINK_RE = re.compile(r"\[\[([^\[\]|#]+)(?:#[^\[\]|]*)?(?:\|([^\[\]]+))?\]\]")
_TERM_WORD_RE = re.compile(r"[0-9A-Za-z가-힣]{2,}")

_TERM_CACHE: dict[str, dict[str, Any]] = {}


def canonical_term(term: str) -> str:
    return " ".join((term or "").casefold().split())


# Metaphor and roundup words are not encyclopedia subjects. Longer stems come first.
_WIKI_BLOCKED = (
    "기상도", "청신호", "적신호", "제자리", "키워드", "11개", "10대", "올해", "내년",
    "날씨", "먹구름", "구름", "비구름", "안갯속", "한파", "눈비", "맑은", "흐릴",
    "기상", "맑음", "흐림", "안개", "껑충", "전망", "예상", "업종", "이전", "지방", "TF", "순위", "계단",
)
_WIKI_INFLECTIONS = (
    "에서는", "에서도", "으로는", "에는", "에서", "에게", "으로", "까지", "부터",
    "처럼", "보다", "마다", "밖에", "조차", "이라도", "라는", "이라는",
    "했다", "됐다", "하며", "되며", "하는", "되는", "했던", "됐던", "한다", "된다",
    "은", "는", "이", "가", "을", "를", "와", "과", "의", "에", "로", "도", "만",
    "별", "들", "한", "된", "할", "될", "함", "됨", "음", "임", "다", "고", "며", "게",
    "아", "어", "여", "었", "았", "였",
)
_WIKI_RESIDUE = frozenset({"", "ㄴ", "ㄹ", "은", "는", "음", "임", "다", "고", "게", "아", "어", "여", "며"})
_WIKI_STEMS = (("맑", "맑음"), ("흐리", "흐림"), ("흐려", "흐림"), ("흐린", "흐림"))


def _wiki_forms(token: str) -> list[str]:
    """Surface form plus a few inflection strips. Compounds such as 11개월 stay intact."""
    current = canonical_term(token).replace(" ", "")
    forms = []
    for _ in range(4):
        if not current or current in forms:
            break
        forms.append(current)
        nxt = current
        for ending in _WIKI_INFLECTIONS:
            if current.endswith(ending) and len(current) - len(ending) >= 2:
                nxt = current[: -len(ending)]
                break
        if nxt == current:
            break
        current = nxt
    return forms


def blocked_wiki_query(term: str) -> bool:
    """True for weather-metaphor and roundup queries, including spaced and inflected forms."""
    raw = canonical_term(term)
    if not raw:
        return True
    blocked = {item.casefold() for item in _WIKI_BLOCKED}
    exact_only = {"11개", "10대", "이전", "지방", "tf", "순위", "계단"}
    parts = re.findall(r"[0-9A-Za-z가-힣]+", raw)
    if not parts:
        return True
    for part in parts:
        if re.match(r"^(?:기상도|맑음|흐림|먹구름|올해|내년)", part):
            return True
        for form in _wiki_forms(part):
            folded = form.casefold()
            if folded in blocked:
                return True
            for stem, canon in _WIKI_STEMS:
                if folded == stem or (folded.startswith(stem) and folded[len(stem):] in _WIKI_RESIDUE):
                    return True
                if canon.casefold() == folded:
                    return True
            for word in blocked:
                if word in exact_only or len(word) < 2 or folded == word:
                    continue
                if folded.endswith(word):
                    return True
    return False


def _overlap_nouns(query: str) -> list[str]:
    """Nouns from the query plus Korean and English encyclopedia aliases."""
    head = query.replace("_", " ").split(" (")[0].strip()
    return list(dict.fromkeys(name.split(" (")[0].casefold() for name in (head, *entity_titles(head))
                              if name and not blocked_wiki_query(name)))


def wiki_page_overlaps(query: str, title: str, summary: str) -> bool:
    """The page must mention the query or its Korean/English alias, not a metaphor."""
    if blocked_wiki_query(query):
        return False
    blob = f"{title}\n{summary}".replace("_", " ").casefold()
    return any(re.search(rf"(?<![a-z]){re.escape(noun)}(?![a-z])", blob) if noun.isascii()
               else noun in blob for noun in _overlap_nouns(query))


def _accept_wiki_page(query: str, page: dict[str, Any]) -> dict[str, Any]:
    title = str(page.get("title") or "")
    if blocked_wiki_query(title) or not wiki_page_overlaps(query, title, str(page.get("extract") or "")):
        raise ValueError("wiki page misses the query")
    return page


# Tests replace this with a fake fetcher. Production leaves it empty and uses the HTTP gate.
term_fetcher: Callable[..., Any] | None = None


def clear_term_cache() -> None:
    """Drop remembered cards. Tests use this so one lookup cannot leak into the next."""
    _TERM_CACHE.clear()


def _link_label(target: str, label: str) -> str:
    text = (label or target).strip()
    if ":" in target and not label:
        return ""
    return text


def related_from_extract(extract: str, term: str, *, limit: int = 3) -> list[dict[str, str]]:
    """Related terms come only from the returned extract. Nothing is invented."""
    key = canonical_term(term)
    found: list[dict[str, str]] = []
    seen = {key}
    links = list(_WIKI_LINK_RE.finditer(extract or ""))
    if links:
        candidates = [_link_label(match.group(1), match.group(2) or "") for match in links]
    else:
        candidates = _TERM_WORD_RE.findall(extract or "")
    for item in candidates:
        item_key = canonical_term(item)
        if not item_key or item_key in seen or blocked_wiki_query(item):
            continue
        seen.add(item_key)
        found.append(
            {
                "term": item.strip(),
                "url": f"https://ko.wikipedia.org/wiki/{urllib.parse.quote(item.strip().replace(' ', '_'))}",
                "reason": "이번 요약에 실제로 나온 용어입니다.",
            }
        )
        if len(found) >= limit:
            break
    return found


def lookup_term(term: str, *, cache=None, **kwargs: Any) -> dict[str, Any]:
    key = canonical_term(term)
    if not key:
        raise ValueError("term is required")
    if blocked_wiki_query(term):
        raise ValueError("blocked wiki query")
    if cache is None:
        cache = _TERM_CACHE
    cached = cache.get(key)
    if cached is not None:
        _accept_wiki_page(term, cached)
        return {**cached, "next": [item for item in cached["next"] if canonical_term(item["term"]) not in cache]}
    kwargs.setdefault("offline", False)
    if term_fetcher is not None and "fetcher" not in kwargs:
        kwargs["fetcher"] = term_fetcher
    summary = wiki_summary(term.strip(), **kwargs)
    card = {
        "term": term.strip(),
        "title": summary.get("title") or term.strip(),
        "extract": summary.get("extract") or "",
        "description": summary.get("description") or "",
        "url": summary.get("url") or "",
        "offline": bool(summary.get("offline", False)),
        "next": related_from_extract(str(summary.get("extract") or ""), term.strip()),
    }
    if not card["extract"]:
        raise RuntimeError("Empty wiki extract")
    cache[key] = card
    return {**card, "next": [item for item in card["next"] if canonical_term(item["term"]) not in cache]}


_ENTITY_ALIASES: dict[str, tuple[str, ...]] = {
    "일론 머스크": ("일론 머스크", "Elon Musk"),
    "머스크": ("일론 머스크", "Elon Musk"),
    "elon musk": ("Elon Musk", "일론 머스크"),
    "xai": ("xAI",),
    "그록": ("그록 (챗봇)", "Grok (chatbot)"),
    "grok": ("그록 (챗봇)", "Grok (chatbot)"),
    "오픈ai": ("오픈AI", "OpenAI"),
    "openai": ("OpenAI", "오픈AI"),
    "반도체": ("반도체", "Semiconductor"),
    "semiconductor": ("Semiconductor", "반도체"),
    "석화": ("석유화학", "Petrochemical"),
    "석유화학": ("석유화학", "Petrochemical"),
    "철강": ("철강", "Steel"),
    "한국은행": ("한국은행", "Bank of Korea"),
    "한은": ("한국은행", "Bank of Korea"),
    "테슬라": ("테슬라 (기업)", "Tesla, Inc."),
    "엔비디아": ("엔비디아", "Nvidia"),
    "삼성전자": ("삼성전자", "Samsung Electronics"),
    "인공지능": ("인공지능", "Artificial intelligence"),
    "ai": ("인공지능", "Artificial intelligence"),
    "클로드": ("클로드 (언어 모델)", "Claude (language model)"),
    "제미나이": ("제미나이 (챗봇)", "Gemini (chatbot)"),
}


def entity_titles(entity: str) -> tuple[str, str]:
    key = canonical_term(entity)
    choices = _ENTITY_ALIASES.get(key.split(" (")[0], (entity,))
    ko = next((item for item in choices if not item.isascii()), choices[0])
    en = next((item for item in choices if item.isascii()), choices[0])
    return ko, en


def fetch_wiki_card_live(
    entity: str,
    *,
    timeout: float = 2.5,
    fetcher: Callable[..., Any] | None = None,
) -> dict[str, Any] | None:
    """Fetch live Wikipedia REST v1 summary (ko first, fallback en) within timeout cap."""
    if blocked_wiki_query(entity):
        return None
    deadline = time.monotonic() + min(timeout, 2.5)
    ko, en = entity_titles(entity)
    for lang, title in (("ko", ko), ("en", en)):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            summary = wiki_summary(title.replace(" ", "_"), lang=lang, offline=False,
                                   fetcher=fetcher, timeout=remaining)
        except Exception:
            continue
        extract = str(summary.get("extract") or "").strip()
        url = str(summary.get("url") or "").strip()
        page_title = str(summary.get("title") or title)
        if blocked_wiki_query(page_title) or not wiki_page_overlaps(entity, page_title, extract):
            continue
        if extract and url.startswith(f"https://{lang}.wikipedia.org/wiki/"):
            return {**summary, "extract": extract[:320], "authority_tier": "T4",
                    "next": related_from_extract(extract, str(summary.get("title") or title))}
    return None


def search_wikipedia_live(
    entities: list[str],
    *,
    timeout: float = 2.5,
    limit: int = 3,
    fetcher: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Fetch up to `limit` live Wikipedia cards in parallel within `timeout`."""
    unique: list[str] = []
    seen_keys: set[str] = set()
    for ent in entities:
        key = canonical_term(ent)
        if not key or key in seen_keys or blocked_wiki_query(ent):
            continue
        seen_keys.add(key)
        unique.append(ent.strip())
        if len(unique) >= max(1, limit):
            break
    if not unique:
        return []
    pool = ThreadPoolExecutor(max_workers=min(3, len(unique)))
    try:
        jobs = [pool.submit(fetch_wiki_card_live, ent, timeout=timeout, fetcher=fetcher) for ent in unique]
        done, _ = wait(jobs, timeout=min(timeout, 2.5))
        cards = {}
        for job in jobs:
            if job in done and not job.exception() and (card := job.result()):
                cards.setdefault(card["url"], card)
        return list(cards.values())
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
