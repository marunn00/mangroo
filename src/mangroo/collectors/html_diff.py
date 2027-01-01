"""One page, one hash, emit only the changed lines (changedetection.io idea)."""

from __future__ import annotations

import difflib
import hashlib
import html.parser
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.http_gate import fetch_url
from mangroo.collectors.rss import gate_not_modified, gate_text

_BLOCK_TAGS = frozenset(
    {"p", "div", "li", "h1", "h2", "h3", "h4", "tr", "br", "article", "section", "blockquote"}
)
_WS_RE = re.compile(r"[ \t]+")


def _selector_matches(selector: str, tag: str, attrs: dict[str, str]) -> bool:
    sel = selector.strip()
    if sel == "body":
        return tag == "body"
    if sel.startswith("#"):
        return attrs.get("id", "") == sel[1:]
    if sel.startswith("."):
        classes = {part.lower() for part in attrs.get("class", "").split()}
        return sel[1:].lower() in classes
    return tag == sel.lower()


class _RegionText(html.parser.HTMLParser):
    """Pull visible text from a tag, #id, .class, or body. No CSS engine."""

    def __init__(self, selector: str) -> None:
        super().__init__(convert_charrefs=True)
        self.selector = selector.strip() or "body"
        self.parts: list[str] = []
        self._active = 0
        self._skip = 0
        self.matched = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {key.lower(): (value or "") for key, value in attrs}
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        if self._active:
            self._active += 1
            if tag in _BLOCK_TAGS:
                self.parts.append("\n")
            return
        if self._skip:
            return
        if _selector_matches(self.selector, tag, attr_map):
            self._active = 1
            self.matched = True
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
            return
        if self._active:
            if tag in _BLOCK_TAGS:
                self.parts.append("\n")
            self._active -= 1

    def handle_data(self, data: str) -> None:
        if self._skip or not self._active or not data:
            return
        self.parts.append(data)


def _normalize_lines(raw: str) -> str:
    lines: list[str] = []
    for line in raw.splitlines():
        cleaned = _WS_RE.sub(" ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def extract_region_text(page_html: str, selector: str = "body") -> str:
    parser = _RegionText(selector)
    parser.feed(page_html or "")
    parser.close()
    text = _normalize_lines("".join(parser.parts))
    if text or parser.matched or (selector or "body").strip() != "body":
        return text
    wrapped = f"<body>{page_html or ''}</body>"
    fallback = _RegionText("body")
    fallback.feed(wrapped)
    fallback.close()
    return _normalize_lines("".join(fallback.parts))


def _added_lines(previous: str, current: str) -> list[str]:
    added: list[str] = []
    for line in difflib.ndiff(previous.splitlines(), current.splitlines()):
        if line.startswith("+ "):
            added.append(line[2:])
    return added


def diff_page(*, url: str, html: str, previous: str | None, selector: str = "body") -> dict[str, Any]:
    """Hash the region text and return only lines that were added or replaced."""
    text = extract_region_text(html, selector)
    prev = _normalize_lines(previous or "")
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if text == prev:
        changed = False
        body = ""
    else:
        changed = True
        body = "\n".join(_added_lines(prev, text))
    return {
        "url": url,
        "selector": selector,
        "changed": changed,
        "content_hash": content_hash,
        "text": text,
        "body": body,
    }


def _connect(store_path: str | Path) -> sqlite3.Connection:
    path = Path(store_path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS page_snapshots (
            url TEXT NOT NULL,
            selector TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            text TEXT NOT NULL,
            PRIMARY KEY (url, selector)
        )
        """
    )
    return conn


def _page_spec(page: str | dict[str, Any]) -> tuple[str, str]:
    if isinstance(page, str):
        return page, "body"
    return str(page["url"]), str(page.get("selector") or "body")


def watch_pages(
    pages: list[str | dict[str, Any]],
    *,
    store_path: str | Path,
    fetcher: Callable[..., Any] | None = None,
    offline_html: dict[str, str] | str | None = None,
) -> list[dict[str, Any]]:
    """Persist the last region text. The second run emits only the delta lines."""
    conn = _connect(store_path)
    events: list[dict[str, Any]] = []
    try:
        for page in pages:
            url, selector = _page_spec(page)
            if isinstance(offline_html, dict):
                page_html = offline_html.get(url, "")
            elif isinstance(offline_html, str):
                page_html = offline_html
            else:
                resp = fetch_url(url, fetcher=fetcher, source_id="html_diff")
                if gate_not_modified(resp):
                    continue
                page_html = gate_text(resp)
            row = conn.execute(
                "SELECT text FROM page_snapshots WHERE url = ? AND selector = ?",
                (url, selector),
            ).fetchone()
            previous = None if row is None else str(row[0])
            event = diff_page(url=url, html=page_html, previous=previous or "", selector=selector)
            if previous is None:
                # First sighting is the baseline, not an event body.
                event["changed"] = False
                event["body"] = ""
            conn.execute(
                """
                INSERT INTO page_snapshots (url, selector, content_hash, text)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(url, selector) DO UPDATE SET
                    content_hash = excluded.content_hash,
                    text = excluded.text
                """,
                (url, selector, event["content_hash"], event["text"]),
            )
            events.append(event)
        conn.commit()
    finally:
        conn.close()
    return events
