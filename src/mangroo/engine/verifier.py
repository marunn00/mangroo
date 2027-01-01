"""FIRE bounded follow-up retrieval + DeepTRACE exact quote check + 3-value verdict."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Callable

from mangroo.config import CONFIDENCE_CAP_PCT, MAX_FIRE_HOPS

_WS_RE = re.compile(r"\s+")
_AMOUNT_RE = re.compile(r"\d[\d,]*(?:\.\d+)?(?:억원|만원|조원|억|원)")


@dataclass(slots=True)
class VerificationResult:
    """tardygrada 3-value verdict backed by DeepTRACE literal quote matching."""

    verdict: str  # "VERIFIED" | "CONFLICT" | "UNVERIFIABLE"
    confidence_pct: int
    hops_used: int
    matched_quotes: list[str] = field(default_factory=list)
    missing_quotes: list[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _norm_ws(text: str) -> str:
    return _WS_RE.sub(" ", (text or "")).strip()


def _clean_evidence_ids(evidence_ids: list[str] | None) -> list[str]:
    if not evidence_ids:
        return []
    return [item.strip() for item in evidence_ids if isinstance(item, str) and item.strip()]


def _opposite_slot_conflict(slot: dict | None, claim: str, pool: list[str]) -> bool:
    """True when both sides of an opposite slot are present and not the same string."""
    if not isinstance(slot, dict):
        return False
    left = _norm_ws(str(slot.get("left") or slot.get("value") or ""))
    right = _norm_ws(str(slot.get("right") or slot.get("counter") or ""))
    if not left or not right or left == right:
        return False
    blob = _norm_ws("\n".join([claim, *pool]))
    return left in blob and right in blob


def quote_exists_in_source(quote: str, source_text: str) -> bool:
    """DeepTRACE strict literal substring verification (whitespace-normalized only)."""
    q = _norm_ws(quote)
    s = _norm_ws(source_text)
    if not q or not s:
        return False
    return q in s


class FIREVerifier:
    """Verify claims with FIRE bounded follow-up (<= MAX_FIRE_HOPS) and DeepTRACE exact quote matching."""

    def __init__(
        self,
        *,
        max_hops: int = MAX_FIRE_HOPS,
        confidence_cap_pct: int = CONFIDENCE_CAP_PCT,
    ) -> None:
        self.max_hops = max(0, int(max_hops))
        self.confidence_cap_pct = min(CONFIDENCE_CAP_PCT, int(confidence_cap_pct))

    def verify(
        self,
        *,
        claim: str,
        quotes: list[str],
        source_texts: list[str],
        fetch_evidence: Callable[[int, str], list[str]] | None = None,
        initial_confidence_pct: int = 85,
        conflict_signal: bool = False,
        evidence_ids: list[str] | None = None,
        opposite_slot: dict | None = None,
    ) -> VerificationResult:
        """Return VERIFIED only when all quotes literally appear in primary source text and no conflict exists."""
        evidence_pool = [s for s in source_texts if s]
        hops_used = 0
        clean_quotes = [q.strip() for q in quotes if q and q.strip()]

        def _evaluate(pool: list[str]) -> tuple[list[str], list[str]]:
            combined = "\n".join(pool)
            matched: list[str] = []
            missing: list[str] = []
            for q in clean_quotes:
                if quote_exists_in_source(q, combined):
                    matched.append(q)
                else:
                    missing.append(q)
            return matched, missing

        matched, missing = _evaluate(evidence_pool)

        # FIRE bounded follow-up retrieval: stop once all quotes match or max_hops reached.
        while fetch_evidence is not None and hops_used < self.max_hops:
            needs_followup = (not clean_quotes) or bool(missing) or (initial_confidence_pct < 70)
            if not needs_followup:
                break
            hops_used += 1
            extra = fetch_evidence(hops_used, claim) or []
            if extra:
                evidence_pool.extend(s for s in extra if s)
                matched, missing = _evaluate(evidence_pool)
            if clean_quotes and not missing:
                break

        # Detect explicit conflict signal or contradictory currency amounts across multiple evidence docs.
        has_conflict = bool(conflict_signal) or _opposite_slot_conflict(opposite_slot, claim, evidence_pool)
        if not has_conflict and len(evidence_pool) >= 2:
            per_doc_amounts = [set(_AMOUNT_RE.findall(doc)) for doc in evidence_pool]
            non_empty = [a for a in per_doc_amounts if a]
            if len(non_empty) >= 2 and set.intersection(*non_empty) == set():
                has_conflict = True

        if has_conflict:
            return VerificationResult(
                verdict="CONFLICT",
                confidence_pct=min(self.confidence_cap_pct, max(30, initial_confidence_pct - 25)),
                hops_used=hops_used,
                matched_quotes=matched,
                missing_quotes=missing,
                reason="복수 1차 근거 간 수치 또는 사실 충돌이 감지되어 CONFLICT로 분류했습니다.",
            )

        # A matching quote is not evidence until the caller names the evidence row.
        if not _clean_evidence_ids(evidence_ids):
            return VerificationResult(
                verdict="UNVERIFIABLE",
                confidence_pct=min(self.confidence_cap_pct, 40 if matched else 20),
                hops_used=hops_used,
                matched_quotes=matched,
                missing_quotes=missing,
                reason="근거 식별자가 없어 UNVERIFIABLE(보류) 처리했습니다.",
            )

        # DeepTRACE hard rule: zero quotes or any unmatched quote blocks VERIFIED -> UNVERIFIABLE.
        if not clean_quotes or missing:
            return VerificationResult(
                verdict="UNVERIFIABLE",
                confidence_pct=min(self.confidence_cap_pct, 40 if matched else 20),
                hops_used=hops_used,
                matched_quotes=matched,
                missing_quotes=missing,
                reason="원문 인용구가 없거나 1차 원문과 문자열이 일치하지 않아 UNVERIFIABLE(보류) 처리했습니다.",
            )

        capped_conf = min(self.confidence_cap_pct, max(60, int(initial_confidence_pct)))
        return VerificationResult(
            verdict="VERIFIED",
            confidence_pct=capped_conf,
            hops_used=hops_used,
            matched_quotes=matched,
            missing_quotes=[],
            reason="모든 인용구가 1차 원문 문자열과 정확히 일치하여 VERIFIED 판정했습니다.",
        )
