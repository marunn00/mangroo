"""Small public-web adapters. Offline by default. Live fetches go through the HTTP gate."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt, run_with_receipt
from mangroo.collectors.http_gate import fetch_url
from mangroo.collectors.rss import canonical_index_doc, gate_not_modified, gate_text, parse_rss_xml
from mangroo.config import FETCH_TIMEOUT_SEC

GEEKNEWS_RSS = "https://news.hada.io/rss"
# The Guardian world RSS is public. A developer key is optional and not used here.
GUARDIAN_RSS = "https://www.theguardian.com/world/rss"
OPENALEX_WORKS = "https://api.openalex.org/works"
HN_ALGOLIA_SEARCH = "https://hn.algolia.com/api/v1/search"
# Public Small Web aggregate RSS (no key). Documented by kagisearch/smallweb.
KAGI_SMALL_WEB_RSS = "https://kagi.com/api/v1/smallweb/feed/"

_GEEKNEWS_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item>
  <title>긱뉴스 오프라인 색인</title>
  <link>https://news.hada.io/topic?id=1</link>
  <guid>geeknews-offline-1</guid>
  <description>해커뉴스 한국판의 짧은 로컬 색인이다.</description>
</item>
</channel></rss>
"""

_GUARDIAN_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item>
  <title>Guardian offline world index</title>
  <link>https://www.theguardian.com/world/2026/dec/20/mangroo-offline-index</link>
  <guid>guardian-offline-1</guid>
  <description>Short local index. The live feed works without an API key.</description>
</item>
</channel></rss>
"""

_KAGI_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item>
  <title>Small Web offline index</title>
  <link>https://kagi.com/smallweb</link>
  <guid>kagi-smallweb-offline-1</guid>
  <description>Short local index for the public Small Web RSS.</description>
</item>
</channel></rss>
"""

_OPENALEX_FIXTURE: dict[str, Any] = {
    "results": [
        {
            "id": "https://openalex.org/W0000000001",
            "display_name": "Mangrove sediment carbon offline note",
            "publication_date": "2026-12-20",
        }
    ]
}

_HN_FIXTURE: dict[str, Any] = {
    "hits": [
        {
            "objectID": "1",
            "title": "HN offline index",
            "url": "https://news.ycombinator.com/item?id=1",
            "created_at": "2026-12-20T00:00:00Z",
        }
    ]
}


def _live_text(url: str, *, fetcher: Callable[..., Any] | None, timeout: float, source_id: str) -> str:
    resp = fetch_url(url, timeout=timeout, fetcher=fetcher, source_id=source_id)
    if gate_not_modified(resp):
        return ""
    err = getattr(resp, "error", None)
    text = gate_text(resp)
    if err and not text:
        raise RuntimeError(str(err))
    return text


def _rss_receipt(
    source: str,
    *,
    offline: bool,
    url: str,
    fixture_xml: str,
    fetcher: Callable[..., Any] | None,
    timeout: float,
    fixture_bytes: bytes | None,
) -> SourceReceipt:
    def _run() -> list[dict[str, Any]]:
        if offline:
            payload: bytes | str = fixture_bytes if fixture_bytes is not None else fixture_xml
            return parse_rss_xml(payload, feed_label=url, source=source)
        if fixture_bytes is not None:
            return parse_rss_xml(fixture_bytes, feed_label=url, source=source)
        text = _live_text(url, fetcher=fetcher, timeout=timeout, source_id=source)
        if not text:
            return []
        return parse_rss_xml(text, feed_label=url, source=source)

    return run_with_receipt(source, _run)


