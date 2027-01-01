"""Canonical unified extraction. Deterministic, evidence-bounded, no model calls."""

from __future__ import annotations

import math
import re
from urllib.parse import urlsplit
from typing import Any

PROVENANCE_HOPS = (0, 1, 2, 3)
STANCE_GATES = ("has_stance", "factual_only", "noise")
STANCE_POLARITIES = ("support", "oppose", "mixed", "none")
NEUTRAL_BUCKETS = ("primary_fact", "contested_core", "low_signal_noise", "directional")
FRAMING_AXES = ("economic", "regulatory_risk", "tech_efficiency", "power_conflict", "sentiment")
HALF_LIVES = ("hours", "weeks", "months", "years")
TIME_HORIZONS = ("hours", "months", "years")
STAKEHOLDER_LIMIT = 3

_PRIMARY_SOURCES = frozenset({"dart", "koneps", "hwpx", "law", "statute"})
_DIRECT_SOURCES = frozenset({"issuer", "ir", "press", "direct"})
_MEDIA_SOURCES = frozenset({"rss", "news", "gdelt", "guardian", "frontier"})
_COMMUNITY_SOURCES = frozenset({"rumor", "rumor_xray", "community", "twitter", "sns", "x"})

_RUMOR_VOICE = ("카더라", "찌라시", "가즈아", "떡상", "fomo")
_NEWS_CUES = ("팩트체크", "보도", "기자", "에 따르면", "취재")
_SUPPORT_WORDS = ("지지", "호재", "찬성", "긍정", "상향")
_OPPOSE_WORDS = ("반대", "우려", "비판", "악재", "하향")
_PREMISE_MARKS = ("다만", "전제", "조건", "단,")
_REGULATORY = ("규제", "고시", "제재", "소송", "인허가", "행정예고")
_POWER = ("경영권", "지분", "지배구조")
_ECONOMIC = ("투자", "억원", "매출", "금액", "계약", "수주")
_TECH = ("수율", "효율", "기술", "공정")
_NON_ACTORS = frozenset(
    {
        "높다",
        "낮다",
        "크다",
        "작다",
        "있다",
        "없다",
        "많다",
        "적다",
        "좋다",
        "나쁘다",
        "시장",
        "우려",
        "리스크",
        "위험",
        "증가",
        "감소",
    }
)
_DECISION_RE = re.compile(r"(이사회|주주총회|[가-힣]{2,12}(?:부|처|청|위원회))")
_GAIN_RE = re.compile(r"수혜(?:자|기업)?(?:은|는|:)\s*([가-힣A-Za-z0-9]{2,20})")
_RISK_RE = re.compile(r"(?:리스크|위험)\s*(?:주체|당사자|부담자)(?:는|:)?\s*([가-힣A-Za-z0-9]{2,20})")
_RECEIPT_RE = re.compile(r"\d{14}")
_AMOUNT_RE = re.compile(r"\d[\d,]*(?:억원|만원|원)")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_EXTRACT_KEYS = {
    "provenance_hops",
    "stance_gate",
    "stance_polarity",
    "neutral_bucket",
    "framing_axis",
    "hidden_premise",
    "stakeholders",
    "omissions",
    "half_life",
    "polarity_x",
    "intensity_y",
    "pragmatic_warning",
}
_OMISSION_CATALOG = ("1차 근거 문서 없음", "금액·규모 없음", "기한 없음", "결정 주체 없음")


def _clip(value: str, limit: int) -> str:
    text = " ".join((value or "").split())
    return text[:limit]


def _record_text(record: dict[str, Any]) -> tuple[str, str, str, dict[str, Any]]:
    source = str(record.get("source") or "")
    title = str(record.get("title") or "")
    meta = record.get("meta") if isinstance(record.get("meta"), dict) else {}
    parts = [str(record.get("summary") or ""), str(record.get("raw_text") or record.get("body_text") or record.get("text") or "")]
    return source, title, "\n".join(part for part in parts if part), meta


def _norm_source(source: str) -> str:
    return (source or "").strip().lower()


def publisher_domain(url: str) -> str:
    host = (urlsplit(url).hostname or "").rstrip(".")
    return host.removeprefix("www.").removeprefix("m.")


