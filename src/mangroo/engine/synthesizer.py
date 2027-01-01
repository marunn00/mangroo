"""Extractive issue synthesis. Every sentence keeps a real tier citation."""

from __future__ import annotations

import re
from typing import Any
from mangroo.storage.chunker import ChunkProvenanceError, validate_citation

_TIERS = ("T1", "T2", "T3", "T4")
_TIER_RANK = {tier: index for index, tier in enumerate(_TIERS)}
_TAG_RE = re.compile(r"<[^>]*>")
_BRACKET_RE = re.compile(r"\[T\d+-\d+\]")
_CITE_RE = re.compile(r"^\[T[1-4]-[1-9][0-9]*\]$")
_DISPUTE_RE = re.compile(r"쟁점|상충")
_IMPLICATION_RE = re.compile(r"시사|전망")
_SECTIONS = (
    ("summary", "핵심 요약"),
    ("dispute", "핵심 쟁점"),
    ("stakeholders", "이해관계자 반응"),
    ("implication", "시사점"),
)


def clean_quote(text: str) -> str:
    """Remove tags, forged citation markers, and control characters."""
    stripped = _BRACKET_RE.sub(" ", _TAG_RE.sub(" ", text))
    visible = "".join(ch for ch in stripped if ch >= " " or ch in "\n\t")
    return " ".join(visible.split())


def _citable(chunk: Any, issue_id: str | None) -> bool:
    if not isinstance(chunk, dict):
        return False
    chunk_id = chunk.get("chunk_id")
    provenance = chunk.get("provenance")
    if not isinstance(chunk_id, str) or not chunk_id or not isinstance(provenance, dict):
        return False
    try:
        validate_citation(provenance)
    except ChunkProvenanceError:
        return False
    if not provenance.get("issue_tracker_id"):
        return False
    if issue_id is not None and str(provenance.get("issue_tracker_id")) != issue_id:
        return False
    cleaned = clean_quote(provenance["evidence_quote"])
    return bool(cleaned) and "<" not in cleaned and ">" not in cleaned


def cited_chunks(chunks: list[dict[str, Any]], *, issue_id: str | None = None) -> list[dict[str, Any]]:
    """Number verified chunks as [T1-1]. Input dicts are not mutated."""
    chosen = [chunk for chunk in chunks if _citable(chunk, issue_id)]
    chosen.sort(
        key=lambda chunk: (
            _TIER_RANK[chunk["provenance"]["authority_tier"]],
            str(chunk["provenance"].get("published_at") or ""),
            chunk["chunk_id"],
        )
    )
    counts = {tier: 0 for tier in _TIERS}
    numbered: list[dict[str, Any]] = []
    for chunk in chosen:
        tier = chunk["provenance"]["authority_tier"]
        counts[tier] += 1
        citation = f"[{tier}-{counts[tier]}]"
        if _CITE_RE.fullmatch(citation) is None:
            continue
        numbered.append(
            {
                "chunk_id": chunk["chunk_id"],
                "citation": citation,
                "provenance": dict(chunk["provenance"]),
            }
        )
    return numbered


def _bucket(text: str, provenance: dict[str, Any]) -> str:
    role = provenance.get("topic_axis")
    if role in {"implication", "시사점"}:
        return "implication"
    if role in {"dispute", "쟁점"}:
        return "dispute"
    if role in {"stakeholder", "이해관계자"} or re.search(r'요청했다|반대한다|찬성한다|지지한다|[”"](?:라)?고', text):
        return "stakeholders"
    if _DISPUTE_RE.search(text):
        return "dispute"
    if _IMPLICATION_RE.search(text):
        return "implication"
    return "summary"


def require_citations(synthesis: dict[str, Any]) -> None:
    """Raise when any sentence lacks a real citation, chunk id, or provenance."""
    seen = set()
    for section in synthesis.get("sections") or []:
        for sentence in section.get("sentences") or []:
            citation = sentence.get("citation")
            provenance = sentence.get("provenance")
            text = sentence.get("text")
            if not isinstance(citation, str) or _CITE_RE.fullmatch(citation) is None:
                raise ValueError("uncited")
            if not isinstance(sentence.get("chunk_id"), str) or not sentence["chunk_id"]:
                raise ValueError("uncited")
            if not isinstance(text, str) or not text.strip() or "<" in text or ">" in text or citation in text:
                raise ValueError("uncited")
            if citation in seen or not _citable(sentence, synthesis.get("issue_tracker_id") or ""):
                raise ValueError("uncited")
            seen.add(citation)
            if not citation.startswith("[" + str(provenance["authority_tier"]) + "-"):
                raise ValueError("uncited")
            if text not in clean_quote(str(provenance["evidence_quote"])):
                raise ValueError("uncited")


def synthesize_issue(issue: dict[str, Any]) -> dict[str, Any]:
    """Four Korean sections from verified chunks of one issue. Uncited text is omitted."""
    issue_id = str(issue.get("issue_tracker_id") or "")
    buckets: dict[str, list[dict[str, Any]]] = {key: [] for key, _heading in _SECTIONS}
    for chunk in cited_chunks(list(issue.get("chunks") or []), issue_id=issue_id):
        provenance = chunk["provenance"]
        text = clean_quote(str(provenance["evidence_quote"]))
        if not text or "<" in text or ">" in text:
            continue
        sentence = {
            "text": text,
            "citation": chunk["citation"],
            "chunk_id": chunk["chunk_id"],
            "provenance": provenance,
        }
        buckets[_bucket(text, provenance)].append(sentence)
    sections = [{"id": key, "heading": heading, "sentences": buckets[key]} for key, heading in _SECTIONS]
    populated = any(section["sentences"] for section in sections)
    synthesis = {
        "issue_tracker_id": issue_id,
        "status": "ok" if populated else "rejected",
        "reason": "" if populated else "no_verified_chunks",
        "sections": sections,
    }
    require_citations(synthesis)
    return synthesis
