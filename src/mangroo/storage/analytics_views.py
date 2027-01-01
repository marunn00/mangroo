"""Public viz aggregates from the local ledger.

Reads only. Does not create tables, write rows, or select article bodies.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from typing import Any, Iterable

from mangroo.collectors.registry import load_registry, load_taxonomy
from mangroo.collectors.wiki import canonical_term
from mangroo.engine.diff_xray import build_revision_diff

_PRIVATE_MARKS = ("/" + "Users/", "sk-", "ghp_", "github_pat_", "AKIA", "BEGIN PRIVATE")
_WINDOW_MIN = 1
_WINDOW_MAX = 366
_KEYWORD_MAX = 40
_TOP_K_MAX = 50
_SNAPSHOT_HUBS = 10
_MIN_PAIR = 2
_TITLE_CHARS = 180
_DIFF_CHARS = 80
_QUOTE_CHARS = 160
_URL_CHARS = 500
_TEXT_CHARS = 240
_EVENT_CARD_CAP = 8
_CLAIM_CAP = 3
_ACTIVE = timedelta(days=7)
_DORMANT = timedelta(days=30)
_FAILURES_DEGRADED = 3
_NOISE_SHARE = Fraction(1, 2)
_PERIODS = (("24h", timedelta(hours=24)), ("7d", timedelta(days=7)), ("30d", timedelta(days=30)))
_WATERFALL = ("inflow", "dedup", "noise", "primary", "correction")
_LANES = ("disclosure", "policy", "press", "statement")
_STAKE_ORDER = ("gain", "risk", "decision_maker")
_STAKE_LABEL = {"gain": "수혜", "risk": "위험", "decision_maker": "결정"}
_STAGE = {"src": 0, "l1": 1, "l2": 2, "stake": 3}
_BYLINE_KEYS = ("byline", "author", "dc_creator", "creator", "reporter")
_ALIASES = {
    "dart": "dart_filings",
    "opendart": "dart_filings",
    "koneps": "koneps_bid",
    "gdelt": "gdelt_doc",
    "guardian": "guardian_world",
    "wiki": "wiki_rest",
    "wikidata": "wikidata",
    "frontier": "geeknews",
}
_HANGUL = re.compile(r"[가-힣]{2,12}")
_STOP = frozenset(
    {
        "그리고",
        "간의",
        "만에",
        "고려한",
        "그러나",
        "하지만",
        "또는",
        "대한",
        "위해",
        "위한",
        "통해",
        "따른",
        "대해",
        "관련",
        "중심으로",
        "미치는",
        "있는",
        "없는",
        "하는",
        "되는",
        "했다",
        "한다",
        "이다",
        "기자",
        "오늘",
        "이번",
        "지난",
        "올해",
        "내년",
    }
)
_CACHE_LOCK = threading.Lock()
# sqlite3.Connection cannot be weak-referenced. The slot is the live connection id;
# the token also carries the database file, total_changes, and data_version.
_CACHE: dict[int, dict[tuple[Any, ...], Any]] = {}


@dataclass
class _Doc:
    doc_id: str
    event_id: str
    url: str | None
    ingested: datetime | None


@dataclass
class _Event:
    event_id: str
    doc_id: str
    source: str
    source_id: str
    title: str
    summary: str
    url: str | None
    is_correction: bool
    valid_at: str | None
    valid_dt: datetime | None
    ingested: datetime | None
    ingested_raw: str | None
    bucket: str | None
    beat: str | None
    modality: str | None
    tier: str | None
    byline: str | None
    mode: str | None
    revision_count: int
    domains: dict[str, Fraction] = field(default_factory=dict)
    desks: dict[str, Fraction] = field(default_factory=dict)
    stakeholders: dict[str, list[str]] = field(default_factory=dict)
    tokens: tuple[str, ...] = ()


@dataclass
class _Corpus:
    events: list[_Event]
    docs: list[_Doc]
    hops_ready: bool
    hops: list[tuple[str, str, int]]
    claims: dict[str, list[tuple[str, str]]]
    statements: set[str]
    health: dict[str, tuple[int, str | None, str | None]]
    registry: dict[str, dict[str, Any]]
    taxonomy: dict[str, Any]
    spans: dict[str, tuple[str | None, str | None]]
    diffs: dict[str, list[str | None]]


def parse_window(raw: str | None) -> int:
    if raw is None or raw == "":
        return 30
    if not isinstance(raw, str) or not raw.isdigit():
        raise ValueError("window must be an integer from 1 to 366")
    value = int(raw)
    if value < _WINDOW_MIN or value > _WINDOW_MAX:
        raise ValueError("window must be an integer from 1 to 366")
    return value


def parse_domain(raw: str | None, taxonomy: dict[str, Any] | None = None) -> str | None:
    if raw is None or str(raw).strip() == "":
        return None
    code = str(raw).strip()
    domains = (taxonomy or load_taxonomy()).get("domains") or {}
    if code not in domains:
        raise ValueError("domain is not in the taxonomy")
    return code


def parse_keyword(raw: str | None) -> str:
    if not isinstance(raw, str):
        raise ValueError("q is required")
    text = " ".join(raw.split())
    if not text or len(text) > _KEYWORD_MAX:
        raise ValueError("q must be 1 to 40 characters")
    if not re.search(r"[0-9A-Za-z가-힣]", text):
        raise ValueError("q must contain a letter or digit")
    if any(mark in text for mark in _PRIVATE_MARKS):
        raise ValueError("q is not a public term")
    return text


def _now(value: str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    parsed = _parse_time(value)
    if parsed is None:
        raise ValueError("now must be an ISO timestamp")
    return parsed


def _parse_time(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: str | None) -> str | None:
    if _parse_time(value) is None:
        return None
    return value.strip() if isinstance(value, str) else None


def _public_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text.startswith(("https://", "http://")) or len(text) > _URL_CHARS:
        return None
    if any(mark in text for mark in _PRIVATE_MARKS):
        return None
    return text


def _clip(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text or any(mark in text for mark in _PRIVATE_MARKS):
        return None
    if len(text) > limit:
        text = text[:limit].rstrip()
    return text or None


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def _fetch(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    try:
        return list(conn.execute(sql, params))
    except sqlite3.OperationalError:
        return []


def _json_obj(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None


def _fraction(value: Any) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return Fraction(0)
    if value <= 0 or value != value or value == float("inf"):
        return Fraction(0)
    return Fraction(value).limit_denominator(1000)


def _shares(pairs: list[tuple[str, Fraction]]) -> dict[str, Fraction]:
    usable = [(key, weight) for key, weight in pairs if weight > 0]
    if not usable:
        return {}
    total = sum((weight for _, weight in usable), start=Fraction(0))
    if total <= 0:
        return {}
    return {key: weight / total for key, weight in usable}


def _allocate(weights: dict[str, Fraction]) -> dict[str, int]:
    raw = sum(weights.values(), start=Fraction(0))
    if raw.denominator != 1:
        target = int(raw)
    else:
        target = int(raw)
    keys = list(weights)
    if target <= 0:
        return {key: 0 for key in keys}
    quotas = {key: weights[key] for key in keys}
    if raw != target:
        quotas = {key: (weights[key] * target / raw) if raw else Fraction(0) for key in keys}
    base = {key: int(quotas[key]) for key in keys}
    left = target - sum(base.values())
    order = sorted(keys, key=lambda key: (-(quotas[key] - base[key]), key))
    for key in order:
        if left <= 0:
            break
        base[key] += 1
        left -= 1
    return base


def _allocate_to(weights: dict[str, Fraction], target: int) -> dict[str, int]:
    if target <= 0 or not weights:
        return {key: 0 for key in weights}
    raw = sum(weights.values(), start=Fraction(0))
    if raw <= 0:
        return {key: 0 for key in weights}
    quotas = {key: weights[key] * target / raw for key in weights}
    base = {key: int(quotas[key]) for key in weights}
    left = target - sum(base.values())
    order = sorted(weights, key=lambda key: (-(quotas[key] - base[key]), key))
    for key in order:
        if left <= 0:
            break
        base[key] += 1
        left -= 1
    return base


def _registry_map() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for source in load_registry().get("sources") or []:
        if isinstance(source, dict) and source.get("id"):
            found[str(source["id"])] = source
    return found


def _source_id(source: str, explicit: str | None, registry: dict[str, dict[str, Any]]) -> str:
    if explicit and explicit in registry:
        return explicit
    if explicit:
        return explicit
    alias = _ALIASES.get(source)
    if alias and alias in registry:
        return alias
    return source or alias or "unknown"


def _explicit_byline(raw: dict[str, Any], institution: str) -> str | None:
    for key in _BYLINE_KEYS:
        value = raw.get(key)
        if not isinstance(value, str):
            continue
        text = " ".join(value.split())
        if not text or len(text) > 40 or "\n" in value:
            continue
        if text.casefold() == institution.casefold():
            continue
        if text.lower().startswith(("http://", "https://")):
            continue
        if any(mark in text for mark in _PRIVATE_MARKS):
            continue
        return text
    return None


def _tokens(title: str) -> tuple[str, ...]:
    found: list[str] = []
    seen: set[str] = set()
    for token in _HANGUL.findall(title or ""):
        if token in _STOP or token in seen:
            continue
        seen.add(token)
        found.append(token)
    return tuple(found)


def _load(conn: sqlite3.Connection, *, live_only: bool = False) -> _Corpus:
    taxonomy = load_taxonomy()
    registry = _registry_map()
    domain_codes = set((taxonomy.get("domains") or {}))
    desk_codes = set((taxonomy.get("desks") or {}))
    facets: dict[str, list[tuple[str, str, Fraction]]] = defaultdict(list)
    for event_id, facet_type, code, weight in _fetch(
        conn, "SELECT event_id, facet_type, code, weight FROM event_facets"
    ):
        if facet_type not in ("domain", "desk") or not isinstance(code, str):
            continue
        if facet_type == "domain" and code not in domain_codes:
            continue
        if facet_type == "desk" and code not in desk_codes:
            continue
        facets[str(event_id)].append((str(facet_type), code, _fraction(weight)))

    events: list[_Event] = []
    for row in _fetch(
        conn,
        """
        SELECT event_id, doc_id, source, title, summary, url, is_correction,
               valid_at, ingested_at, revision_count,
               json_extract(meta_json, '$.extract.neutral_bucket'),
               json_extract(meta_json, '$.extract.stakeholders'),
               json_extract(meta_json, '$.source_id'),
               json_extract(meta_json, '$.authority_tier'),
               json_extract(meta_json, '$.tier'),
               json_extract(meta_json, '$.beat'),
               json_extract(meta_json, '$.modality'),
               json_extract(meta_json, '$.byline'),
               json_extract(meta_json, '$.author'),
               json_extract(meta_json, '$.dc_creator'),
               json_extract(meta_json, '$.creator'),
               json_extract(meta_json, '$.reporter'),
               json_extract(meta_json, '$.collection_mode')
        FROM events_current
        WHERE status = 'active'
        """,
    ):
        (
            event_id, doc_id, source, title, summary, url, is_correction,
            valid_at, ingested_at, revision_count, bucket, stakeholders,
            source_explicit, authority, tier, beat, modality,
            byline, author, dc_creator, creator, reporter, mode,
        ) = row
        if live_only and mode != "live":
            continue
        resolved = _source_id(str(source or ""), str(source_explicit) if source_explicit else None, registry)
        institution = str((registry.get(resolved) or {}).get("name") or resolved)
        byline_map = {
            "byline": byline,
            "author": author,
            "dc_creator": dc_creator,
            "creator": creator,
            "reporter": reporter,
        }
        people = _json_obj(stakeholders)
        roles: dict[str, list[str]] = {key: [] for key in _STAKE_ORDER}
        if isinstance(people, dict):
            for key in _STAKE_ORDER:
                values = people.get(key)
                if not isinstance(values, list):
                    continue
                for name in values:
                    cleaned = _clip(name, 40)
                    if cleaned and cleaned not in roles[key]:
                        roles[key].append(cleaned)
        desk_pairs = [(code, weight) for kind, code, weight in facets.get(str(event_id), []) if kind == "desk"]
        domain_pairs = [(code, weight) for kind, code, weight in facets.get(str(event_id), []) if kind == "domain"]
        desk_share = _shares(desk_pairs)
        if desk_share:
            domain_share: dict[str, Fraction] = defaultdict(lambda: Fraction(0))
            for code, share in desk_share.items():
                domain_share[code.split(".", 1)[0]] += share
            domains = dict(domain_share)
        else:
            domains = _shares(domain_pairs)
            desk_share = {}
        title_text = str(title or "")
        events.append(
            _Event(
                event_id=str(event_id),
                doc_id=str(doc_id),
                source=str(source or ""),
                source_id=resolved,
                title=title_text,
                summary=str(summary or ""),
                url=_public_url(url),
                is_correction=bool(is_correction),
                valid_at=_iso(str(valid_at) if valid_at else None),
                valid_dt=_parse_time(str(valid_at) if valid_at else None),
                ingested=_parse_time(str(ingested_at) if ingested_at else None),
                ingested_raw=_iso(str(ingested_at) if ingested_at else None),
                bucket=str(bucket) if isinstance(bucket, str) else None,
                beat=str(beat) if isinstance(beat, str) else None,
                modality=str(modality) if isinstance(modality, str) else None,
                tier=str(authority or tier) if (authority or tier) else None,
                byline=_explicit_byline(byline_map, institution),
                mode=str(mode) if isinstance(mode, str) else None,
                revision_count=int(revision_count or 0),
                domains=domains,
                desks=desk_share,
                stakeholders=roles,
                tokens=_tokens(title_text),
            )
        )

    current_docs = {event.doc_id for event in events}
    docs: list[_Doc] = []
    for doc_id, event_id, url, ingested_at, mode in _fetch(
        conn,
        """
        SELECT doc_id, event_id, url, ingested_at,
               json_extract(meta_json, '$.collection_mode')
        FROM canonical_docs
        """,
    ):
        if live_only and mode != "live":
            continue
        if str(doc_id) in current_docs:
            continue
        docs.append(
            _Doc(
                doc_id=str(doc_id),
                event_id=str(event_id),
                url=_public_url(url),
                ingested=_parse_time(str(ingested_at) if ingested_at else None),
            )
        )

    hops_ready = _has_table(conn, "concept_hops")
    hop_count = 0
    hops: list[tuple[str, str, int]] = []
    if hops_ready:
        counted = _fetch(conn, "SELECT COUNT(*) FROM concept_hops")
        hop_count = int(counted[0][0]) if counted else 0
        if hop_count:
            hops = [
                (str(origin), str(destination), int(hop))
                for origin, destination, hop in _fetch(
                    conn,
                    "SELECT origin, destination, hop FROM concept_hops WHERE hop IN (1, 2)",
                )
            ]
    claims: dict[str, list[tuple[str, str]]] = defaultdict(list)
    if _has_table(conn, "claims"):
        for event_id, doc_id, quote in _fetch(
            conn, "SELECT event_id, source_doc_id, quote FROM claims"
        ):
            text = _clip(quote, _QUOTE_CHARS)
            if text:
                claims[str(event_id)].append((str(doc_id), text))
    statements: set[str] = set()
    if _has_table(conn, "speaker_statements"):
        for (url,) in _fetch(conn, "SELECT source_url FROM speaker_statements"):
            public = _public_url(url)
            if public:
                statements.add(public)
    health: dict[str, tuple[int, str | None, str | None]] = {}
    if _has_table(conn, "source_health"):
        for source_id, failures, cooldown, last_ok in _fetch(
            conn,
            "SELECT source_id, consecutive_failures, cooldown_started, last_ok_at FROM source_health",
        ):
            health[str(source_id)] = (
                int(failures or 0),
                str(cooldown) if cooldown else None,
                _iso(str(last_ok) if last_ok else None),
            )
    spans, diffs = _revision_marks(conn, events)
    return _Corpus(
        events=events,
        docs=docs,
        hops_ready=hops_ready and hop_count > 0,
        hops=hops,
        claims=claims,
        statements=statements,
        health=health,
        registry=registry,
        taxonomy=taxonomy,
        spans=spans,
        diffs=diffs,
    )


def _revision_marks(
    conn: sqlite3.Connection, events: list[_Event]
) -> tuple[dict[str, tuple[str | None, str | None]], dict[str, list[str | None]]]:
    spans = {
        str(event_id): (_iso(str(start) if start else None), _iso(str(end) if end else None))
        for event_id, start, end in _fetch(
            conn,
            "SELECT event_id, MIN(valid_at), MAX(valid_at) FROM event_revisions GROUP BY event_id",
        )
    }
    diffs: dict[str, list[str | None]] = {}
    multi = [event.event_id for event in events if event.revision_count > 1]
    if not multi:
        return spans, diffs
    grouped: dict[str, list[str]] = defaultdict(list)
    for offset in range(0, len(multi), 200):
        chunk = multi[offset : offset + 200]
        marks = ",".join("?" for _ in chunk)
        rows = _fetch(
            conn,
            f"""
            SELECT event_id, substr(summary, 1, 200)
            FROM (
                SELECT event_id, event_seq, summary,
                       ROW_NUMBER() OVER (
                           PARTITION BY event_id ORDER BY
                             CASE WHEN event_seq NOT GLOB '*[^0-9]*' THEN length(ltrim(event_seq, '0')) END DESC,
                             event_seq DESC, valid_at DESC, revision_id DESC
                       ) AS rn
                FROM event_revisions
                WHERE event_id IN ({marks})
            )
            WHERE rn <= 2 ORDER BY event_id, rn DESC
            """,
            tuple(chunk),
        )
        for event_id, summary in rows:
            grouped[str(event_id)].append(str(summary or ""))
    for event_id, ordered in grouped.items():
        if len(ordered) < 2:
            diffs[event_id] = [None, None, None]
            continue
        built = build_revision_diff(ordered[0], ordered[-1], max_lines=3)
        lines: list[str | None] = []
        for line in built.get("lines") or []:
            summary = line.get("summary") if isinstance(line, dict) else None
            lines.append(_clip(summary, _DIFF_CHARS))
            if len(lines) == 3:
                break
        while len(lines) < 3:
            lines.append(None)
        diffs[event_id] = lines
    return spans, diffs


def _between(moment: datetime | None, start: datetime, end: datetime, *, previous: bool = False) -> bool:
    if moment is None:
        return False
    if previous:
        return start <= moment < end
    return start <= moment <= end


def _window_events(events: Iterable[_Event], start: datetime, end: datetime, *, previous: bool = False) -> list[_Event]:
    return [event for event in events if _between(event.ingested, start, end, previous=previous)]


def _trace(rows: Iterable[Any]) -> list[dict[str, str | None]]:
    found: list[dict[str, str | None]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (row.event_id, row.doc_id)
        if key in seen:
            continue
        seen.add(key)
        found.append({"event_id": row.event_id, "doc_id": row.doc_id, "source_url": row.url})
    found.sort(key=lambda item: (item["event_id"] or "", item["doc_id"] or ""))
    return found


def _blindspots(corpus: _Corpus, events: list[_Event]) -> int | None:
    if not corpus.hops_ready:
        return None
    scope = {event.event_id for event in events}
    if len(scope) < 2:
        return 0
    best: dict[str, int] = {}
    for origin, destination, hop in corpus.hops:
        if origin not in scope or destination not in scope or origin == destination:
            continue
        if hop not in (1, 2):
            continue
        current = best.get(destination)
        if current is None or hop < current:
            best[destination] = hop
    return sum(1 for hop in best.values() if hop == 2)


def _period_counts(events: list[_Event], taxonomy: dict[str, Any]) -> list[dict[str, Any]]:
    domains = taxonomy.get("domains") or {}
    desks = taxonomy.get("desks") or {}
    domain_weights: dict[str, Fraction] = {code: Fraction(0) for code in domains}
    desk_weights: dict[str, dict[str, Fraction]] = {code: {} for code in domains}
    members: dict[str, list[_Event]] = {code: [] for code in domains}
    desk_members: dict[str, list[_Event]] = defaultdict(list)
    for event in events:
        if not event.domains:
            continue
        for code, share in event.domains.items():
            if code in domain_weights:
                domain_weights[code] += share
                members[code].append(event)
        for code, share in event.desks.items():
            domain = code.split(".", 1)[0]
            if domain not in domains or code not in desks:
                continue
            desk_weights[domain][code] = desk_weights[domain].get(code, Fraction(0)) + share
            desk_members[code].append(event)
    allocated = _allocate({code: weight for code, weight in domain_weights.items() if weight > 0})
    rows = []
    for code, label in domains.items():
        count = allocated.get(code, 0)
        child_alloc = _allocate_to(desk_weights.get(code) or {}, count)
        children = []
        for desk, desk_label in desks.items():
            if not desk.startswith(code + "."):
                continue
            child_count = child_alloc.get(desk, 0)
            if child_count == 0 and desk not in desk_members:
                continue
            if child_count == 0:
                continue
            children.append(
                {
                    "code": desk,
                    "label": desk_label,
                    "count": child_count,
                    "provenance": _trace(desk_members.get(desk, [])),
                }
            )
        rows.append(
            {
                "code": code,
                "label": label,
                "count": count,
                "provenance": _trace(members.get(code, [])),
                "children": children,
            }
        )
    return rows


def _with_delta(current: list[dict[str, Any]], previous: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prev_domains = {row["code"]: row for row in previous}
    merged = []
    for row in current:
        prev = prev_domains.get(row["code"]) or {"count": 0, "children": []}
        prev_children = {child["code"]: child["count"] for child in prev["children"]}
        children = []
        seen = set()
        for child in row["children"]:
            seen.add(child["code"])
            children.append(
                {
                    "code": child["code"],
                    "label": child["label"],
                    "count": child["count"],
                    "delta": child["count"] - prev_children.get(child["code"], 0),
                    "provenance": child["provenance"],
                    "children": [],
                }
            )
        for child in prev["children"]:
            if child["code"] in seen or child["count"] == 0:
                continue
            children.append(
                {
                    "code": child["code"],
                    "label": child["label"],
                    "count": 0,
                    "delta": -child["count"],
                    "provenance": [],
                    "children": [],
                }
            )
        merged.append(
            {
                "code": row["code"],
                "label": row["label"],
                "count": row["count"],
                "delta": row["count"] - int(prev["count"]),
                "provenance": row["provenance"],
                "children": children,
            }
        )
    return merged


def _headline_domains(current: list[_Event], previous: list[_Event], taxonomy: dict[str, Any]) -> list[dict[str, Any]]:
    rows = _with_delta(_period_counts(current, taxonomy), _period_counts(previous, taxonomy))
    return [
        {
            "code": row["code"],
            "label": row["label"],
            "count": row["count"],
            "delta": row["delta"],
            "provenance": row["provenance"],
        }
        for row in rows
    ]


def _breakdown(events: list[_Event], end: datetime, taxonomy: dict[str, Any]) -> list[dict[str, Any]]:
    periods: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
    for name, length in _PERIODS:
        current = _window_events(events, end - length, end)
        previous = _window_events(events, end - (length * 2), end - length, previous=True)
        periods[name] = (_period_counts(current, taxonomy), _period_counts(previous, taxonomy))
    domains = taxonomy.get("domains") or {}
    rows = []
    for code, label in domains.items():
        node: dict[str, Any] = {"code": code, "label": label, "periods": {}, "children": []}
        child_index: dict[str, dict[str, Any]] = {}
        for name, _length in _PERIODS:
            current_rows, previous_rows = periods[name]
            current = next(row for row in current_rows if row["code"] == code)
            previous = next(row for row in previous_rows if row["code"] == code)
            node["periods"][name] = {"count": current["count"], "delta": current["count"] - previous["count"]}
            prev_children = {child["code"]: child["count"] for child in previous["children"]}
            seen = set()
            for child in current["children"]:
                seen.add(child["code"])
                slot = child_index.setdefault(
                    child["code"],
                    {
                        "code": child["code"],
                        "label": child["label"],
                        "periods": {},
                        "children": [],
                        "provenance": child["provenance"],
                    },
                )
                slot["periods"][name] = {
                    "count": child["count"],
                    "delta": child["count"] - prev_children.get(child["code"], 0),
                }
            for child in previous["children"]:
                if child["code"] in seen:
                    continue
                slot = child_index.setdefault(
                    child["code"],
                    {
                        "code": child["code"],
                        "label": child["label"],
                        "periods": {},
                        "children": [],
                        "provenance": [],
                    },
                )
                slot["periods"].setdefault(name, {"count": 0, "delta": -child["count"]})
        for child in child_index.values():
            for name, _length in _PERIODS:
                child["periods"].setdefault(name, {"count": 0, "delta": 0})
            if any(child["periods"][name]["count"] or child["periods"][name]["delta"] for name, _ in _PERIODS):
                node["children"].append(child)
        current_30 = periods["30d"][0]
        match = next(row for row in current_30 if row["code"] == code)
        node["provenance"] = match["provenance"]
        rows.append(node)
    return rows


def _classes(events: list[_Event]) -> dict[str, list[_Event]]:
    grouped = {"noise": [], "primary": [], "correction": [], "other": []}
    for event in events:
        if event.is_correction:
            grouped["correction"].append(event)
        elif event.bucket == "low_signal_noise":
            grouped["noise"].append(event)
        elif event.bucket == "primary_fact":
            grouped["primary"].append(event)
        else:
            grouped["other"].append(event)
    return grouped


def build_warning_and_pnl(
    conn: sqlite3.Connection,
    window_days: int = 30,
    *,
    now: str | None = None,
    live_only: bool = False,
    domain: str | None = None,
) -> dict[str, Any]:
    if isinstance(window_days, bool) or not isinstance(window_days, int) or not _WINDOW_MIN <= window_days <= _WINDOW_MAX:
        raise ValueError("window must be an integer from 1 to 366")
    corpus = _load(conn, live_only=live_only)
    return _warning_from(corpus, window_days=window_days, now=_now(now), domain=domain)


def _warning_from(corpus: _Corpus, *, window_days: int, now: datetime, domain: str | None) -> dict[str, Any]:
    scoped = [event for event in corpus.events if domain is None or domain in event.domains]
    length = timedelta(days=window_days)
    current = _window_events(scoped, now - length, now)
    previous = _window_events(scoped, now - (length * 2), now - length, previous=True)
    day = timedelta(hours=24)
    today = _window_events(scoped, now - day, now)
    yesterday = _window_events(scoped, now - (day * 2), now - day, previous=True)
    grouped = _classes(current)
    dedup = [
        doc
        for doc in corpus.docs
        if _between(doc.ingested, now - length, now)
        and (domain is None or any(doc.event_id == event.event_id and domain in event.domains for event in corpus.events))
    ]
    if domain is not None:
        allowed = {event.event_id for event in scoped}
        dedup = [doc for doc in dedup if doc.event_id in allowed]
    inflow_rows: list[Any] = [*dedup, *current]
    waterfall = [
        ("inflow", len(inflow_rows), _trace(inflow_rows)),
        ("dedup", -len(dedup), _trace(dedup)),
        ("noise", -len(grouped["noise"]), _trace(grouped["noise"])),
        ("primary", len(grouped["primary"]), _trace(grouped["primary"])),
        ("correction", len(grouped["correction"]), _trace(grouped["correction"])),
    ]
    domains = _headline_domains(current, previous, corpus.taxonomy)
    return {
        "delta": len(today) - len(yesterday),
        "corrections": len(grouped["correction"]),
        "contested": sum(1 for event in current if event.bucket == "contested_core"),
        "blindspots": _blindspots(corpus, current),
        "domains": domains,
        "waterfall": [
            {"label": label, "value": value, "subtotal": label == "primary", "provenance": provenance}
            for label, value, provenance in waterfall
        ],
        "breakdown": _breakdown(scoped, now, corpus.taxonomy),
    }


def _lane(event: _Event, statements: set[str]) -> str | None:
    if event.url and event.url in statements:
        return "statement"
    if event.beat == "disclosure" or event.modality == "filing" or event.source in {"dart", "opendart"}:
        return "disclosure"
    if event.beat == "policy" or event.modality == "notice":
        return "policy"
    if event.beat in {"world", "tech"} or event.modality in {"news", "blog", "social", "research"}:
        return "press"
    return None


def build_swimlane_timeline(
    conn: sqlite3.Connection,
    scope: str | None = None,
    *,
    live_only: bool = False,
) -> dict[str, Any]:
    corpus = _load(conn, live_only=live_only)
    return _timeline_from(corpus, scope)


def _timeline_from(corpus: _Corpus, scope: str | None) -> dict[str, Any]:
    if scope is not None and scope not in (corpus.taxonomy.get("domains") or {}):
        raise ValueError("domain is not in the taxonomy")
    items = []
    daily: dict[str, int] = defaultdict(int)
    weekly: dict[str, int] = defaultdict(int)
    for event in corpus.events:
        if scope is not None and scope not in event.domains:
            continue
        lane = _lane(event, corpus.statements)
        if lane is None:
            continue
        start, end = corpus.spans.get(event.event_id, (event.valid_at, None))
        if end == start:
            end = None
        if event.valid_dt is not None:
            day = event.valid_dt.date().isoformat()
            monday = (event.valid_dt - timedelta(days=event.valid_dt.weekday())).date().isoformat()
            daily[day] += 1
            weekly[monday] += 1
        items.append(
            {
                "lane": lane,
                "start": start or event.valid_at,
                "end": end,
                "is_correction": event.is_correction,
                "event_id": event.event_id,
                "doc_id": event.doc_id,
                "source_url": event.url,
                "title": _clip(event.title, _TITLE_CHARS),
                "diff": corpus.diffs.get(event.event_id, [None, None, None]),
            }
        )
    items.sort(key=lambda item: (item["start"] or "", item["event_id"]))
    return {
        "items": items,
        "daily": [{"date": day, "count": daily[day]} for day in sorted(daily)],
        "weekly": [{"date": day, "count": weekly[day]} for day in sorted(weekly)],
    }


def build_relation_sankey(
    conn: sqlite3.Connection,
    domain: str | None = None,
    *,
    window_days: int = 30,
    now: str | None = None,
    live_only: bool = False,
) -> dict[str, Any]:
    if isinstance(window_days, bool) or not isinstance(window_days, int) or not _WINDOW_MIN <= window_days <= _WINDOW_MAX:
        raise ValueError("window must be an integer from 1 to 366")
    corpus = _load(conn, live_only=live_only)
    return _sankey_from(corpus, domain=domain, window_days=window_days, now=_now(now))


def _node(bucket: dict[str, dict[str, Any]], node_id: str, label: str, domain: str | None, source_id: str | None) -> dict[str, Any]:
    node = bucket.get(node_id)
    if node is None:
        node = {
            "id": node_id,
            "label": label,
            "domain": domain,
            "source_id": source_id,
            "event_ids": [],
            "doc_id": None,
            "source_url": None,
            "provenance": [],
            "_events": [],
        }
        bucket[node_id] = node
    return node


def _sankey_from(corpus: _Corpus, *, domain: str | None, window_days: int, now: datetime) -> dict[str, Any]:
    if domain is not None and domain not in (corpus.taxonomy.get("domains") or {}):
        raise ValueError("domain is not in the taxonomy")
    labels = corpus.taxonomy.get("domains") or {}
    desk_labels = corpus.taxonomy.get("desks") or {}
    selected = _window_events(corpus.events, now - timedelta(days=window_days), now)
    nodes: dict[str, dict[str, Any]] = {}
    links: dict[tuple[str, str], int] = defaultdict(int)
    seen_edge: set[tuple[str, str, str]] = set()

    def _link(source: str, target: str, event_id: str) -> None:
        key = (source, target, event_id)
        if key in seen_edge:
            return
        seen_edge.add(key)
        links[(source, target)] += 1

    for event in selected:
        if domain is not None and domain not in event.domains:
            continue
        if not event.domains:
            continue
        source_key = f"src:{event.source_id}"
        source_name = str((corpus.registry.get(event.source_id) or {}).get("name") or event.source_id)
        source = _node(nodes, source_key, source_name, None, event.source_id)
        source["_events"].append(event)
        for desk, _share in event.desks.items():
            domain_code = desk.split(".", 1)[0]
            if domain is not None and domain_code != domain:
                continue
            if domain_code not in labels:
                continue
            l1 = f"l1:{domain_code}"
            l2 = f"l2:{desk}"
            _node(nodes, l1, str(labels.get(domain_code) or domain_code), domain_code, None)["_events"].append(event)
            _node(nodes, l2, str(desk_labels.get(desk) or desk), domain_code, None)["_events"].append(event)
            _link(source_key, l1, event.event_id)
            _link(l1, l2, event.event_id)
            for role in _STAKE_ORDER:
                for name in event.stakeholders.get(role) or []:
                    stake = f"stake:{role}:{name}"
                    label = f"{_STAKE_LABEL[role]} {name}"
                    _node(nodes, stake, label, domain_code, None)["_events"].append(event)
                    _link(l2, stake, event.event_id)
        if not event.desks:
            for domain_code in event.domains:
                if domain is not None and domain_code != domain:
                    continue
                l1 = f"l1:{domain_code}"
                _node(nodes, l1, str(labels.get(domain_code) or domain_code), domain_code, None)["_events"].append(event)
                _link(source_key, l1, event.event_id)
    public_nodes = []
    for node in nodes.values():
        provenance = _trace(node.pop("_events"))
        node["event_ids"] = sorted({item["event_id"] for item in provenance if item["event_id"]})
        node["provenance"] = provenance
        if len(provenance) == 1:
            node["doc_id"] = provenance[0]["doc_id"]
            node["source_url"] = provenance[0]["source_url"]
        public_nodes.append(node)
    public_nodes.sort(key=lambda item: item["id"])
    public_links = [
        {"source": source, "target": target, "value": value}
        for (source, target), value in sorted(links.items())
        if value > 0 and _STAGE[source.split(":", 1)[0]] < _STAGE[target.split(":", 1)[0]]
    ]
    return {"nodes": public_nodes, "links": public_links}


def _baskets(events: list[_Event]) -> list[_Event]:
    return [event for event in events if event.tokens]



def _claims_for(corpus: _Corpus, event: _Event, left: str, right: str) -> list[dict[str, str | None]]:
    blob = f"{event.title}\n{event.summary}"
    found = []
    for doc_id, quote in corpus.claims.get(event.event_id, []):
        if quote not in blob:
            continue
        folded = canonical_term(quote)
        if left not in folded or right not in folded:
            continue
        found.append(
            {
                "quote": quote,
                "doc_id": doc_id,
                "event_id": event.event_id,
                "source_url": event.url,
            }
        )
        if len(found) >= _CLAIM_CAP:
            break
    return found


def _related(corpus: _Corpus, events: list[_Event], keyword: str, top_k: int) -> list[dict[str, Any]]:
    baskets = _baskets(events)
    total = len(baskets)
    key = canonical_term(keyword)
    if total == 0 or not key:
        return []
    counts: dict[str, int] = defaultdict(int)
    labels: dict[str, str] = {}
    pair_events: dict[str, list[_Event]] = defaultdict(list)
    for event in baskets:
        present: dict[str, str] = {}
        for token in event.tokens:
            folded = canonical_term(token)
            if not folded or folded in _STOP:
                continue
            present[folded] = token
            labels.setdefault(folded, token)
        for folded in present:
            counts[folded] += 1
        if key not in present:
            continue
        for folded in present:
            if folded == key:
                continue
            pair_events[folded].append(event)
    key_count = counts.get(key, 0)
    ranked = []
    for token, rows in pair_events.items():
        pairs = len(rows)
        if pairs < _MIN_PAIR or key_count <= 0 or counts[token] <= 0:
            continue
        claims: list[dict[str, str | None]] = []
        for event in rows:
            if len(claims) >= _CLAIM_CAP:
                break
            for claim in _claims_for(corpus, event, key, token):
                claims.append(claim)
                if len(claims) >= _CLAIM_CAP:
                    break
        cards = sorted(rows, key=lambda item: item.valid_at or "", reverse=True)[:_EVENT_CARD_CAP]
        ranked.append(
            {
                "keyword": labels.get(token, token),
                "support": round(pairs / total, 6),
                "confidence": round(pairs / key_count, 6),
                "reverse_confidence": round(pairs / counts[token], 6),
                "lift": round((pairs * total) / (key_count * counts[token]), 6),
                "event_ids": sorted(event.event_id for event in rows),
                "claims": claims,
                "events": [
                    {
                        "event_id": event.event_id,
                        "title": _clip(event.title, _TITLE_CHARS),
                        "doc_id": event.doc_id,
                        "source_url": event.url,
                    }
                    for event in cards
                ],
            }
        )
    ranked.sort(key=lambda item: (-item["lift"], -item["support"], item["keyword"]))
    return ranked[:top_k]


def _hubs(events: list[_Event], limit: int) -> list[dict[str, Any]]:
    grouped: dict[str, list[_Event]] = defaultdict(list)
    labels: dict[str, str] = {}
    for event in _baskets(events):
        seen = set()
        for token in event.tokens:
            folded = canonical_term(token)
            if not folded or folded in _STOP or folded in seen:
                continue
            seen.add(folded)
            labels.setdefault(folded, token)
            grouped[folded].append(event)
    ranked = sorted(grouped.items(), key=lambda item: (-len(item[1]), labels.get(item[0], item[0])))
    rows = []
    for token, bucket in ranked[:limit]:
        rows.append(
            {
                "keyword": labels.get(token, token),
                "count": len(bucket),
                "event_ids": sorted(event.event_id for event in bucket),
                "provenance": _trace(bucket),
            }
        )
    return rows


def wiki_card(term: str, card: dict) -> dict[str, str | None]:
    if not card.get("extract") or card.get("offline"):
        return {"title": term, "extract": None, "url": None}
    return {
        "title": _clip(card.get("title"), _TITLE_CHARS) or term,
        "extract": _clip(card.get("extract"), _TEXT_CHARS),
        "url": _public_url(card.get("url")),
    }


def build_keyword_mba(
    conn: sqlite3.Connection,
    keyword: str | None = None,
    top_k: int = 12,
    *,
    window_days: int = 30,
    now: str | None = None,
    live_only: bool = False,
    domain: str | None = None,
) -> dict[str, Any]:
    if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= _TOP_K_MAX:
        raise ValueError("top_k must be an integer from 1 to 50")
    corpus = _load(conn, live_only=live_only)
    return _mba_from(corpus, keyword, top_k, window_days=window_days, now=_now(now), domain=domain)


def _mba_from(
    corpus: _Corpus,
    keyword: str | None,
    top_k: int,
    *,
    window_days: int,
    now: datetime,
    domain: str | None,
) -> dict[str, Any]:
    if domain is not None and domain not in (corpus.taxonomy.get("domains") or {}):
        raise ValueError("domain is not in the taxonomy")
    selected = [
        event
        for event in _window_events(corpus.events, now - timedelta(days=window_days), now)
        if domain is None or domain in event.domains
    ]
    hubs = _hubs(selected, top_k if keyword is None else _SNAPSHOT_HUBS)
    if keyword is None:
        return {"keyword": None, "wiki": None, "related": [], "hubs": hubs}
    text = parse_keyword(keyword)
    return {
        "keyword": text,
        "wiki": wiki_card(text, {}),
        "related": _related(corpus, selected, text, top_k),
    }


def build_source_reporter_audit(
    conn: sqlite3.Connection,
    *,
    now: str | None = None,
    live_only: bool = False,
    domain: str | None = None,
) -> dict[str, Any]:
    corpus = _load(conn, live_only=live_only)
    return _audit_from(corpus, now=_now(now), domain=domain)


def _degraded(corpus: _Corpus, event: _Event) -> bool:
    for key in (event.source_id, event.source, _ALIASES.get(event.source, "")):
        if not key or key not in corpus.health:
            continue
        failures, cooldown, _last_ok = corpus.health[key]
        if failures >= _FAILURES_DEGRADED or cooldown:
            return True
    return False


def _audit_from(corpus: _Corpus, *, now: datetime, domain: str | None) -> dict[str, Any]:
    if domain is not None and domain not in (corpus.taxonomy.get("domains") or {}):
        raise ValueError("domain is not in the taxonomy")
    groups: dict[tuple[str, str, str], list[_Event]] = defaultdict(list)
    for event in corpus.events:
        if domain is not None and domain not in event.domains:
            continue
        institution = str((corpus.registry.get(event.source_id) or {}).get("name") or event.source_id)
        if event.byline:
            groups[(event.source_id, event.byline, "reporter")].append(event)
        else:
            groups[(event.source_id, institution, "institution")].append(event)
    rows = []
    for (source_id, byline, byline_type), bucket in groups.items():
        registry = corpus.registry.get(source_id) or {}
        last = max(bucket, key=lambda event: event.ingested or datetime.min.replace(tzinfo=timezone.utc))
        noise = sum(1 for event in bucket if event.bucket == "low_signal_noise")
        degraded = any(_degraded(corpus, event) for event in bucket)
        last_dt = last.ingested
        if degraded:
            status = "degraded"
        elif last_dt is None or now - last_dt > _DORMANT:
            status = "dormant"
        elif noise * 2 >= len(bucket):
            status = "low_signal"
        elif now - last_dt <= _ACTIVE:
            status = "active"
        else:
            status = "low_signal"
        tiers = {str(registry.get("authority_tier") or "")}
        if not registry.get("authority_tier"):
            tiers = {event.tier for event in bucket if event.tier}
        tier = next(iter(tiers)) if len(tiers) == 1 else None
        if tier == "":
            tier = None
        ordered = sorted(bucket, key=lambda event: event.ingested or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        rows.append(
            {
                "source_id": source_id,
                "source_name": str(registry.get("name") or source_id),
                "byline": byline,
                "byline_type": byline_type,
                "status": status,
                "tier": tier,
                "last_seen": last.ingested_raw,
                "count": len(bucket),
                "source_url": _public_url(registry.get("url")),
                "inspect_url": _public_url(registry.get("url")),
                "event_ids": sorted(event.event_id for event in bucket),
                "references": [
                    {
                        "title": _clip(event.title, _TITLE_CHARS),
                        "source_url": event.url,
                        "doc_id": event.doc_id,
                        "event_id": event.event_id,
                    }
                    for event in ordered
                ],
            }
        )
    seen_sources = {row["source_id"] for row in rows}
    if domain is None:
        for health_id, (failures, cooldown, last_ok) in corpus.health.items():
            if failures < _FAILURES_DEGRADED and not cooldown:
                continue
            source_id = _source_id(health_id, None, corpus.registry)
            if source_id in seen_sources:
                continue
            registry = corpus.registry.get(source_id) or {}
            institution = str(registry.get("name") or source_id)
            feed = _public_url(registry.get("url"))
            tier = str(registry.get("authority_tier") or "") or None
            rows.append(
                {
                    "source_id": source_id,
                    "source_name": institution,
                    "byline": institution,
                    "byline_type": "institution",
                    "status": "degraded",
                    "tier": tier,
                    "last_seen": last_ok,
                    "count": 0,
                    "source_url": feed,
                    "inspect_url": feed,
                    "event_ids": [],
                    "references": [],
                }
            )
            seen_sources.add(source_id)
    rows.sort(key=lambda row: (row["source_id"], row["byline"]))
    return {"rows": rows}


def _scrub(value: Any) -> Any:
    banned = {"body_text", "raw_text", "fenced_body", "base_report", "profile", "reader_profile", "summary"}
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items() if key not in banned}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, str):
        if any(mark in value for mark in _PRIVATE_MARKS):
            return None
        if value.startswith(("https://", "http://")):
            return value if len(value) <= _URL_CHARS else None
        if len(value) > _TEXT_CHARS:
            return None
        return value
    if isinstance(value, float) and (value != value or value in {float("inf"), float("-inf")}):
        return None
    return value


def _overview_from(corpus: _Corpus, *, window_days: int, domain: str | None, now: datetime) -> dict[str, Any]:
    return _scrub(
        {
            "warning_pnl": _warning_from(corpus, window_days=window_days, now=now, domain=domain),
            "timeline": _timeline_from(corpus, domain),
            "sankey": _sankey_from(corpus, domain=domain, window_days=window_days, now=now),
            "mba_hubs": _mba_from(corpus, None, 12, window_days=window_days, now=now, domain=domain)["hubs"],
            "source_audit": _audit_from(corpus, now=now, domain=domain),
        }
    )


def _index_from(corpus: _Corpus, *, window_days: int, now: datetime) -> dict[str, Any]:
    hubs = _hubs(_window_events(corpus.events, now - timedelta(days=window_days), now), _SNAPSHOT_HUBS)
    index = {}
    for hub in hubs:
        index[hub["keyword"]] = _scrub(
            _mba_from(corpus, hub["keyword"], 12, window_days=window_days, now=now, domain=None)
        )
    return index


def _db_files(conn: sqlite3.Connection) -> tuple[tuple[str, str], ...]:
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
    except sqlite3.Error:
        return ()
    return tuple((str(name), str(file)) for _seq, name, file in rows)


def _cache_token(conn: sqlite3.Connection, kind: str, key: tuple[Any, ...]) -> tuple[Any, ...]:
    version = 0
    try:
        row = conn.execute("PRAGMA data_version").fetchone()
        if row is not None:
            version = int(row[0])
    except sqlite3.Error:
        version = 0
    return (kind, key, int(conn.total_changes), version, _db_files(conn))


def _cached(conn: sqlite3.Connection, kind: str, key: tuple[Any, ...], build: Any) -> Any:
    token = _cache_token(conn, kind, key)
    slot = id(conn)
    with _CACHE_LOCK:
        bucket = _CACHE.get(slot)
        hit = None if bucket is None else bucket.get(token)
    if hit is not None:
        return hit
    value = build()
    with _CACHE_LOCK:
        if len(_CACHE) > 32:
            _CACHE.clear()
        bucket = _CACHE.get(slot)
        if bucket is None:
            bucket = {}
            _CACHE[slot] = bucket
        if len(bucket) > 8:
            bucket.clear()
        bucket[token] = value
    return value


def cached_overview(
    conn: sqlite3.Connection,
    window_days: int = 30,
    domain: str | None = None,
    *,
    now: str | None = None,
) -> dict[str, Any]:
    moment = _now(now)
    stamp = moment.strftime("%Y-%m-%dT%H:%M")

    def build() -> dict[str, Any]:
        corpus = _load(conn)
        return _overview_from(corpus, window_days=window_days, domain=domain, now=moment)

    return _cached(conn, "overview", (window_days, domain, stamp), build)


def cached_keyword(conn: sqlite3.Connection, keyword: str, *, now: str | None = None) -> dict[str, Any]:
    moment = _now(now)
    stamp = moment.strftime("%Y-%m-%dT%H:%M")

    def build() -> dict[str, Any]:
        corpus = _load(conn)
        return _scrub(_mba_from(corpus, keyword, 12, window_days=30, now=moment, domain=None))

    return _cached(conn, "keyword", (canonical_term(keyword), stamp), build)


def build_snapshot_viz(
    conn: sqlite3.Connection,
    *,
    live_only: bool = False,
    now: str | None = None,
    window_days: int = 30,
) -> dict[str, Any]:
    moment = _now(now)
    corpus = _load(conn, live_only=live_only)
    views = _overview_from(corpus, window_days=window_days, domain=None, now=moment)
    # Hop distance can describe a reader's coverage. The public snapshot does not carry that count.
    if isinstance(views.get("warning_pnl"), dict):
        views["warning_pnl"]["blindspots"] = None
    views["mba_index"] = _index_from(corpus, window_days=window_days, now=moment)
    return views


def invalidate_viz_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