def collect_geeknews(
    *,
    offline: bool = True,
    fetcher: Callable[..., Any] | None = None,
    fixture_bytes: bytes | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    return _rss_receipt(
        "geeknews",
        offline=offline,
        url=GEEKNEWS_RSS,
        fixture_xml=_GEEKNEWS_FIXTURE,
        fetcher=fetcher,
        timeout=timeout,
        fixture_bytes=fixture_bytes,
    )


def collect_guardian(
    *,
    offline: bool = True,
    fetcher: Callable[..., Any] | None = None,
    fixture_bytes: bytes | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    return _rss_receipt(
        "guardian",
        offline=offline,
        url=GUARDIAN_RSS,
        fixture_xml=_GUARDIAN_FIXTURE,
        fetcher=fetcher,
        timeout=timeout,
        fixture_bytes=fixture_bytes,
    )


def collect_kagi_small_web(
    *,
    offline: bool = True,
    fetcher: Callable[..., Any] | None = None,
    fixture_bytes: bytes | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    return _rss_receipt(
        "kagi_small_web",
        offline=offline,
        url=KAGI_SMALL_WEB_RSS,
        fixture_xml=_KAGI_FIXTURE,
        fetcher=fetcher,
        timeout=timeout,
        fixture_bytes=fixture_bytes,
    )


def _openalex_abstract(work: dict[str, Any]) -> str:
    inverted = work.get("abstract_inverted_index")
    if not isinstance(inverted, dict) or not inverted:
        return str(work.get("display_name") or "")
    positions: list[tuple[int, str]] = []
    for word, locs in inverted.items():
        if not isinstance(locs, list):
            continue
        for loc in locs:
            try:
                positions.append((int(loc), str(word)))
            except (TypeError, ValueError):
                continue
    positions.sort()
    return " ".join(word for _, word in positions)


def _openalex_docs(payload: dict[str, Any]) -> list[dict[str, Any]]:
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return []
    items: list[dict[str, Any]] = []
    for idx, work in enumerate(results, start=1):
        if not isinstance(work, dict):
            continue
        link = str(work.get("id") or "").strip()
        title = str(work.get("display_name") or "").strip()
        if not link or not title:
            continue
        if not link.startswith("http"):
            link = f"https://openalex.org/{link}"
        published = str(work.get("publication_date") or "2026-12-20")
        if len(published) == 10:
            published = f"{published}T00:00:00Z"
        items.append(
            canonical_index_doc(
                source="openalex",
                title=title,
                link=link,
                summary=_openalex_abstract(work) or title,
                external_id=link,
                published_at=published,
                feed_label=OPENALEX_WORKS,
                seq=idx,
            )
        )
    return items


def collect_openalex(
    *,
    offline: bool = True,
    query: str = "mangrove",
    fetcher: Callable[..., Any] | None = None,
    fixture_bytes: bytes | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    def _run() -> list[dict[str, Any]]:
        if offline and fixture_bytes is None:
            return _openalex_docs(_OPENALEX_FIXTURE)
        if fixture_bytes is not None:
            return _openalex_docs(json.loads(fixture_bytes.decode("utf-8")))
        params = urllib.parse.urlencode({"search": query})
        text = _live_text(
            f"{OPENALEX_WORKS}?{params}",
            fetcher=fetcher,
            timeout=timeout,
            source_id="openalex",
        )
        if not text:
            return []
        return _openalex_docs(json.loads(text))

    return run_with_receipt("openalex", _run)


def _hn_docs(payload: dict[str, Any]) -> list[dict[str, Any]]:
    hits = payload.get("hits") if isinstance(payload, dict) else None
    if not isinstance(hits, list):
        return []
    items: list[dict[str, Any]] = []
    for idx, hit in enumerate(hits, start=1):
        if not isinstance(hit, dict):
            continue
        title = str(hit.get("title") or hit.get("story_title") or "").strip()
        object_id = str(hit.get("objectID") or idx)
        link = str(hit.get("url") or "").strip() or f"https://news.ycombinator.com/item?id={object_id}"
        if not title:
            continue
        published = str(hit.get("created_at") or "2026-12-20T00:00:00Z")
        summary = str(hit.get("story_text") or title)
        items.append(
            canonical_index_doc(
                source="hn_algolia",
                title=title,
                link=link,
                summary=summary,
                external_id=object_id,
                published_at=published,
                feed_label=HN_ALGOLIA_SEARCH,
                seq=idx,
            )
        )
    return items


def collect_hn_algolia(
    *,
    offline: bool = True,
    query: str = "python",
    fetcher: Callable[..., Any] | None = None,
    fixture_bytes: bytes | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    def _run() -> list[dict[str, Any]]:
        if offline and fixture_bytes is None:
            return _hn_docs(_HN_FIXTURE)
        if fixture_bytes is not None:
            return _hn_docs(json.loads(fixture_bytes.decode("utf-8")))
        params = urllib.parse.urlencode({"query": query})
        text = _live_text(
            f"{HN_ALGOLIA_SEARCH}?{params}",
            fetcher=fetcher,
            timeout=timeout,
            source_id="hn_algolia",
        )
        if not text:
            return []
        return _hn_docs(json.loads(text))

    return run_with_receipt("hn_algolia", _run)
