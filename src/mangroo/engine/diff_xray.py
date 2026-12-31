"""difflib 3-line revision diff and 5-field X-Ray card with seen-text separation."""

from __future__ import annotations

import difflib
import re
from typing import Any

from mangroo.models import extract_unified

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_NUM_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?(?:억원|만원|조원|억|만|조|원|%|대|건|종|식|km|개월|일|년)?")
_AMOUNT_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:조원|억원|만원|억|원)")
_DEADLINE_RE = re.compile(r"\d{4}[-./년]\s*\d{1,2}[-./월]\s*\d{1,2}일?|\d{4}년\s*\d{1,2}월")
_SOURCE_RE = re.compile(r"(?:OpenDART|KONEPS|접수번호\s*\d{14}|https?://\S+)")

REQUIRED_XRAY_FIELDS: tuple[tuple[str, str], ...] = (
    ("subject", "주체·대상"),
    ("amount", "금액·규모"),
    ("deadline", "기한·일정"),
    ("source_doc", "1차 근거 문서"),
    ("condition", "핵심 조건"),
)


def _split_sentences(text: str) -> list[str]:
    if not text:
        return []
    parts = [p.strip() for p in _SENT_SPLIT_RE.split(text.strip()) if p.strip()]
    return parts


def _extract_numbers(text: str) -> list[str]:
    return _NUM_TOKEN_RE.findall(text or "")


def build_revision_diff(old_text: str, new_text: str, *, max_lines: int = 3) -> dict[str, Any]:
    """Build up to 3 concise diff lines highlighting changed numbers and sentences."""
    old_sents = _split_sentences(old_text)
    new_sents = _split_sentences(new_text)
    matcher = difflib.SequenceMatcher(None, old_sents, new_sents)

    lines: list[dict[str, Any]] = []
    numeric_changes: list[dict[str, str]] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        before = " ".join(old_sents[i1:i2]).strip()
        after = " ".join(new_sents[j1:j2]).strip()
        old_nums = _extract_numbers(before)
        new_nums = _extract_numbers(after)
        for o_num, n_num in zip(old_nums, new_nums):
            if o_num != n_num:
                numeric_changes.append({"before": o_num, "after": n_num})
        if len(lines) < max_lines:
            lines.append(
                {
                    "op": tag,
                    "before": before,
                    "after": after,
                    "summary": f"{before} → {after}" if before and after else (after or before),
                }
            )

    return {
        "changed": bool(lines),
        "line_count": len(lines),
        "lines": lines[:max_lines],
        "numeric_changes": numeric_changes[:max_lines],
    }


def build_xray_card(
    text: str,
    *,
    facts: dict[str, Any] | None = None,
    seen_text: str = "",
    source: str = "",
    title: str = "",
) -> dict[str, Any]:
    """Build 5-item X-Ray checklist with missing-field warnings and new-only sentence split."""
    src_facts = dict(facts or {})
    extracted: dict[str, str | None] = {}

    extracted["subject"] = str(src_facts.get("subject") or "").strip() or None
    amount_val = str(src_facts.get("amount") or "").strip()
    if not amount_val:
        m = _AMOUNT_RE.search(text or "")
        amount_val = m.group(0) if m else ""
    extracted["amount"] = amount_val or None

    deadline_val = str(src_facts.get("deadline") or "").strip()
    if not deadline_val:
        m = _DEADLINE_RE.search(text or "")
        deadline_val = m.group(0) if m else ""
    extracted["deadline"] = deadline_val or None

    source_val = str(src_facts.get("source_doc") or "").strip()
    if not source_val:
        m = _SOURCE_RE.search(text or "")
        source_val = m.group(0) if m else ""
    extracted["source_doc"] = source_val or None

    extracted["condition"] = str(src_facts.get("condition") or "").strip() or None

    missing_fields: list[str] = []
    warnings: list[str] = []
    for key, label in REQUIRED_XRAY_FIELDS:
        if not extracted.get(key):
            missing_fields.append(key)
            warnings.append(f"필수 항목 누락: {label}({key})이 원문에 명시되지 않았습니다.")

    cur_sents = _split_sentences(text)
    seen_sents = _split_sentences(seen_text)
    seen_norm = {" ".join(s.split()) for s in seen_sents}

    already_seen: list[str] = []
    new_only: list[str] = []
    for sent in cur_sents:
        norm = " ".join(sent.split())
        if norm in seen_norm:
            already_seen.append(sent)
            continue
        is_near_dup = any(difflib.SequenceMatcher(None, norm, prev).ratio() >= 0.90 for prev in seen_norm)
        if is_near_dup:
            already_seen.append(sent)
        else:
            new_only.append(sent)

    return {
        "fields": extracted,
        "missing_fields": missing_fields,
        "warnings": warnings,
        "complete": len(missing_fields) == 0,
        "new_only_sentences": new_only,
        "already_seen_sentences": already_seen,
        "new_only_text": " ".join(new_only),
        "extract": extract_unified(text or "", source=source, title=title),
    }
