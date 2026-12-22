"""Official policy and industry RSS collector (summary + link only; no full-text republication)."""

from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt, run_with_receipt
from mangroo.config import DEFAULT_FIXTURES_DIR, FETCH_TIMEOUT_SEC, MAX_RETRIES, RSS_SUMMARY_MAX_CHARS
from mangroo.security import safe_fetch_bytes, sanitize_untrusted_text, validate_url


def _parse_pub_date(raw: str | None) -> str:
    if not raw:
        return "2026-12-20T00:00:00Z"
    try:
        parsed = email.utils.parsedate_to_datetime(raw.strip())
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        return raw.strip()


def parse_rss_xml(xml_bytes: bytes, *, feed_label: str = "official_rss") -> list[dict[str, Any]]:
    """Parse RSS 2.0 XML into CanonicalDoc dicts keeping only copyright-safe summary + link."""
    root = ET.fromstring(xml_bytes)
    items: list[dict[str, Any]] = []
    for idx, item in enumerate(root.findall(".//item"), start=1):
        title = sanitize_untrusted_text(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        if not title or not link:
            continue
        validate_url(link, resolve_dns=False)
        guid = (item.findtext("guid") or link).strip()
        desc_raw = sanitize_untrusted_text(item.findtext("description") or title)
        summary = desc_raw[:RSS_SUMMARY_MAX_CHARS]
        published_at = _parse_pub_date(item.findtext("pubDate"))
        digest = hashlib.sha1(guid.encode("utf-8")).hexdigest()[:12]
        items.append(
            {
                "doc_id": f"rss:{digest}",
                "source": "rss",
                "external_id": guid,
                "rcept_no": None,
                "event_id": f"rss:{digest}",
                "event_seq": f"{published_at}:{idx:03d}:{digest}",
                "title": title,
                "summary": summary,
                "raw_text": summary,
                "url": link,
                "is_correction": False,
                "published_at": published_at,
                "facts": {"source_doc": link},
                "meta": {"feed": feed_label, "copyright_mode": "summary_and_link_only"},
            }
        )
    return items


def collect_rss(
    *,
    offline: bool = True,
    fixture_path: Path | None = None,
    feed_urls: list[str] | None = None,
    fetcher: Callable[..., bytes] | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    """Collect official RSS items offline or over safe HTTP(S) with bounded retries."""

    def _run() -> list[dict[str, Any]]:
        if offline:
            path = fixture_path or (DEFAULT_FIXTURES_DIR / "rss_rehash.xml")
            return parse_rss_xml(path.read_bytes(), feed_label=path.name)

        urls = feed_urls or []
        if not urls:
            raise RuntimeError("No official RSS feed_urls configured")
        fetch_fn = fetcher or safe_fetch_bytes
        all_items: list[dict[str, Any]] = []
        for url in urls:
            last_err: Exception | None = None
            for _ in range(MAX_RETRIES + 1):
                try:
                    raw = fetch_fn(url, timeout=timeout)
                    all_items.extend(parse_rss_xml(raw, feed_label=url))
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
            if last_err is not None:
                raise last_err
        return all_items

    return run_with_receipt("rss", _run)
