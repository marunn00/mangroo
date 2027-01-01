"""GDELT DOC 2.0 artlist collector. No API key. Summary and link only."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt, run_with_receipt
from mangroo.collectors.http_gate import fetch_url
from mangroo.collectors.normalizer import finish_doc
from mangroo.collectors.registry import attach_source_meta
from mangroo.collectors.rss import canonical_index_doc, gate_not_modified, gate_text
from mangroo.config import FETCH_TIMEOUT_SEC

_GDELT_DOC = "https://api.gdeltproject.org/api/v2/doc/doc"

# Offline stand-in. Live calls are the only path that touches the network.
_OFFLINE_ARTICLES: tuple[dict[str, str], ...] = (
    {
        "title": "산업부, 반도체 소재 수출관리 고시 개정안 행정예고",
        "url": "https://www.korea.kr/news/policyNewsView.do?newsId=gdelt-offline-1",
        "seendate": "20261220T090000Z",
    },
    {
        "title": "식약처, 바이오의약품 연속제조 품질평가 가이드라인 제정",
        "url": "https://www.mfds.go.kr/brd/m_207/view.do?seq=gdelt-offline-2",
        "seendate": "20261220T110000Z",
    },
)


def build_gdelt_url(query: str, *, timespan: str = "24h", lang: str = "korean") -> str:
    """DOC API artlist URL. lang=korean is the default; lang=all drops sourcelang."""
    text = " ".join(str(query or "").split())
    if lang == "all":
        text = " ".join(part for part in text.split() if not part.lower().startswith("sourcelang:"))
    elif "sourcelang:" not in text.lower():
        text = f"{text} sourcelang:{lang}".strip()
    params = urllib.parse.urlencode(
        {
            "query": text,
            "mode": "artlist",
            "format": "json",
            "timespan": timespan,
        }
    )
    return f"{_GDELT_DOC}?{params}"


def _parse_seen(raw: str | None) -> str:
    text = (raw or "").strip()
    if len(text) == 16 and text.endswith("Z") and "T" in text:
        return f"{text[0:4]}-{text[4:6]}-{text[6:8]}T{text[9:11]}:{text[11:13]}:{text[13:15]}Z"
    return text or "2026-12-20T00:00:00Z"


def _docs_from_articles(articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for idx, art in enumerate(articles, start=1):
        link = str(art.get("url") or "").strip()
        title = str(art.get("title") or "").strip()
        if not link or not title:
            continue
        summary = str(art.get("snippet") or art.get("description") or title)
        seen = _parse_seen(str(art.get("seendate") or ""))
        items.append(
            finish_doc(
                attach_source_meta(
                    canonical_index_doc(
                        source="gdelt",
                        title=title,
                        link=link,
                        summary=summary,
                        external_id=link,
                        published_at=seen,
                        feed_label="gdelt",
                        seq=idx,
                    ),
                    "gdelt_doc",
                )
            )
        )
    return items


def _articles_from_payload(payload: bytes | str) -> list[dict[str, Any]]:
    if isinstance(payload, bytes):
        data = json.loads(payload.decode("utf-8"))
    else:
        data = json.loads(payload)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    articles = data.get("articles") if isinstance(data, dict) else None
    if not isinstance(articles, list):
        return []
    return [row for row in articles if isinstance(row, dict)]


def collect_gdelt(
    *,
    offline: bool = True,
    query: str = "sourcelang:korean",
    lang: str = "korean",
    fixture_bytes: bytes | None = None,
    fetcher: Callable[..., Any] | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    """Return a Korean artlist. Offline never opens a socket."""

    def _run() -> list[dict[str, Any]]:
        if offline:
            if fixture_bytes is not None:
                return _docs_from_articles(_articles_from_payload(fixture_bytes))
            return _docs_from_articles([dict(row) for row in _OFFLINE_ARTICLES])

        if fixture_bytes is not None:
            return _docs_from_articles(_articles_from_payload(fixture_bytes))

        resp = fetch_url(
            build_gdelt_url(query, lang=lang),
            timeout=timeout,
            fetcher=fetcher,
            source_id="gdelt",
        )
        if gate_not_modified(resp):
            return []
        err = getattr(resp, "error", None)
        text = gate_text(resp)
        if err and not text:
            raise RuntimeError(str(err))
        return _docs_from_articles(_articles_from_payload(text))

    return run_with_receipt("gdelt", _run)
