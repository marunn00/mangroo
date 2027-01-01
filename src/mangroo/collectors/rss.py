"""Official policy and industry RSS/Atom collector (summary + link only)."""

from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import html.parser
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt, run_with_receipt
from mangroo.collectors.http_gate import GateResponse, decode_bytes, fetch_url
from mangroo.collectors.normalizer import article_to_digest, finish_doc
from mangroo.collectors.registry import attach_fixture_meta, attach_source_meta, load_registry
from mangroo.config import DEFAULT_FIXTURES_DIR, FETCH_TIMEOUT_SEC, RSS_SUMMARY_MAX_CHARS
from mangroo.security import sanitize_untrusted_text, validate_url

# Live items shorter than this are hydrated once from the article URL.
_HYDRATE_BELOW_CHARS = 200
# Four article pages, three at a time: a feed must still return inside the 5s source budget.
_HYDRATE_CAP = 4
_HYDRATE_WORKERS = 3
_TAG_RE = re.compile(r"<[^>]+>")
_XML_DECL_ENC = re.compile(
    r"(<\?xml[^>]*?)\s+encoding\s*=\s*['\"][^'\"]*['\"]",
    re.IGNORECASE,
)
_WS_RE = re.compile(r"\s+")


def _parse_pub_date(raw: str | None) -> str:
    if not raw or not str(raw).strip():
        return "2026-12-20T00:00:00Z"
    text = str(raw).strip()
    try:
        parsed = email.utils.parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        pass
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        return text


def _local(tag: str) -> str:
    if tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def _to_plain(raw: str) -> str:
    """Unescape CDATA/entities and drop tags before the text is stored."""
    text = raw or ""
    for _ in range(2):
        nxt = html.unescape(text)
        if nxt == text:
            break
        text = nxt
    text = _TAG_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    return sanitize_untrusted_text(text)


def _xml_bytes(payload: bytes | str) -> bytes:
    if isinstance(payload, bytes):
        return payload
    # A decoded Unicode string must not keep a foreign encoding declaration.
    stripped = _XML_DECL_ENC.sub(r"\1", payload, count=1)
    return stripped.encode("utf-8")


def _children_by_name(el: ET.Element) -> dict[str, ET.Element]:
    found: dict[str, ET.Element] = {}
    for child in list(el):
        name = _local(child.tag)
        found.setdefault(name, child)
    return found


def _field_text(found: dict[str, ET.Element], names: tuple[str, ...]) -> str:
    for name in names:
        child = found.get(name)
        if child is None:
            continue
        text = "".join(child.itertext()).strip()
        if text:
            return text
    return ""


def _link_of(el: ET.Element, found: dict[str, ET.Element]) -> str:
    alternate = ""
    fallback = ""
    for child in list(el):
        if _local(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "").strip()
        text = (child.text or "").strip()
        rel = (child.attrib.get("rel") or "alternate").strip().lower()
        candidate = href or text
        if not candidate:
            continue
        if rel == "alternate" and not alternate:
            alternate = candidate
        elif not fallback:
            fallback = candidate
    if alternate or fallback:
        return alternate or fallback
    link_el = found.get("link")
    if link_el is not None:
        return (link_el.attrib.get("href") or link_el.text or "").strip()
    return ""


def gate_text(resp: GateResponse) -> str:
    """Prefer the gate's decoded text; fall back to decode_bytes on the body."""
    text = getattr(resp, "text", None)
    if text:
        return text
    body = getattr(resp, "body", b"") or b""
    if isinstance(body, str):
        return body
    decoded, _encoding = decode_bytes(body)
    return decoded


def gate_not_modified(resp: GateResponse) -> bool:
    if getattr(resp, "not_modified", False):
        return True
    return getattr(resp, "status", None) == 304


def canonical_index_doc(
    *,
    source: str,
    title: str,
    link: str,
    summary: str,
    external_id: str,
    published_at: str,
    feed_label: str,
    seq: int,
) -> dict[str, Any]:
    """Build one CanonicalDoc that stores a short index plus the source URL.

    Copyright allows a short index and a link, not republication of the article.
    """
    validate_url(link, resolve_dns=False)
    plain_title = _to_plain(title)
    # Cap both summary and raw_text; the full article is never stored.
    plain = (_to_plain(summary) or plain_title)[:RSS_SUMMARY_MAX_CHARS]
    digest = hashlib.sha1(external_id.encode("utf-8")).hexdigest()[:12]
    return {
        "doc_id": f"{source}:{digest}",
        "source": source,
        "external_id": external_id,
        "rcept_no": None,
        "event_id": f"{source}:{digest}",
        "event_seq": f"{published_at}:{seq:03d}:{digest}",
        "title": plain_title,
        "summary": plain,
        "raw_text": plain,
        "url": link,
        "is_correction": False,
        "published_at": published_at,
        "facts": {"source_doc": link},
        "meta": {"feed": feed_label, "copyright_mode": "summary_and_link_only"},
    }


