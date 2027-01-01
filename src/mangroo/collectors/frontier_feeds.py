"""Small public-web adapters. Offline by default. Live fetches go through the HTTP gate."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt, run_with_receipt
from mangroo.collectors.http_gate import fetch_url
from mangroo.collectors.normalizer import finish_doc
from mangroo.collectors.registry import attach_fixture_meta, attach_source_meta
from mangroo.collectors.rss import canonical_index_doc, gate_not_modified, gate_text, parse_rss_xml
from mangroo.config import FETCH_TIMEOUT_SEC

GEEKNEWS_RSS = "https://news.hada.io/rss"
# The Guardian world RSS is public. A developer key is optional and not used here.
GUARDIAN_RSS = "https://www.theguardian.com/world/rss"
HN_ALGOLIA_SEARCH = "https://hn.algolia.com/api/v1/search"
_REGISTRY_ID = {
    "geeknews": "geeknews",
    "guardian": "guardian_world",
    "hn_algolia": "hn_algolia",
}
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


def _stamp(source: str, docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    source_id = _REGISTRY_ID.get(source)
    if not source_id:
        return docs
    return [finish_doc(attach_source_meta(doc, source_id)) for doc in docs]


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
            docs = parse_rss_xml(payload, feed_label=url, source=source)
        elif fixture_bytes is not None:
            docs = parse_rss_xml(fixture_bytes, feed_label=url, source=source)
        else:
            text = _live_text(url, fetcher=fetcher, timeout=timeout, source_id=source)
            docs = parse_rss_xml(text, feed_label=url, source=source) if text else []
        if source in _REGISTRY_ID:
            return _stamp(source, docs)
        if offline:
            return [attach_fixture_meta(doc, "reference") for doc in docs]
        return docs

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
    return _stamp("hn_algolia", items)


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
