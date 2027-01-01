"""Screen collected documents before the ledger: drop bait, fence the body, mark rehashes."""

from __future__ import annotations

import copy
import hashlib
import re

from mangroo.config import (
    MAX_PROMPT_BODY_CHARS,
    PROMPT_HEAD_CHARS,
    PROMPT_TAIL_CHARS,
    RSS_SUMMARY_MAX_CHARS,
)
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

# Same particle trim as getme-lens/getme/router.py words().
_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9]{2,}")
_PARTICLE_RE = re.compile(r"(?<=[가-힣])(?:에서|으로|이|가|을|를|은|는|도|와|과)$")
_MAX_DESKS = 3
# One noun maps to the longest term, so a longer desk name beats its own stem.
_DESK_TERMS = (
    ("인공지능기본법", "AI.POL"),
    ("모델안전", "AI.SAFE"),
    ("수출통제", "ECO.TRADE"),
    ("기준금리", "ECO.MONETARY"),
    ("한국은행", "ECO.MONETARY"),
    ("영업이익", "CORP.EARN"),
    ("최저임금", "SOC.LABR"),
    ("탄소중립", "SOC.CLIM"),
    ("지방자치", "SOC.CITY"),
    ("규제당국", "LAW.REG"),
    ("오픈소스", "AI.OSS"),
    ("인공지능", "AI.MODEL"),
    ("2차전지", "CORP.ENRG"),
    ("배터리", "CORP.ENRG"),
    ("바이오의약품", "SOC.HLTH"),
    ("반도체", "CORP.SEMI"),
    ("바이오", "SOC.HLTH"),
    ("통상", "ECO.TRADE"),
    ("무역", "ECO.TRADE"),
    ("제조업", "CORP.IND"),
    ("에너지", "CORP.ENRG"),
    ("국무회의", "POL.EXEC"),
    ("감염병", "SOC.HLTH"),
    ("코스피", "ECO.MKT"),
    ("금리", "ECO.MONETARY"),
    ("물가", "ECO.MACRO"),
    ("국회", "POL.PARL"),
    ("선거", "POL.PARL"),
    ("외교", "POL.DIPL"),
    ("국방", "POL.SEC"),
    ("안보", "POL.SEC"),
    ("공시", "CORP.EARN"),
    ("판결", "LAW.COURT"),
    ("수사", "LAW.COURT"),
    ("입찰", "LAW.PROC"),
    ("낙찰", "LAW.PROC"),
    ("language model", "AI.MODEL"),
    ("open source", "AI.OSS"),
    ("model safety", "AI.SAFE"),
    ("ai act", "AI.POL"),
    ("export control", "ECO.TRADE"),
    ("federal reserve", "ECO.MONETARY"),
    ("stock market", "ECO.MKT"),
    ("climate change", "SOC.CLIM"),
    ("public health", "SOC.HLTH"),
    ("labor union", "SOC.LABR"),
    ("national security", "POL.SEC"),
    ("white house", "POL.EXEC"),
    ("court ruling", "LAW.COURT"),
    ("power grid", "CORP.ENRG"),
    ("city hall", "SOC.CITY"),
    ("semiconductor", "CORP.SEMI"),
    ("battery", "CORP.ENRG"),
    ("biotech", "SOC.HLTH"),
    ("interest rate", "ECO.MONETARY"),
    ("manufacturing", "CORP.IND"),
    ("procurement", "LAW.PROC"),
    ("regulation", "LAW.REG"),
    ("earnings", "CORP.EARN"),
    ("inflation", "ECO.MACRO"),
    ("diplomacy", "POL.DIPL"),
    ("congress", "POL.PARL"),
)
_GEO_TERMS = (
    ("삼성전자", "KR"),
    ("수출통제", "US"),
    ("united states", "US"),
    ("european union", "EU"),
    ("washington", "US"),
    ("brussels", "EU"),
    ("한국", "KR"),
    ("미국", "US"),
    ("중국", "CN"),
    ("유럽", "EU"),
    ("일본", "JP"),
    ("글로벌", "GLOBAL"),
    ("europe", "EU"),
    ("korea", "KR"),
    ("china", "CN"),
    ("japan", "JP"),
    ("global", "GLOBAL"),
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


def _registry_facets(doc: dict, meta: dict) -> dict:
    source_id = meta.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        source_id = {"dart": "dart_filings", "gdelt": "gdelt_doc"}.get(str(doc.get("source") or ""), "")
    if not source_id:
        return {}
    from mangroo.collectors.registry import source_by_id

    src = source_by_id(source_id)
    facets = src.get("source_facets") if isinstance(src, dict) else None
    return facets if isinstance(facets, dict) else {}


def _signature_text(doc: dict) -> str:
    title = doc.get("title") if isinstance(doc.get("title"), str) else ""
    return f"{title}\n{_plain_body(doc)}"


def _desk(text: str) -> str:
    for keys, desk in _DESK_RULES:
        if any(key in text for key in keys):
            return desk
    return ""


def _nouns(text: str) -> list[str]:
    result: list[str] = []
    for token in _TOKEN_RE.findall(text or ""):
        stem = _PARTICLE_RE.sub("", token)
        # 물가 ends in 가. Stripping that leaves one syllable, so the word itself stays.
        word = stem if len(stem) > 1 else token
        if len(word) > 1 and not word.endswith(("다", "요")):
            result.append(word[:30])
    return list(dict.fromkeys(result))


def _best_term(noun: str, table: tuple[tuple[str, str], ...]) -> tuple[str, str] | None:
    folded = noun.casefold()
    best: tuple[str, str] | None = None
    for term, code in table:
        if " " in term:
            continue
        folded_term = term.casefold()
        if folded == folded_term or folded.endswith(folded_term):
            if best is None or len(term) > len(best[0]):
                best = (term, code)
    return best


def _phrase_hits(blob: str, table: tuple[tuple[str, str], ...]) -> list[tuple[str, int]]:
    """Match English phrases on the raw text. Short stems would hit unrelated words."""
    folded = blob.casefold()
    found: list[tuple[str, int]] = []
    for term, code in table:
        if not term.isascii():
            continue
        needle = term.casefold()
        if " " not in term and len(needle) < 5:
            continue
        at = folded.find(needle)
        if at >= 0:
            found.append((code, at))
    return found


def _fallback_facets(source_facets: dict | None) -> dict:
    raw = source_facets if isinstance(source_facets, dict) else {}
    desk = str(raw.get("default_desk") or "").strip()
    domain = str(raw.get("domain") or "").strip()
    geo = str(raw.get("geo") or "").strip()
    if desk and not domain and "." in desk:
        domain = desk.split(".", 1)[0]
    desks = [desk] if desk else []
    domains = [domain] if domain else []
    geos = [geo] if geo else []
    weights = {desk: 1.0} if desk else {}
    return {"domain": domains, "desk": desks, "geo": geos, "weights": weights}


def classify_facets(title: str, text: str, source_facets: dict | None = None) -> dict:
    """Map a headline and body to 1–3 weighted desks. Registry facets are the fallback."""
    blob = f"{title or ''}\n{text or ''}"
    desk_pos: dict[str, int] = {}
    desk_weight: dict[str, int] = {}
    geo_pos: dict[str, int] = {}
    for noun in _nouns(blob):
        desk_hit = _best_term(noun, _DESK_TERMS)
        if desk_hit is not None:
            term, desk = desk_hit
            at = blob.find(term)
            desk_pos.setdefault(desk, at if at >= 0 else 10**9)
            desk_weight[desk] = desk_weight.get(desk, 0) + 1
        geo_hit = _best_term(noun, _GEO_TERMS)
        if geo_hit is not None:
            term, geo = geo_hit
            at = blob.find(term)
            geo_pos.setdefault(geo, at if at >= 0 else 10**9)
    for desk, at in _phrase_hits(blob, _DESK_TERMS):
        desk_pos.setdefault(desk, at)
        desk_weight[desk] = desk_weight.get(desk, 0) + 1
    for geo, at in _phrase_hits(blob, _GEO_TERMS):
        geo_pos.setdefault(geo, at)
    if not desk_weight:
        facets = _fallback_facets(source_facets)
        if geo_pos:
            facets["geo"] = sorted(geo_pos, key=lambda geo: (geo_pos[geo], geo))
        return facets
    ordered = sorted(desk_weight, key=lambda desk: (desk_pos.get(desk, 10**9), -desk_weight[desk], desk))
    selected = ordered[:_MAX_DESKS]
    total = float(sum(desk_weight[desk] for desk in selected))
    weights = {desk: desk_weight[desk] / total for desk in selected}
    domains: list[str] = []
    for desk in selected:
        domain = desk.split(".", 1)[0]
        if domain not in domains:
            domains.append(domain)
    geos = sorted(geo_pos, key=lambda geo: (geo_pos[geo], geo))
    if not geos:
        fallback_geo = str((source_facets or {}).get("geo") or "").strip()
        if fallback_geo:
            geos = [fallback_geo]
    return {"domain": domains, "desk": selected, "geo": geos, "weights": weights}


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
    return _matching_bands(minhash_signature(a), minhash_signature(b))


def _matching_bands(left: tuple, right: tuple) -> bool:
    shared = sum(1 for band_a, band_b in zip(left, right) if band_a == band_b)
    return shared >= _NEAR_DUP_BANDS


_DATE_RE = re.compile(
    r"(?P<y>20\d{2})\s*[년./-]\s*(?P<m>\d{1,2})\s*[월./-]\s*(?P<d>\d{1,2})"
)
_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_ACTOR_RE = re.compile(r"[가-힣A-Za-z0-9&.]{2,24}(?:은|는|이|가|부|처|원|사|청|회|은행)")
_LEAD_BYLINE = re.compile(
    r"^(?:\([^)\n]{1,30}=[^)\n]{1,30}\)\s*)?(?:[가-힣]{2,5}\s+)*(?:기자|특파원)\s*[=:]\s*"
)
_BYLINE_ONLY = re.compile(r"(기자|특파원)\s*$|@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_BOILERPLATE = (
    "전체 내용을 이해하기 위해서는 기사 본문과 함께 읽어야 합니다",
    "인공지능이 자동으로 줄인",
    "저작권자",
    "제보는 카카오톡",
    "재판매 및 DB",
    "무단전재",
    "재배포 금지",
)
_MAX_BULLETS = 5
_CLAUSE_MAX = 120
_SIGNED_MARKS = ("crtfc_key=", "servicekey=", "api_key=", "apikey=")


def http_cache_path(url: str, cache_path):
    """Signed query URLs must not be stored in the HTTP cache."""
    folded = (url or "").lower()
    if any(mark in folded for mark in _SIGNED_MARKS):
        return None
    return cache_path


def _clauses(text: str) -> list[str]:
    """Split on sentence ends. A dot between digits, as in 4.8 or 3.50, stays inside the clause."""
    parts: list[str] = []
    start = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\n":
            piece = text[start:index].strip()
            if piece:
                parts.append(piece)
            start = index + 1
        elif char in ".!?。":
            prev_digit = index > 0 and text[index - 1].isdigit()
            next_digit = index + 1 < length and text[index + 1].isdigit()
            if char == "." and prev_digit and next_digit:
                index += 1
                continue
            nxt = text[index + 1] if index + 1 < length else ""
            if nxt == "" or nxt.isspace():
                piece = text[start : index + 1].strip()
                if piece:
                    parts.append(piece)
                index += 1
                while index < length and text[index].isspace() and text[index] != "\n":
                    index += 1
                start = index
                continue
        index += 1
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _is_boilerplate(sentence: str) -> bool:
    if sentence.startswith(("송고 ", "수정 ", "[사진", "[자료사진")):
        return True
    if any(phrase in sentence for phrase in _BOILERPLATE):
        return True
    if _BYLINE_ONLY.search(sentence) and _DATE_RE.search(sentence) is None and _NUM_RE.search(sentence) is None:
        return True
    return False


def _without_byline(sentence: str, source: str) -> str:
    match = _LEAD_BYLINE.match(sentence)
    if match is None:
        return "" if _is_boilerplate(sentence) else sentence
    rest = sentence[match.end() :].strip()
    if rest and rest in source and not _is_boilerplate(rest):
        return rest
    return ""


def _is_fact(sentence: str) -> bool:
    dated = _DATE_RE.search(sentence)
    return dated is not None or (_NUM_RE.search(sentence) is not None and _ACTOR_RE.search(sentence) is not None)


def _fact_clauses(text: str) -> list[str]:
    found: list[str] = []
    statements: list[str] = []
    seen: set[str] = set()
    for raw in _clauses(text):
        sentence = _without_byline(raw.strip(), text)
        if sentence in seen or not 16 <= len(sentence) <= _CLAUSE_MAX:
            continue
        if _is_boilerplate(sentence) or sentence not in text:
            continue
        seen.add(sentence)
        if _is_fact(sentence):
            found.append(sentence)
        elif sentence.endswith(("했다.", "한다.", "됐다.", "된다.", "혔다.", "졌다.", "놨다.", "썼다.",
                                "고 있다.", "바 있다.", "계획이다.", "전망이다.", "등이다.", "했습니다.", "혔습니다.")) \
                and (_ACTOR_RE.search(sentence) or "에 따르면" in sentence):
            statements.append(sentence)
        elif re.search(r"\d[천만억]?(?:명|개사|건|원|달러)", sentence):
            statements.append(sentence)
    return found + statements


def fact_chronology(clauses: list[str]) -> list[dict]:
    from mangroo.engine.article_analyzer import parse_explicit_dates

    rows: list[dict] = []
    for sentence in clauses:
        for dated in parse_explicit_dates(sentence):
            rows.append({"date": dated["when"], "text": sentence})
    return sorted(rows, key=lambda row: (row["date"], row["text"]))


def _spans_in(host: str, clauses: list[str]) -> list[dict]:
    spans: list[dict] = []
    cursor = 0
    for sentence in clauses:
        start = host.find(sentence, cursor)
        if start < 0:
            start = host.find(sentence)
        if start < 0 or host[start : start + len(sentence)] != sentence:
            continue
        spans.append({"quote": sentence, "char_start": start, "char_end": start + len(sentence)})
        cursor = start + len(sentence)
    return spans


def article_to_digest(text: str, *, limit: int = RSS_SUMMARY_MAX_CHARS) -> dict:
    """Pick up to five verbatim fact clauses, then join the ones that fit in the stored digest.

    Selection reads the full article before the digest cap. Spans index `digest`, not `text`.
    """
    empty = {"digest": "", "bullets": [], "chronology": [], "evidence_spans": []}
    if not isinstance(text, str) or isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return empty
    chosen: list[str] = []
    used = 0
    candidates = _fact_clauses(text)
    for sentence in candidates:
        extra = len(sentence) + (1 if chosen else 0)
        if used + extra > limit:
            continue
        chosen.append(sentence)
        used += extra
        if len(chosen) >= _MAX_BULLETS:
            break
    if len(chosen) < 4 and len(candidates) >= 4:
        compact = sorted(candidates, key=len)[:4]
        if sum(map(len, compact)) + 3 <= limit:
            chosen = [line for line in candidates if line in compact]
    chosen.sort(key=text.index)
    digest = "\n".join(chosen)
    return {
        "digest": digest,
        "bullets": list(chosen),
        "chronology": fact_chronology(chosen),
        "evidence_spans": _spans_in(digest, chosen),
    }


def attach_fact_pack(doc: dict) -> dict:
    """Keep up to five verbatim sentences that already state a date, actor, or number."""
    if not isinstance(doc, dict):
        return doc
    facts = dict(doc.get("facts") or {})
    body = _plain_body(doc)
    bullets = _fact_clauses(body)[:_MAX_BULLETS]
    facts["bullets"] = bullets
    facts["chronology"] = fact_chronology(bullets)
    facts["evidence_spans"] = _spans_in(body, bullets)
    doc["facts"] = facts
    return doc


def finish_doc(doc: dict) -> dict:
    """Attach 1–3 desk tags and a fact pack. Safe to call again on a stored doc id."""
    if not isinstance(doc, dict):
        return doc
    meta = dict(doc.get("meta") or {})
    title = doc.get("title") if isinstance(doc.get("title"), str) else ""
    given = meta.get("source_facets") if isinstance(meta.get("source_facets"), dict) else None
    if not given:
        given = _registry_facets(doc, meta)
    meta["facets"] = classify_facets(title, _plain_body(doc), given)
    doc["meta"] = meta
    return attach_fact_pack(doc)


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
    title = out.get("title") if isinstance(out.get("title"), str) else ""
    given = meta.get("source_facets") if isinstance(meta.get("source_facets"), dict) else None
    if not given:
        given = _registry_facets(out, meta)
    meta["facets"] = classify_facets(title, _plain_body(out), given)
    body = _plain_body(out)
    if len(body) > MAX_PROMPT_BODY_CHARS:
        body = body[:PROMPT_HEAD_CHARS] + body[-PROMPT_TAIL_CHARS:]
    meta["fenced_body"] = fence_untrusted_doc(body, source=str(out.get("source") or "external"))
    out["meta"] = meta
    return attach_fact_pack(out)


def screen_batch(docs: list[dict]) -> list[dict]:
    """Drop block pages and bait. Mark a later near-duplicate; do not drop it."""
    kept: list[dict] = []
    signatures: list[tuple] = []
    for doc in docs or []:
        screened = screen_document(doc)
        if screened is None:
            continue
        signature = minhash_signature(_signature_text(screened))
        for previous, earlier in zip(signatures, kept):
            if not _matching_bands(signature, previous):
                continue
            meta = dict(screened.get("meta") or {})
            meta["relation"] = "REHASH_OF"
            meta["rehash_of"] = earlier.get("doc_id")
            screened["meta"] = meta
            break
        kept.append(screened)
        signatures.append(signature)
    return kept