def parse_rss_xml(
    xml_payload: bytes | str,
    *,
    feed_label: str = "official_rss",
    source: str = "rss",
) -> list[dict[str, Any]]:
    """Parse RSS 2.0 or Atom 1.0 into copyright-safe summary + link docs."""
    root = ET.fromstring(_xml_bytes(xml_payload))
    if _local(root.tag) not in {"rss", "feed", "rdf"}:
        raise ValueError("Invalid RSS or Atom feed")
    items: list[dict[str, Any]] = []
    seq = 0
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        found = _children_by_name(el)
        title = _field_text(found, ("title",))
        link = _link_of(el, found)
        if not title or not link:
            continue
        seq += 1
        external_id = _field_text(found, ("guid", "id")) or link
        summary = _field_text(found, ("description", "summary", "content", "encoded")) or title
        published_raw = _field_text(found, ("pubDate", "published", "updated", "date"))
        published_at = _parse_pub_date(published_raw or None)
        items.append(
            canonical_index_doc(
                source=source,
                title=title,
                link=link,
                summary=summary,
                external_id=external_id,
                published_at=published_at,
                feed_label=feed_label,
                seq=seq,
            )
        )
    return items


class _ArticlePick(html.parser.HTMLParser):
    """Collect article, main, and p text without a CSS engine."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.article_parts: list[str] = []
        self.main_parts: list[str] = []
        self.paragraphs: list[str] = []
        self._article = 0
        self._main = 0
        self._p: list[str] | None = None
        self._skip = 0

    @property
    def article(self) -> str:
        return " ".join(self.article_parts)

    @property
    def main(self) -> str:
        return " ".join(self.main_parts)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript", "aside", "nav", "footer"):
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "article":
            self._article += 1
        elif tag == "main":
            self._main += 1
        elif tag == "p":
            self._p = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript", "aside", "nav", "footer") and self._skip:
            self._skip -= 1
            return
        if tag == "p" and self._p is not None:
            text = "".join(self._p).strip()
            if text:
                self.paragraphs.append(text)
            self._p = None
        elif tag == "article" and self._article:
            self._article -= 1
        elif tag == "main" and self._main:
            self._main -= 1

    def handle_data(self, data: str) -> None:
        if self._skip or not data:
            return
        if self._article:
            self.article_parts.append(data)
        if self._main:
            self.main_parts.append(data)
        if self._p is not None:
            self._p.append(data)


def _densest_paragraphs(paragraphs: list[str]) -> str:
    cleaned = [_to_plain(p) for p in paragraphs]
    cleaned = [p for p in cleaned if p]
    if not cleaned:
        return ""
    lengths = sorted(len(p) for p in cleaned)
    median = lengths[len(lengths) // 2]
    chosen = [p for p in cleaned if len(p) >= 40 and len(p) >= median]
    if not chosen:
        chosen = [max(cleaned, key=len)]
    return "\n".join(chosen)


def _stdlib_extract(page_html: str) -> str:
    """Prefer article, then main, then the densest paragraph cluster."""
    parser = _ArticlePick()
    parser.feed(page_html)
    parser.close()
    article = _to_plain(parser.article)
    if len(article) >= 40:
        return article
    main = _to_plain(parser.main)
    if len(main) >= 40:
        return main
    return _densest_paragraphs(parser.paragraphs)


def extract_article_text(page_html: str) -> str:
    """Use trafilatura when it imports; otherwise the stdlib region picker."""
    try:
        import trafilatura

        extracted = trafilatura.extract(
            page_html, output_format="txt", favor_precision=True, include_comments=False,
            deduplicate=True, include_tables=False,
            prune_xpath="//aside | //nav | //footer | //*[contains(@class,'related-') or contains(@class,'recommend-')]",
        )
        if extracted and extracted.strip():
            return extracted
    except Exception:
        pass
    return _stdlib_extract(page_html)


def _article_allowed(link: str) -> bool:
    if not link.startswith("https://"):
        return False
    folded = link.lower()
    if "naver." in folded or "namu.wiki" in folded:
        return False
    try:
        validate_url(link, resolve_dns=False)
    except Exception:
        return False
    return True


def _hydrate_summary(
    summary: str,
    link: str,
    *,
    fetcher: Callable[..., Any] | None,
    timeout: float,
    fetch: Callable[..., Any] = fetch_url,
) -> str:
    if len(summary) >= _HYDRATE_BELOW_CHARS or not _article_allowed(link):
        return summary
    page = fetch(link, timeout=timeout, fetcher=fetcher, source_id="rss-hydrate")
    if gate_not_modified(page):
        return summary
    err = getattr(page, "error", None)
    try:
        page_text = gate_text(page)
    except Exception:
        page_text = ""
    if err and not page_text:
        return summary
    extracted = _to_plain(extract_article_text(page_text))
    if not extracted:
        return summary
    # Facts are chosen from the full extract. Only the short digest is stored.
    digest = article_to_digest(extracted, limit=RSS_SUMMARY_MAX_CHARS)["digest"]
    if digest:
        return digest
    return extracted[:RSS_SUMMARY_MAX_CHARS]


def _apply_hydration(
    docs: list[dict[str, Any]],
    *,
    fetcher: Callable[..., Any] | None,
    timeout: float,
    fetch: Callable[..., Any],
) -> None:
    """Pull a few short bodies in parallel. A failed page leaves the RSS summary."""
    targets = [
        doc for doc in docs
        if len(str(doc.get("summary") or "")) < _HYDRATE_BELOW_CHARS and _article_allowed(str(doc.get("url") or ""))
    ][:_HYDRATE_CAP]
    if not targets:
        return

    def _one(doc: dict[str, Any]) -> None:
        try:
            summary = _hydrate_summary(
                doc["summary"], doc["url"], fetcher=fetcher, timeout=min(timeout, 2.0), fetch=fetch,
            )
        except Exception:
            return
        doc["summary"] = summary
        doc["raw_text"] = summary
        finish_doc(doc)

    if len(targets) == 1:
        _one(targets[0])
        return
    with ThreadPoolExecutor(max_workers=min(_HYDRATE_WORKERS, len(targets))) as pool:
        list(pool.map(_one, targets))


def collect_rss(
    *,
    offline: bool = True,
    fixture_path: Path | None = None,
    feed_urls: list[str] | None = None,
    fetcher: Callable[..., Any] | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
    hydrate_articles: bool = True,
) -> SourceReceipt:
    """Collect RSS/Atom items offline, or live through the shared HTTP gate.

    Short article pages are hydrated in a small parallel batch when allowed.
    One feed's failure does not drop the other feeds.
    """
    fetches = {"n": 0}

    def _fetch(url: str, **kwargs: Any) -> Any:
        fetches["n"] += 1
        return fetch_url(url, **kwargs)

    def _run() -> list[dict[str, Any]] | None:
        if offline:
            path = fixture_path or (DEFAULT_FIXTURES_DIR / "rss_rehash.xml")
            # A local file is not a registered provider. policy is the legacy category of this sample.
            docs = parse_rss_xml(path.read_bytes(), feed_label=path.name)
            return [finish_doc(attach_fixture_meta(doc, "policy")) for doc in docs]

        urls = feed_urls or []
        if not urls:
            raise RuntimeError("No official RSS feed_urls configured")
        all_items: list[dict[str, Any]] = []
        every_unchanged = True
        errors: list[str] = []
        registered = {s["url"]: s for s in load_registry()["sources"] if s["enabled"]}
        for url in urls:
            try:
                # The gate already retries; call it once per feed.
                resp = _fetch(url, timeout=timeout, fetcher=fetcher, source_id="rss")
                if gate_not_modified(resp):
                    continue
                every_unchanged = False
                err = getattr(resp, "error", None)
                if err or resp.status != 200:
                    errors.append(err or f"RSS HTTP {resp.status} {url}")
                    continue
                batch: list[dict[str, Any]] = []
                for doc in parse_rss_xml(gate_text(resp), feed_label=url):
                    if url in registered:
                        src = registered[url]
                        doc["meta"].update(authority_tier=src["authority_tier"], source_id=src["id"],
                                           chunk_profile=src["chunk_profile"])
                        attach_source_meta(doc, src["id"])
                        # Feed order changes as new entries arrive, but the published revision does not.
                        doc["event_seq"] = f'{doc["published_at"]}:{doc["doc_id"]}'
                    batch.append(finish_doc(doc))
                if hydrate_articles:
                    _apply_hydration(batch, fetcher=fetcher, timeout=timeout, fetch=_fetch)
                all_items.extend(batch)
            except Exception as exc:
                every_unchanged = False
                errors.append(f"{url}: {type(exc).__name__}: {exc}")
        if not all_items and errors:
            raise RuntimeError("; ".join(errors))
        return None if every_unchanged else all_items

    receipt = run_with_receipt("rss", _run)
    receipt.metrics["fetch_count"] = fetches["n"]
    if feed_urls and len(feed_urls) == 1:
        rows = load_registry().get("sources") or []
        source_id = next((row.get("id") for row in rows if isinstance(row, dict) and row.get("url") == feed_urls[0]), None)
        if isinstance(source_id, str) and source_id:
            receipt.metrics["source_id"] = source_id
    return receipt