def source_kind(source: str, meta: dict[str, Any] | None = None) -> str:
    """Trust the recorded source before any wording in the body."""
    src = _norm_source(source)
    info = meta or {}
    documented = str(info.get("reporting") or "")
    tier = str(info.get("authority_tier") or "")
    if src in _PRIMARY_SOURCES:
        return "primary"
    if src in _COMMUNITY_SOURCES:
        return "community"
    if tier == "T1" and not src:
        return "primary"
    if src in _DIRECT_SOURCES or documented == "direct" or (tier == "T2" and src not in _MEDIA_SOURCES):
        return "direct"
    if src in _MEDIA_SOURCES or tier == "T3":
        return "media"
    return "untrusted"


def _rumor_voice(text: str) -> bool:
    folded = (text or "").lower()
    return any(mark in folded for mark in _RUMOR_VOICE)


def _news_cue(text: str) -> bool:
    return any(mark in (text or "") for mark in _NEWS_CUES)


def provenance_hops(source: str, text: str, meta: dict[str, Any] | None = None) -> int:
    """0 filing/law, 1 issuer/direct, 2 media, 3 community. Untrusted text cannot self-certify 0."""
    kind = source_kind(source, meta)
    if kind == "primary":
        return 0
    if kind == "direct":
        return 1
    if kind == "media":
        return 2
    if kind == "community":
        return 3
    if _news_cue(text) and not _rumor_voice(text):
        return 2
    if _rumor_voice(text):
        return 3
    return 2


def _scores(text: str) -> tuple[int, int]:
    support = sum(text.count(word) for word in _SUPPORT_WORDS)
    oppose = sum(text.count(word) for word in _OPPOSE_WORDS)
    return support, oppose


def _premise(text: str) -> str:
    chunks = re.split(r"\n+|(?<=\.)\s+", text)
    for chunk in chunks:
        piece = chunk.strip()
        if piece and any(mark in piece for mark in _PREMISE_MARKS):
            return _clip(piece, 80)
    return ""


def _accept_name(name: str, text: str, found: list[str]) -> None:
    cleaned = _clip(name, 40)
    if not cleaned or cleaned in _NON_ACTORS or cleaned in found or cleaned not in text:
        return
    found.append(cleaned)


def _named(text: str, pattern: re.Pattern[str]) -> list[str]:
    found: list[str] = []
    for match in pattern.finditer(text):
        _accept_name(match.group(1), text, found)
        if len(found) >= STAKEHOLDER_LIMIT:
            break
    return found


def _stakeholders(text: str) -> dict[str, list[str]]:
    return {
        "gain": _named(text, _GAIN_RE),
        "risk": _named(text, _RISK_RE),
        "decision_maker": _named(text, _DECISION_RE),
    }


def _framing(text: str) -> str:
    if any(word in text for word in _REGULATORY):
        return "regulatory_risk"
    if any(word in text for word in _POWER):
        return "power_conflict"
    if any(word in text for word in _ECONOMIC):
        return "economic"
    if any(word in text for word in _TECH):
        return "tech_efficiency"
    return "sentiment"


def secondary_framings(text: str) -> list[str]:
    """Other axes that also match. The primary axis stays inside extract_unified."""
    found: list[str] = []
    if any(word in text for word in _REGULATORY):
        found.append("regulatory_risk")
    if any(word in text for word in _POWER):
        found.append("power_conflict")
    if any(word in text for word in _ECONOMIC):
        found.append("economic")
    if any(word in text for word in _TECH):
        found.append("tech_efficiency")
    primary = _framing(text)
    return [axis for axis in found if axis != primary]


def _warning(kind: str, gate: str) -> str:
    if kind in {"primary", "direct", "media"}:
        return ""
    if gate == "noise":
        return "T4 풍자·풍문·FOMO는 사실 공시가 아니다."
    return ""


def _omissions(text: str, *, hops: int, gate: str, decision_maker: list[str]) -> list[str]:
    if hops == 0 and gate == "factual_only":
        return []
    found: list[str] = []
    if gate == "noise" or hops >= 3:
        if _RECEIPT_RE.search(text) is None and "http" not in text.lower():
            found.append("1차 근거 문서 없음")
        if _AMOUNT_RE.search(text) is None:
            found.append("금액·규모 없음")
        if _DATE_RE.search(text) is None:
            found.append("기한 없음")
        if not decision_maker:
            found.append("결정 주체 없음")
    return found


