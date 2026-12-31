"""Rule-based stance labels. No model calls."""

from __future__ import annotations

import re
from typing import Any

from mangroo.models import extract_unified

STANCES = ("positive", "concern", "neutral")

_LABELS = {
    "positive": "긍정·호재",
    "concern": "우려·반대",
    "neutral": "중립·공시",
}

_CONCERN_WORDS = ("우려", "리스크", "지연", "반대", "소송", "감소", "하향")
_POSITIVE_WORDS = ("호재", "수주", "증설", "상향", "공급계약")
_PREMISE_MARKERS = ("품질 인증", "다만", "조건", "전제")
_DISCLOSURE_SOURCES = frozenset({"dart", "koneps"})
_TEXT_KEYS = ("text", "title", "summary", "body_text")
_DAN_RE = re.compile(r"(?:^|[^\w])단(?=$|[^\w])")


def _earliest(text: str, words: tuple[str, ...]) -> str | None:
    found: str | None = None
    at: int | None = None
    for word in words:
        pos = text.find(word)
        if pos >= 0 and (at is None or pos < at):
            found = word
            at = pos
    return found


def _has_standalone_dan(text: str) -> bool:
    return _DAN_RE.search(text) is not None


def _has_premise_marker(text: str) -> bool:
    if any(marker in text for marker in _PREMISE_MARKERS):
        return True
    return _has_standalone_dan(text)


def _premise_clause(text: str) -> str | None:
    chunks = re.split(r"(?:\n+|(?<=다\.)\s+|(?<=[.!?。])\s+)", text)
    for chunk in chunks:
        piece = chunk.strip()
        if piece and _has_premise_marker(piece):
            return piece
    return None


def _item_text(item: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in _TEXT_KEYS:
        raw = item.get(key)
        if isinstance(raw, str) and raw.strip():
            parts.append(raw.strip())
    return "\n".join(parts)


def _bare_supply_is_concern(text: str) -> bool:
    """공급계약만 있고 품질 인증·단·전제가 있으면 호재가 아니라 우려다."""
    if "공급계약" not in text:
        return False
    if any(word in text for word in ("호재", "수주", "증설", "상향")):
        return False
    if "품질 인증" in text or "전제" in text:
        return True
    return _has_standalone_dan(text)


def _is_disclosure(text: str, source: str) -> bool:
    if source.strip().lower() in _DISCLOSURE_SOURCES:
        return True
    blob = f"{source}\n{text}"
    return "공시" in blob or "기재정정" in blob


def classify_item(text: str, *, source: str = "") -> dict[str, Any]:
    """Return stance, label_ko, and premise for one text."""
    body = text or ""
    concern_word = _earliest(body, _CONCERN_WORDS)
    positive_word = _earliest(body, _POSITIVE_WORDS)
    bare_concern = _bare_supply_is_concern(body)
    if concern_word or bare_concern:
        stance = "concern"
        premise = _premise_clause(body) or concern_word or "공급계약"
    elif _is_disclosure(body, source):
        stance = "neutral"
        premise = None
    elif positive_word:
        stance = "positive"
        premise = None
    else:
        stance = "neutral"
        premise = None
    return {"stance": stance, "label_ko": _LABELS[stance], "premise": premise}


def balance(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Count stances and attach labels. Ratios are 0 when items is empty."""
    tagged: list[dict[str, Any]] = []
    counts = {name: 0 for name in STANCES}
    for item in items:
        classified = classify_item(_item_text(item), source=str(item.get("source") or ""))
        row = dict(item)
        row.update(classified)
        row["extract"] = extract_unified(
            _item_text(item),
            source=str(item.get("source") or ""),
            title=str(item.get("title") or ""),
        )
        tagged.append(row)
        counts[classified["stance"]] += 1
    total = len(tagged)
    if total == 0:
        ratios = {name: 0.0 for name in STANCES}
    else:
        ratios = {name: counts[name] / total for name in STANCES}
        ratios["neutral"] = 1.0 - ratios["positive"] - ratios["concern"]
    return {"counts": counts, "ratios": ratios, "items": tagged}
