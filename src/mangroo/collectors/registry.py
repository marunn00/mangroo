"""Declarative source registry and per-source health ledger.

No network calls. URLs are checked offline with validate_url(resolve_dns=False).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mangroo.config import FETCH_TIMEOUT_SEC, FORBIDDEN_PROVIDERS
from mangroo.security import validate_url

# a filing day, so a cooled disclosure source waits one cycle instead of spinning
DAILY_CADENCE_SEC = 86400
# a news hour, so a cooled press source is probed on the next hour, not in a loop
HOURLY_CADENCE_SEC = 3600

CADENCE_SEC = {"daily": DAILY_CADENCE_SEC, "hourly": HOURLY_CADENCE_SEC}

_ADAPTER_KINDS = frozenset(
    {"dart", "koneps", "rss", "gdelt", "guardian", "html_diff", "wiki", "frontier", "hn_algolia"}
)
_ID_TO_KIND = {
    "dart_filings": "dart",
    "koneps_pre_spec": "koneps",
    "koneps_bid": "koneps",
    "koneps_award": "koneps",
    "korea_policy_briefing": "rss",
    "ministry_rss": "rss",
    "bok_press_rss": "rss",
    "easylaw_notice_rss": "rss",
    "bok_research_rss": "rss",
    "gdelt_doc": "gdelt",
    "guardian_world": "guardian",
    "geeknews": "frontier",
    "wiki_rest": "wiki",
    "wikidata": "wiki",
    "yna_politics": "rss",
    "yna_economy": "rss",
    "yna_industry": "rss",
    "yna_international": "rss",
    "aitimes_kr": "rss",
    "openai_news": "rss",
    "deepmind_blog": "rss",
    "huggingface_blog": "rss",
    "hn_algolia": "hn_algolia",
}

_DEFAULT_REGISTRY = Path(__file__).resolve().parents[3] / "sources" / "registry.json"
_DEFAULT_TAXONOMY = Path(__file__).resolve().parents[3] / "contracts" / "taxonomy_v1.json"
_ACADEMIC_HOSTS = (
    "openalex.org",
    "arxiv.org",
    "export.arxiv.org",
    "semanticscholar.org",
    "api.semanticscholar.org",
    "pubmed.ncbi.nlm.nih.gov",
    "ncbi.nlm.nih.gov",
)
_FACET_KEYS = ("domain", "default_desk", "geo")
_TIERS = frozenset({"T1", "T2", "T3", "T4"})
_PROFILES = frozenset({"filing_table", "rfp_clause", "news_article", "wiki_summary"})
_SOURCE_FIELDS = (
    "id",
    "kind",
    "authority_tier",
    "beat",
    "chunk_profile",
    "cadence",
    "timeout_sec",
    "enabled",
    "url",
    "name",
)

_CREATE_HEALTH = """
CREATE TABLE IF NOT EXISTS source_health (
    source_id TEXT PRIMARY KEY,
    last_ok_at TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    avg_latency_ms REAL NOT NULL DEFAULT 0,
    bayesian_trust REAL NOT NULL DEFAULT 0.5,
    valid_yield REAL NOT NULL DEFAULT 0,
    n_ok INTEGER NOT NULL DEFAULT 0,
    n_fail INTEGER NOT NULL DEFAULT 0,
    cooldown_started TEXT,
    probe_open INTEGER NOT NULL DEFAULT 0
)
"""


def load_taxonomy(path: Path | None = None) -> dict:
    """Load the orthogonal v1 taxonomy. Does not open a network connection."""
    target = _DEFAULT_TAXONOMY if path is None else Path(path)
    with target.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or data.get("version") != "v1":
        raise ValueError("taxonomy version must be v1")
    return data


def load_registry(path: Path | None = None) -> dict:
    """Load the declarative registry JSON. Does not open a network connection."""
    target = _DEFAULT_REGISTRY if path is None else Path(path)
    with target.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("registry root must be an object")
    return data


def _hostname(url: str) -> str:
    if "://" not in url:
        raise ValueError(f"missing host: {url}")
    authority = url.split("://", 1)[1].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if not authority or "@" in authority:
        raise ValueError(f"userinfo or missing host: {url}")
    if authority.startswith("["):
        end = authority.find("]")
        if end < 0:
            raise ValueError(f"bad host: {url}")
        host = authority[1:end]
    else:
        host = authority.split(":", 1)[0]
    host = host.strip().lower().rstrip(".")
    if not host:
        raise ValueError(f"missing host: {url}")
    return host


def _host_matches(host: str, domain: str) -> bool:
    domain = domain.strip().lower().rstrip(".")
    if not domain:
        return False
    return host == domain or host.endswith("." + domain)


def _banned_domains(banned_sources: list) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for item in banned_sources:
        if not isinstance(item, dict):
            raise ValueError("banned source must be an object")
        banned_id = item.get("id")
        reason = item.get("reason")
        domains = item.get("domains")
        if not isinstance(banned_id, str) or not banned_id.strip():
            raise ValueError("banned source id is required")
        if banned_id in seen_ids:
            raise ValueError(f"duplicate banned id: {banned_id}")
        seen_ids.add(banned_id)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"banned source reason is required: {banned_id}")
        if not isinstance(domains, list) or not domains:
            raise ValueError(f"banned source domains are required: {banned_id}")
        for domain in domains:
            if not isinstance(domain, str) or not domain.strip():
                raise ValueError(f"banned domain must be a host: {banned_id}")
            found.append((banned_id, domain.strip().lower()))
    return found


def _facet_strings(source_id: str, facets: object, taxonomy: dict) -> dict[str, str]:
    if not isinstance(facets, dict):
        raise ValueError(f"{source_id} source_facets must be an object")
    found: dict[str, str] = {}
    for key in _FACET_KEYS:
        value = facets.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{source_id} source_facets.{key} is required")
        found[key] = value.strip()
    domain = found["domain"]
    desk = found["default_desk"]
    geo = found["geo"]
    if domain not in taxonomy["domains"]:
        raise ValueError(f"{source_id} domain is not in the taxonomy")
    if desk not in taxonomy["desks"] or not desk.startswith(domain + "."):
        raise ValueError(f"{source_id} default_desk is not in the taxonomy")
    if geo not in taxonomy["geos"]:
        raise ValueError(f"{source_id} geo is not in the taxonomy")
    return found


def validate_registry(data: dict) -> None:
    """Raise ValueError on schema, banned-domain, or SSRF problems. Offline only."""
    if not isinstance(data, dict):
        raise ValueError("registry must be an object")
    if data.get("version") != 1:
        raise ValueError("registry version must be 1")
    sources = data.get("sources")
    banned = data.get("banned_sources")
    if not isinstance(sources, list) or not isinstance(banned, list):
        raise ValueError("sources and banned_sources must be arrays")
    taxonomy = load_taxonomy()
    legacy = taxonomy.get("legacy_beat_map")
    modalities = taxonomy.get("modalities")
    horizons = taxonomy.get("time_horizons")
    if not isinstance(legacy, dict) or not isinstance(modalities, dict) or not isinstance(horizons, dict):
        raise ValueError("taxonomy axes are incomplete")

    blocked = _banned_domains(banned)
    blocked_ids = {item.get("id") for item in banned if isinstance(item, dict)}
    policy_hosts = [item.strip().lower() for item in FORBIDDEN_PROVIDERS if isinstance(item, str)]
    seen: set[str] = set()

    for src in sources:
        if not isinstance(src, dict):
            raise ValueError("source must be an object")
        missing = [key for key in _SOURCE_FIELDS if key not in src]
        if missing:
            raise ValueError(f"source missing {', '.join(missing)}")
        source_id = src["id"]
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("source id is required")
        if source_id in seen:
            raise ValueError(f"duplicate source id: {source_id}")
        seen.add(source_id)
        if source_id in blocked_ids:
            raise ValueError(f"banned source listed under sources: {source_id}")
        for text_key in ("kind", "beat", "name"):
            if not isinstance(src[text_key], str) or not src[text_key].strip():
                raise ValueError(f"{source_id} {text_key} is required")
        if src["authority_tier"] not in _TIERS:
            raise ValueError(f"{source_id} authority_tier must be T1..T4")
        if src["chunk_profile"] not in _PROFILES:
            raise ValueError(f"{source_id} chunk_profile is not allowed")
        if src["cadence"] not in CADENCE_SEC:
            raise ValueError(f"{source_id} cadence must be daily or hourly")
        timeout = src["timeout_sec"]
        if isinstance(timeout, bool) or timeout != FETCH_TIMEOUT_SEC:
            raise ValueError(f"{source_id} timeout_sec must be {FETCH_TIMEOUT_SEC}")
        if not isinstance(src["enabled"], bool):
            raise ValueError(f"{source_id} enabled must be a boolean")
        url = src["url"]
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ValueError(f"{source_id} url must be concrete https")
        validate_url(url, resolve_dns=False)
        host = _hostname(url)
        url_l = url.lower()
        for _banned_id, domain in blocked:
            if domain in url_l or _host_matches(host, domain):
                raise ValueError(f"banned domain in sources: {host}")
        for domain in policy_hosts:
            if _host_matches(host, domain):
                raise ValueError(f"forbidden provider in sources: {host}")
        for domain in _ACADEMIC_HOSTS:
            if _host_matches(host, domain):
                raise ValueError(f"academic source is not allowed: {host}")
        beat = src["beat"]
        if beat not in legacy:
            raise ValueError(f"{source_id} beat is not in legacy_beat_map")
        _facet_strings(source_id, src.get("source_facets"), taxonomy)
        modality = src.get("modality")
        horizon = src.get("time_horizon")
        if modality not in modalities:
            raise ValueError(f"{source_id} modality is not in the taxonomy")
        if horizon not in horizons:
            raise ValueError(f"{source_id} time_horizon is not in the taxonomy")


def source_by_id(source_id: str, data: dict | None = None) -> dict | None:
    """Return one registry row. Pass data to avoid re-reading the file."""
    rows = (data if data is not None else load_registry()).get("sources") or []
    for src in rows:
        if isinstance(src, dict) and src.get("id") == source_id:
            return src
    return None


def attach_source_meta(doc: dict, source_id: str) -> dict:
    """Copy beat, source facets, source id and tier onto one document."""
    src = source_by_id(source_id)
    if src is None or not isinstance(doc, dict):
        return doc
    meta = dict(doc.get("meta") or {})
    facets = src.get("source_facets") if isinstance(src.get("source_facets"), dict) else {}
    meta["beat"] = src.get("beat")
    meta["source_id"] = src.get("id")
    tier = src.get("authority_tier")
    meta["authority_tier"] = tier
    meta["tier"] = tier
    meta["source_facets"] = {
        "domain": str(facets.get("domain") or ""),
        "default_desk": str(facets.get("default_desk") or ""),
        "geo": str(facets.get("geo") or ""),
    }
    if isinstance(src.get("modality"), str):
        meta["modality"] = src["modality"]
    if isinstance(src.get("time_horizon"), str):
        meta["time_horizon"] = src["time_horizon"]
    doc["meta"] = meta
    return doc


def attach_fixture_meta(doc: dict, beat: str) -> dict:
    """Label a local sample. The category is a legacy beat. No tier is invented."""
    if not isinstance(doc, dict):
        return doc
    legacy = load_taxonomy().get("legacy_beat_map")
    mapped = legacy.get(beat) if isinstance(legacy, dict) else None
    if not isinstance(mapped, dict):
        return doc
    meta = dict(doc.get("meta") or {})
    meta["sample"] = "fixture"
    meta["provider"] = "fixture"
    meta["beat"] = beat
    meta["source_facets"] = {
        "domain": str(mapped.get("domain") or ""),
        "default_desk": str(mapped.get("default_desk") or ""),
        "geo": str(mapped.get("geo") or ""),
    }
    for key in ("tier", "authority_tier", "source_id"):
        meta.pop(key, None)
    doc["meta"] = meta
    return doc


def adapter_kind(source: dict | str) -> str:
    """Return the collector kind. Stored official/press/concept kinds stay valid as-is."""
    if isinstance(source, str):
        if source in _ADAPTER_KINDS:
            return source
        return _ID_TO_KIND.get(source, "")
    if not isinstance(source, dict):
        return ""
    kind = source.get("kind")
    if isinstance(kind, str) and kind in _ADAPTER_KINDS:
        return kind
    source_id = source.get("id")
    if isinstance(source_id, str):
        return _ID_TO_KIND.get(source_id, "")
    return ""


def _parse_now(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


class SourceHealth:
    """File-backed circuit breaker and Beta(1,1) trust for one registry source."""

    def __init__(self, db_path: str | Path) -> None:
        text = str(db_path)
        if text == ":memory:" or "mode=memory" in text:
            raise ValueError("source health requires a file path, not shared memory")
        self.db_path = text
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        # WAL so one health write does not block a reader of the same file.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(_CREATE_HEALTH)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def get(self, source_id: str) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM source_health WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def record_result(
        self,
        source_id: str,
        *,
        ok: bool,
        latency_ms: float,
        valid_yield: float,
        now: str,
    ) -> None:
        row = self._load(source_id)
        n_ok = int(row["n_ok"])
        n_fail = int(row["n_fail"])
        consecutive = int(row["consecutive_failures"])
        avg_latency = float(row["avg_latency_ms"])
        probe_open = int(row["probe_open"])
        cooldown_started = row["cooldown_started"]
        last_ok_at = row["last_ok_at"]
        # Caller ratio is clamped so a bad yield cannot leave 0..1.
        yield_ratio = min(1.0, max(0.0, float(valid_yield)))

        if ok:
            if n_ok == 0:
                avg_latency = float(latency_ms)
            else:
                # One slow call must not erase the recent history.
                avg_latency = (0.8 * avg_latency) + (0.2 * float(latency_ms))
            n_ok += 1
            consecutive = 0
            last_ok_at = now
            cooldown_started = None
            probe_open = 0
        else:
            n_fail += 1
            consecutive += 1
            if probe_open:
                # A failed probe stays cooled and arms the next cycle only.
                cooldown_started = now
                probe_open = 0
            elif consecutive >= 3 and cooldown_started is None:
                # One blip should not drop a T1 source, but three means it is sick.
                cooldown_started = now

        # Beta(1,1) prior stops a single call from looking certain.
        trust = (1 + n_ok) / (2 + n_ok + n_fail)
        self._conn.execute(
            """
            INSERT INTO source_health (
                source_id, last_ok_at, consecutive_failures, avg_latency_ms,
                bayesian_trust, valid_yield, n_ok, n_fail, cooldown_started, probe_open
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
                last_ok_at = excluded.last_ok_at,
                consecutive_failures = excluded.consecutive_failures,
                avg_latency_ms = excluded.avg_latency_ms,
                bayesian_trust = excluded.bayesian_trust,
                valid_yield = excluded.valid_yield,
                n_ok = excluded.n_ok,
                n_fail = excluded.n_fail,
                cooldown_started = excluded.cooldown_started,
                probe_open = excluded.probe_open
            """,
            (
                source_id,
                last_ok_at,
                consecutive,
                avg_latency,
                trust,
                yield_ratio,
                n_ok,
                n_fail,
                cooldown_started,
                probe_open,
            ),
        )
        self._conn.commit()

    def is_available(self, source_id: str, *, now_iso: str, cadence_sec: int) -> bool:
        row = self.get(source_id)
        if row is None or not row["cooldown_started"]:
            return True
        if int(row["probe_open"]):
            return False
        start = _parse_now(row["cooldown_started"])
        now = _parse_now(now_iso)
        if now < start + timedelta(seconds=int(cadence_sec)):
            return False
        self._conn.execute(
            "UPDATE source_health SET probe_open = 1 WHERE source_id = ?",
            (source_id,),
        )
        self._conn.commit()
        return True

    def _load(self, source_id: str) -> dict:
        current = self.get(source_id)
        if current is not None:
            return current
        return {
            "source_id": source_id,
            "last_ok_at": None,
            "consecutive_failures": 0,
            "avg_latency_ms": 0.0,
            "bayesian_trust": 0.5,
            "valid_yield": 0.0,
            "n_ok": 0,
            "n_fail": 0,
            "cooldown_started": None,
            "probe_open": 0,
        }