def _axes(gate: str, polarity: str) -> tuple[float, float]:
    if gate == "noise":
        return 0.0, 0.05
    if gate == "factual_only" or polarity == "none":
        return 0.0, 0.2
    if polarity == "mixed":
        return 0.0, 0.9
    if polarity == "support":
        return 0.8, 0.75
    if polarity == "oppose":
        return -0.8, 0.75
    return 0.0, 0.2


def _half_life(hops: int, gate: str, text: str) -> str:
    if gate == "noise" or hops >= 3 or re.search(r"\b속보\b|\bbreaking news\b", text, re.I):
        return "hours"
    if "장기 구조" in text or "구조적 변화" in text or "장기 계획" in text:
        return "years"
    if "중기 계획" in text or "분기 전망" in text:
        return "months"
    if hops == 0:
        return "years"
    if hops == 1:
        return "months"
    return "weeks"


def _bucket(gate: str, polarity: str) -> str:
    if gate == "noise":
        return "low_signal_noise"
    if polarity == "mixed":
        return "contested_core"
    if gate == "has_stance":
        return "directional"
    return "primary_fact"


def _polarity_from_scores(support: int, oppose: int) -> str:
    if support and oppose and support == oppose:
        return "mixed"
    if support > oppose:
        return "support"
    if oppose > support:
        return "oppose"
    return "none"


