"""Screen collected documents before the ledger: drop bait, fence the body, mark rehashes."""

from __future__ import annotations

import copy
import hashlib
import re

from mangroo.security import fence_untrusted_doc, sanitize_untrusted_text

# 30: a headline stub that short is a bait page, not a filing.
_MIN_VISIBLE_CHARS = 30
# 8 of 16 bands: a copy with light edits still matches, and a different story does not.
_NEAR_DUP_BANDS = 8

_WALL_RE = re.compile(r"로그인|접근이 거부|access denied|captcha", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_TEXT_KEYS = ("title", "summary", "body_text", "raw_text", "text", "html")
_BODY_KEYS = ("body_text", "raw_text", "text", "summary", "title")

# First matching desk wins. 수출통제 is the phrase, not a bare 수출.
_DESK_RULES = (
    (("반도체", "공장"), "산업1부"),
    (("금리", "금융"), "금융"),
    (("물가", "GDP", "gdp"), "거시"),
    (("국회", "선거"), "정치"),
    (("판결", "수사"), "법조"),
    (("수출통제", "해외"), "국제"),
)


def _primary_text(doc: dict) -> str:
    for key in _BODY_KEYS:
        value = doc.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _blob(doc: dict) -> str:
    parts: list[str] = []
    for key in _TEXT_KEYS:
        value = doc.get(key)
        if isinstance(value, str) and value:
            parts.append(value)
    return "\n".join(parts)


def _visible(text: str) -> str:
    return sanitize_untrusted_text(_TAG_RE.sub(" ", text or ""))


def _plain_body(doc: dict) -> str:
    for key in ("body_text", "raw_text", "text", "summary"):
        value = doc.get(key)
        if isinstance(value, str) and value:
            return value
    title = doc.get("title")
    return title if isinstance(title, str) else ""


def _signature_text(doc: dict) -> str:
    title = doc.get("title") if isinstance(doc.get("title"), str) else ""
    return f"{title}\n{_plain_body(doc)}"


def _desk(text: str) -> str:
    for keys, desk in _DESK_RULES:
        if any(key in text for key in keys):
            return desk
    return ""


def minhash_signature(text: str, *, width: int = 16) -> tuple:
    """Minimum syllable-gram hash per band.

    width 16 is enough to catch a pasted article and small enough to stay in stdlib.
    """
    compact = _WS_RE.sub("", text or "")
    grams: list[str] = []
    for size in (3, 4):
        if len(compact) < size:
            continue
        grams.extend(compact[index : index + size] for index in range(len(compact) - size + 1))
    if not grams and compact:
        grams.append(compact)
    if not grams:
        return tuple(0 for _ in range(width))

    signature: list[int] = []
    encoded = [gram.encode("utf-8") for gram in grams]
    for band in range(width):
        key = band.to_bytes(8, "little")
        smallest: int | None = None
        for gram in encoded:
            digest = hashlib.blake2s(gram, digest_size=8, key=key).digest()
            value = int.from_bytes(digest, "big")
            if smallest is None or value < smallest:
                smallest = value
        signature.append(0 if smallest is None else smallest)
    return tuple(signature)


def is_near_duplicate(a: str, b: str) -> bool:
    """True when two texts share enough MinHash bands to be the same pasted article."""
    left = minhash_signature(a)
    right = minhash_signature(b)
    shared = sum(1 for band_a, band_b in zip(left, right) if band_a == band_b)
    return shared >= _NEAR_DUP_BANDS


def screen_document(doc: dict) -> dict | None:
    """Return a sanitized copy, or None for a login wall or a sub-30-character bait page."""
    if not isinstance(doc, dict):
        return None
    raw = _primary_text(doc)
    blob = _blob(doc)
    visible = _visible(raw)
    if _WALL_RE.search(blob) or _WALL_RE.search(visible):
        return None
    if len(visible) < _MIN_VISIBLE_CHARS:
        return None

    out = copy.deepcopy(doc)
    for key in _TEXT_KEYS:
        if isinstance(out.get(key), str):
            out[key] = sanitize_untrusted_text(out[key])

    raw_meta = out.get("meta")
    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    tier = out.get("authority_tier") or meta.get("authority_tier") or "T4"
    if not isinstance(tier, str) or not tier.strip():
        tier = "T4"
    meta["authority_tier"] = tier
    meta["desk"] = _desk(_blob(out))
    meta["fenced_body"] = fence_untrusted_doc(_plain_body(out), source=str(out.get("source") or "external"))
    out["meta"] = meta
    return out


def screen_batch(docs: list[dict]) -> list[dict]:
    """Drop block pages and bait. Mark a later near-duplicate; do not drop it."""
    kept: list[dict] = []
    signatures: list[str] = []
    for doc in docs or []:
        screened = screen_document(doc)
        if screened is None:
            continue
        text = _signature_text(screened)
        for earlier_text, earlier in zip(signatures, kept):
            if not is_near_duplicate(text, earlier_text):
                continue
            meta = dict(screened.get("meta") or {})
            meta["relation"] = "REHASH_OF"
            meta["rehash_of"] = earlier.get("doc_id")
            screened["meta"] = meta
            break
        kept.append(screened)
        signatures.append(text)
    return kept