def extract_unified(
    text: str,
    *,
    source: str = "",
    title: str = "",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one extraction. Primary facts are gated before any polarity score."""
    blob = "\n".join(part for part in (title, text) if part)
    kind = source_kind(source, meta)
    hops = provenance_hops(source, blob, meta)
    if kind == "primary":
        gate = "factual_only"
    elif kind == "community" or (kind == "untrusted" and _rumor_voice(blob) and not _news_cue(blob)):
        gate = "noise"
    else:
        support, oppose = _scores(blob)
        gate = "has_stance" if support or oppose else "factual_only"
    if gate != "has_stance":
        polarity = "none"
    else:
        polarity = _polarity_from_scores(support, oppose)
    people = _stakeholders(blob)
    polarity_x, intensity_y = _axes(gate, polarity)
    return {
        "provenance_hops": hops,
        "stance_gate": gate,
        "stance_polarity": polarity,
        "neutral_bucket": _bucket(gate, polarity),
        "framing_axis": _framing(blob),
        "hidden_premise": _premise(blob),
        "stakeholders": people,
        "omissions": _omissions(blob, hops=hops, gate=gate, decision_maker=people["decision_maker"]),
        "half_life": _half_life(hops, gate, blob),
        "polarity_x": polarity_x,
        "intensity_y": intensity_y,
        "pragmatic_warning": _warning(kind, gate),
    }


def _finite(value: Any, lo: float, hi: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < lo or number > hi:
        return None
    return number


def extract_valid(raw: Any) -> bool:
    """True only for a finite, consistent extraction with no extra raw payload."""
    if not isinstance(raw, dict) or set(raw) - _EXTRACT_KEYS:
        return False
    if any(key not in raw for key in _EXTRACT_KEYS - {"pragmatic_warning"}):
        return False
    hops = raw.get("provenance_hops")
    if isinstance(hops, bool) or hops not in PROVENANCE_HOPS:
        return False
    gate = raw.get("stance_gate")
    polarity = raw.get("stance_polarity")
    if gate not in STANCE_GATES or polarity not in STANCE_POLARITIES:
        return False
    if raw.get("neutral_bucket") != _bucket(str(gate), str(polarity)):
        return False
    if raw.get("framing_axis") not in FRAMING_AXES or raw.get("half_life") not in HALF_LIVES:
        return False
    premise = raw.get("hidden_premise")
    if not isinstance(premise, str) or len(premise) > 80 or "\n" in premise:
        return False
    people = raw.get("stakeholders")
    if not isinstance(people, dict) or set(people) != {"gain", "risk", "decision_maker"}:
        return False
    for key in ("gain", "risk", "decision_maker"):
        names = people.get(key)
        if not isinstance(names, list) or len(names) > STAKEHOLDER_LIMIT:
            return False
        if any(not isinstance(name, str) or not name.strip() or len(name) > 40 or "\n" in name for name in names):
            return False
        if len(set(names)) != len(names):
            return False
    omissions = raw.get("omissions")
    if not isinstance(omissions, list) or len(omissions) > 8:
        return False
    if any(not isinstance(item, str) or not item or len(item) > 80 or "\n" in item for item in omissions):
        return False
    pos_x = _finite(raw.get("polarity_x"), -1, 1)
    pos_y = _finite(raw.get("intensity_y"), 0, 1)
    if pos_x is None or pos_y is None:
        return False
    expect_x, expect_y = _axes(str(gate), str(polarity))
    if pos_x != expect_x or pos_y != expect_y:
        return False
    if gate != "has_stance" and polarity != "none":
        return False
    warning = raw.get("pragmatic_warning", "")
    if not isinstance(warning, str) or len(warning) > 120 or "\n" in warning:
        return False
    if warning and gate != "noise":
        return False
    return True


def resolve_extract(record: dict[str, Any]) -> dict[str, Any]:
    """Use a stored extraction when it still validates; otherwise recompute."""
    meta = record.get("meta") if isinstance(record.get("meta"), dict) else {}
    stored = meta.get("extract") if isinstance(meta, dict) else None
    if extract_valid(stored):
        assert isinstance(stored, dict)
        return stored
    source, title, text, meta = _record_text(record)
    return extract_unified(text, source=source, title=title, meta=meta)


def stamp_document_extract(doc: dict[str, Any]) -> dict[str, Any]:
    """Attach a fresh deterministic extraction. Caller-supplied extract is not trusted."""
    meta = dict(doc.get("meta") or {})
    meta.pop("extract", None)
    source, title, text, _meta = _record_text({**doc, "meta": meta})
    meta["extract"] = extract_unified(text, source=source, title=title, meta=meta)
    meta["secondary_framings"] = secondary_framings(f"{title}\n{text}")
    stamped = dict(doc)
    stamped["meta"] = meta
    return stamped


def project_public_extract(
    stored: Any,
    public_text: str,
    *,
    source: str = "",
    title: str = "",
) -> dict[str, Any]:
    """Keep stored class and coordinates. Evidence strings come only from public text."""
    derived = extract_unified(public_text, source=source, title=title)
    blob = "\n".join(part for part in (title, public_text) if part)
    if not extract_valid(stored):
        return derived
    assert isinstance(stored, dict)
    premise = derived["hidden_premise"]
    warning = derived["pragmatic_warning"] if stored["stance_gate"] == "noise" else ""
    projected = {
        "provenance_hops": stored["provenance_hops"],
        "stance_gate": stored["stance_gate"],
        "stance_polarity": stored["stance_polarity"],
        "neutral_bucket": stored["neutral_bucket"],
        "framing_axis": stored["framing_axis"],
        "hidden_premise": premise if premise and premise in blob else "",
        "stakeholders": {
            key: [name for name in derived["stakeholders"][key] if name in blob][:STAKEHOLDER_LIMIT]
            for key in ("gain", "risk", "decision_maker")
        },
        "omissions": [item for item in derived["omissions"] if item in _OMISSION_CATALOG],
        "half_life": stored["half_life"],
        "polarity_x": stored["polarity_x"],
        "intensity_y": stored["intensity_y"],
        "pragmatic_warning": warning,
    }
    if extract_valid(projected):
        return projected
    return derived


def _name_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


def overlay_grounded(base: dict[str, Any], model: dict[str, Any] | None, text: str, *, primary: bool) -> dict[str, Any]:
    """Keep deterministic fields. A non-primary model may only add names that already appear."""
    if primary or not isinstance(model, dict):
        return base
    out = dict(base)
    people = {key: list(out["stakeholders"][key]) for key in ("gain", "risk", "decision_maker")}
    premise = model.get("hidden_premise")
    if isinstance(premise, str):
        piece = _clip(premise, 80)
        if piece and piece in text and not out["hidden_premise"]:
            out["hidden_premise"] = piece
    stakes = model.get("stakeholders")
    if isinstance(stakes, dict):
        for key in ("gain", "risk", "decision_maker"):
            if people[key]:
                continue
            for piece in _name_list(stakes.get(key)):
                cleaned = _clip(piece, 40)
                if cleaned and cleaned in text and cleaned not in _NON_ACTORS and cleaned not in people[key]:
                    people[key].append(cleaned)
                if len(people[key]) >= STAKEHOLDER_LIMIT:
                    break
        out["stakeholders"] = people
    return out


def is_primary_source(source: str, meta: dict[str, Any] | None = None) -> bool:
    return source_kind(source, meta) == "primary"
