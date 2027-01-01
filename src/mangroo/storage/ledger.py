"""SQLite WAL bi-temporal ledger with BEGIN IMMEDIATE serialization and monotonic fold."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from mangroo.collectors.normalizer import classify_facets
from mangroo.collectors.registry import load_registry, load_taxonomy
from mangroo.config import DAILY_LLM_CALL_CAP, SQLITE_BUSY_TIMEOUT_MS
from mangroo.models import stamp_document_extract
from mangroo.security import sanitize_untrusted_text


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_utc_iso(ts: str) -> dt.datetime:
    """Parse ISO-8601 timestamp into timezone-aware UTC datetime for exact comparison."""
    cleaned = (ts or "").strip()
    if not cleaned:
        raise ValueError("Empty ISO-8601 timestamp")
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


_FACET_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL,
    checksum TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_facets (
    event_id TEXT NOT NULL,
    facet_type TEXT NOT NULL,
    code TEXT NOT NULL,
    weight REAL NOT NULL,
    origin TEXT NOT NULL,
    PRIMARY KEY (event_id, facet_type, code)
);
CREATE INDEX IF NOT EXISTS idx_event_facets_type_code
    ON event_facets(facet_type, code, event_id);
"""
_FACET_MIGRATION = "facets-v1"
# Reference desk. Unregistered demo rows stay inside the taxonomy instead of an empty facet.
_UNREGISTERED_SOURCE_FACETS = {"domain": "SOC", "default_desk": "SOC.CITY", "geo": "GLOBAL"}


def _facet_checksum() -> str:
    return hashlib.sha256(_FACET_DDL.encode("utf-8")).hexdigest()


def _one_code(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list) and value and isinstance(value[0], str):
        return value[0].strip()
    return ""


def _mapped_source_facets(mapped: Any) -> dict[str, str]:
    if isinstance(mapped, str):
        code = mapped.strip()
        if "." in code:
            return {"domain": code.split(".", 1)[0], "default_desk": code, "geo": ""}
        return {"domain": code, "default_desk": "", "geo": ""}
    if isinstance(mapped, dict):
        return {
            "domain": _one_code(mapped.get("domain")),
            "default_desk": _one_code(mapped.get("default_desk") or mapped.get("desk")),
            "geo": _one_code(mapped.get("geo")),
        }
    return {"domain": "", "default_desk": "", "geo": ""}


# Collector names that are not registry ids. Generic "rss" is not here: meta.source_id decides which feed.
_COLLECTOR_ALIASES = {
    "dart": "dart_filings",
    "opendart": "dart_filings",
    "koneps": "koneps_bid",
    "gdelt": "gdelt_doc",
    "guardian": "guardian_world",
    "wiki": "wiki_rest",
    "wikidata": "wikidata",
    "frontier": "geeknews",
}


def _registry_key(source: str, meta: dict[str, Any]) -> str:
    source_id = meta.get("source_id")
    if isinstance(source_id, str) and source_id.strip():
        return source_id.strip()
    return source


def source_facet_strings(source: str, meta: dict[str, Any] | None = None) -> dict[str, str]:
    """Registry fallback. meta.source_id wins over a generic source such as rss."""
    info = meta or {}
    explicit = info.get("source_facets")
    if isinstance(explicit, dict) and any(explicit.get(key) for key in ("domain", "default_desk", "geo")):
        return _mapped_source_facets(explicit)
    taxonomy = load_taxonomy()
    beat_map = taxonomy.get("legacy_beat_map") if isinstance(taxonomy.get("legacy_beat_map"), dict) else {}
    alias_map = dict(_COLLECTOR_ALIASES)
    if isinstance(taxonomy.get("source_aliases"), dict):
        alias_map.update({str(key): str(value) for key, value in taxonomy["source_aliases"].items()})
    wanted = _registry_key(source, info)
    key = str(alias_map.get(wanted) or wanted)
    for src in load_registry().get("sources") or []:
        if not isinstance(src, dict):
            continue
        names = {str(src.get("id") or "")}
        aliases = src.get("aliases") or []
        if isinstance(aliases, list):
            names.update(str(alias) for alias in aliases)
        if wanted not in names and key not in names:
            continue
        embedded = src.get("source_facets")
        if isinstance(embedded, dict):
            return _mapped_source_facets(embedded)
        beat = str(src.get("beat") or "")
        mapped = beat_map.get(str(src.get("id") or "")) or beat_map.get(beat) or beat_map.get(wanted)
        resolved = _mapped_source_facets(mapped)
        if any(resolved.values()):
            return resolved
    mapped = beat_map.get(wanted) or beat_map.get(key)
    resolved = _mapped_source_facets(mapped)
    if any(resolved.values()):
        return resolved
    return dict(_UNREGISTERED_SOURCE_FACETS)


def _coerce_facets(raw: Any, taxonomy: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    domains = [code for code in raw.get("domain") or [] if isinstance(code, str) and code.strip()]
    desks = [code for code in raw.get("desk") or [] if isinstance(code, str) and code.strip()]
    geos = [code for code in raw.get("geo") or [] if isinstance(code, str) and code.strip()]
    domains = [code for code in domains if code in (taxonomy.get("domains") or {})]
    desks = [code for code in desks if code in (taxonomy.get("desks") or {})]
    geos = [code for code in geos if code in (taxonomy.get("geos") or {})]
    domains = list(dict.fromkeys(domains))
    desks = [code for code in dict.fromkeys(desks) if not domains or code.split(".", 1)[0] in domains][:3]
    geos = list(dict.fromkeys(geos))
    weights_in = raw.get("weights") if isinstance(raw.get("weights"), dict) else {}
    weights: dict[str, float] = {}
    for code in desks:
        value = weights_in.get(code, 1.0 if code == desks[0] else 0.5)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        number = float(value)
        if number >= 0 and number < float("inf"):
            weights[code] = number
    if desks and not weights:
        weights[desks[0]] = 1.0
    if not domains:
        fallback = _coerce_facets(
            classify_facets("", "", dict(_UNREGISTERED_SOURCE_FACETS)),
            taxonomy,
        )
        return fallback
    return {"domain": domains, "desk": desks, "geo": geos, "weights": weights}


def document_facets(doc: dict[str, Any]) -> dict[str, Any]:
    """Classify one document. Accepts source, title, raw_text, and meta."""
    if not isinstance(doc, dict):
        raise TypeError("doc must be a dict")
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    title = str(doc.get("title") or "")
    text = str(doc.get("raw_text") or doc.get("body_text") or doc.get("text") or "")
    source = str(doc.get("source") or meta.get("source") or "")
    source_facets = source_facet_strings(source, meta)
    return _coerce_facets(classify_facets(title, text, source_facets), load_taxonomy())


class BiTemporalLedger:
    """Single-writer serialized bi-temporal ledger backed by SQLite WAL + FTS5."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    @property
    def write_lock(self) -> threading.RLock:
        return self._lock

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            if str(self.db_path) != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS};")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS canonical_docs (
                    doc_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    rcept_no TEXT,
                    event_id TEXT NOT NULL,
                    event_seq TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    url TEXT NOT NULL,
                    is_correction INTEGER NOT NULL DEFAULT 0,
                    published_at TEXT NOT NULL,
                    ingested_at TEXT NOT NULL,
                    facts_json TEXT NOT NULL DEFAULT '{}',
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS event_revisions (
                    revision_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    event_seq TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    body_text TEXT NOT NULL,
                    url TEXT NOT NULL,
                    is_correction INTEGER NOT NULL DEFAULT 0,
                    valid_at TEXT NOT NULL,
                    invalid_at TEXT,
                    ingested_at TEXT NOT NULL,
                    superseded_by TEXT,
                    status TEXT NOT NULL DEFAULT 'active',
                    facts_json TEXT NOT NULL DEFAULT '{}',
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_rev_event_seq
                    ON event_revisions(event_id, event_seq);
                CREATE INDEX IF NOT EXISTS idx_rev_event_valid
                    ON event_revisions(event_id, valid_at, invalid_at);

                CREATE TABLE IF NOT EXISTS events_current (
                    event_id TEXT PRIMARY KEY,
                    latest_revision_id TEXT NOT NULL,
                    latest_seq TEXT NOT NULL,
                    revision_count INTEGER NOT NULL,
                    doc_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    body_text TEXT NOT NULL,
                    url TEXT NOT NULL,
                    is_correction INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active',
                    valid_at TEXT NOT NULL,
                    ingested_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    facts_json TEXT NOT NULL DEFAULT '{}',
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
                    doc_id UNINDEXED,
                    event_id UNINDEXED,
                    title,
                    summary,
                    body_text,
                    tokenize='unicode61'
                );

                CREATE TABLE IF NOT EXISTS feedback_log (
                    client_seq TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    lens_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    previous_state_json TEXT NOT NULL,
                    new_state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS event_feedback_state (
                    event_id TEXT NOT NULL,
                    lens_id TEXT NOT NULL,
                    weight_delta REAL NOT NULL DEFAULT 0.0,
                    last_action TEXT NOT NULL DEFAULT 'none',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (event_id, lens_id)
                );

                CREATE TABLE IF NOT EXISTS llm_usage (
                    day_key TEXT PRIMARY KEY,
                    call_count INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS llm_response_cache (
                    event_id TEXT NOT NULL,
                    rcept_no TEXT NOT NULL,
                    lens_hash TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (event_id, rcept_no, lens_hash, content_sha256)
                );

                CREATE TABLE IF NOT EXISTS event_traces (
                    event_id TEXT PRIMARY KEY,
                    rrf_score REAL NOT NULL DEFAULT 0,
                    fts_match INTEGER NOT NULL DEFAULT 0,
                    vec_score REAL NOT NULL DEFAULT 0,
                    fire_hops INTEGER NOT NULL DEFAULT 0,
                    deeptrace_quote TEXT NOT NULL DEFAULT '',
                    cache_hit INTEGER NOT NULL DEFAULT 0,
                    elapsed_ms INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._migrate_llm_cache_key()
            self._apply_facet_migration()

    def _apply_facet_migration(self) -> None:
        with self._conn:
            self._conn.executescript("BEGIN IMMEDIATE;\n" + _FACET_DDL)
            checksum = _facet_checksum()
            row = self._conn.execute(
                "SELECT checksum FROM schema_migrations WHERE version = ?", (_FACET_MIGRATION,)
            ).fetchone()
            if row is None:
                self._backfill_document_facets_locked()
                self._conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at, checksum) VALUES (?, ?, ?)",
                    (_FACET_MIGRATION, utc_now_iso(), checksum),
                )
            elif str(row["checksum"]) != checksum:
                raise RuntimeError("schema_migrations checksum mismatch")

    def journal_mode(self) -> str:
        row = self._conn.execute("PRAGMA journal_mode;").fetchone()
        return str(row[0]).lower() if row else "unknown"

    def optimize_fts(self) -> None:
        with self._lock:
            self._conn.execute("INSERT INTO docs_fts(docs_fts) VALUES ('optimize')")

    def quick_check(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA quick_check").fetchone()
        return str(row[0]) if row else "ok"

    def facet_counts(self) -> dict[str, dict[str, int]]:
        counts = {"domain": {}, "desk": {}, "geo": {}}
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT f.facet_type, f.code, COUNT(*) AS n
                FROM event_facets AS f
                JOIN events_current AS e ON e.event_id = f.event_id
                WHERE e.status = 'active'
                GROUP BY f.facet_type, f.code
                ORDER BY f.facet_type, f.code
                """
            ).fetchall()
        for row in rows:
            kind = str(row["facet_type"])
            if kind in counts:
                counts[kind][str(row["code"])] = int(row["n"])
        return counts

    def backfill_document_facets(self) -> int:
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            return self._backfill_document_facets_locked()

    def _backfill_document_facets_locked(self) -> int:
        count = 0
        for table, key, body in (("canonical_docs", "doc_id", "raw_text"),
                                 ("event_revisions", "revision_id", "body_text"),
                                 ("events_current", "event_id", "body_text")):
            rows = self._conn.execute(f"SELECT {key},source,title,{body},meta_json FROM {table}").fetchall()
            for row in rows:
                meta = json.loads(row["meta_json"])
                meta["source_facets"] = source_facet_strings(row["source"], meta)
                meta["facets"] = document_facets({**row, "meta": meta})
                self._conn.execute(f"UPDATE {table} SET meta_json=? WHERE {key}=?",
                                   (json.dumps(meta, ensure_ascii=False, sort_keys=True), row[key]))
                if table == "events_current":
                    self._replace_event_facets_locked(row[key], meta["facets"], meta["source_facets"])
                    count += 1
        return count

    def _replace_event_facets_locked(
        self,
        event_id: str,
        facets: dict[str, Any],
        source_facets: dict[str, str],
    ) -> None:
        self._conn.execute("DELETE FROM event_facets WHERE event_id = ?", (event_id,))
        registry_codes = {
            "domain": source_facets.get("domain") or "",
            "desk": source_facets.get("default_desk") or "",
            "geo": source_facets.get("geo") or "",
        }
        weights = facets.get("weights") if isinstance(facets.get("weights"), dict) else {}
        rows: list[tuple[str, str, str, float, str]] = []
        for kind in ("domain", "desk", "geo"):
            for code in facets.get(kind) or []:
                if not isinstance(code, str) or not code:
                    continue
                if kind == "desk":
                    weight = weights.get(code, 1.0)
                    number = float(weight) if isinstance(weight, (int, float)) and not isinstance(weight, bool) else 1.0
                else:
                    number = 1.0
                origin = "registry" if code == registry_codes[kind] else "text"
                rows.append((event_id, kind, code, number, origin))
        self._conn.executemany(
            """
            INSERT INTO event_facets (event_id, facet_type, code, weight, origin)
            VALUES (?, ?, ?, ?, ?)
            """,
            rows,
        )

    def ingest_document(
        self,
        doc: dict[str, Any],
        *,
        ingested_at: str | None = None,
        in_transaction: bool = False,
    ) -> dict[str, Any]:
        """Insert canonical doc and monotonically fold its event revisions inside BEGIN IMMEDIATE."""
        now_iso = ingested_at or utc_now_iso()
        doc_id = str(doc["doc_id"])
        source = str(doc["source"])
        external_id = str(doc.get("external_id") or doc_id)
        rcept_no = doc.get("rcept_no")
        event_id = str(doc["event_id"])
        event_seq = str(doc["event_seq"])
        title = sanitize_untrusted_text(str(doc["title"]))
        summary = sanitize_untrusted_text(str(doc.get("summary") or title))
        raw_text = sanitize_untrusted_text(str(doc.get("raw_text") or summary))
        url = str(doc["url"])
        is_correction = 1 if doc.get("is_correction") else 0
        valid_at = str(doc["published_at"])
        facts_json = json.dumps(doc.get("facts") or {}, ensure_ascii=False, sort_keys=True)
        meta_in = dict(doc.get("meta") or {})
        source_facets = source_facet_strings(source, meta_in)
        meta_in["source_facets"] = source_facets
        facets = document_facets(
            {"source": source, "title": title, "raw_text": raw_text, "meta": meta_in}
        )
        meta_in["facets"] = facets
        stamped = stamp_document_extract(
            {
                "source": source,
                "title": title,
                "summary": summary,
                "raw_text": raw_text,
                "meta": meta_in,
            }
        )
        meta_json = json.dumps(stamped["meta"], ensure_ascii=False, sort_keys=True)
        revision_id = f"{event_id}::{event_seq}"

        with self._lock:
            if not in_transaction:
                self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO canonical_docs (
                        doc_id, source, external_id, rcept_no, event_id, event_seq,
                        title, summary, raw_text, url, is_correction,
                        published_at, ingested_at, facts_json, meta_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc_id, source, external_id, rcept_no, event_id, event_seq,
                        title, summary, raw_text, url, is_correction,
                        valid_at, now_iso, facts_json, meta_json,
                    ),
                )

                existing_rev = self._conn.execute(
                    "SELECT ingested_at FROM event_revisions WHERE revision_id = ?",
                    (revision_id,),
                ).fetchone()
                rev_ingested = existing_rev["ingested_at"] if existing_rev else now_iso

                self._conn.execute(
                    """
                    INSERT INTO event_revisions (
                        revision_id, event_id, event_seq, doc_id, source,
                        title, summary, body_text, url, is_correction,
                        valid_at, invalid_at, ingested_at, superseded_by,
                        status, facts_json, meta_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL, 'active', ?, ?)
                    ON CONFLICT(revision_id) DO UPDATE SET
                        doc_id=excluded.doc_id,
                        source=excluded.source,
                        title=excluded.title,
                        summary=excluded.summary,
                        body_text=excluded.body_text,
                        url=excluded.url,
                        is_correction=excluded.is_correction,
                        valid_at=excluded.valid_at,
                        facts_json=excluded.facts_json,
                        meta_json=excluded.meta_json
                    """,
                    (
                        revision_id, event_id, event_seq, doc_id, source,
                        title, summary, raw_text, url, is_correction,
                        valid_at, rev_ingested, facts_json, meta_json,
                    ),
                )

                folded = self._fold_event_locked(event_id, now_iso, wake_shadow=bool(is_correction))

                self._conn.execute("DELETE FROM docs_fts WHERE doc_id = ?", (doc_id,))
                self._conn.execute(
                    "INSERT INTO docs_fts (doc_id, event_id, title, summary, body_text) VALUES (?, ?, ?, ?, ?)",
                    (doc_id, event_id, title, summary, raw_text),
                )
                current_meta = folded.get("meta") if isinstance(folded.get("meta"), dict) else {}
                current_facets = current_meta.get("facets") if isinstance(current_meta.get("facets"), dict) else facets
                current_source = current_meta.get("source_facets") if isinstance(current_meta.get("source_facets"), dict) else source_facets
                self._replace_event_facets_locked(event_id, current_facets, current_source)
                if not in_transaction:
                    self._conn.execute("COMMIT")
                return folded
            except Exception:
                if not in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def _fold_event_locked(self, event_id: str, now_iso: str, *, wake_shadow: bool = False) -> dict[str, Any]:
        """Re-fold all revisions of an event in strict monotonic (event_seq, valid_at, revision_id) order."""
        rows = self._conn.execute(
            """
            SELECT * FROM event_revisions
            WHERE event_id = ?
            ORDER BY event_seq ASC, valid_at ASC, revision_id ASC
            """,
            (event_id,),
        ).fetchall()
        if not rows:
            raise KeyError(f"No revisions found for event_id={event_id}")

        prev_current = self._conn.execute(
            "SELECT status, meta_json FROM events_current WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        was_shadow = bool(prev_current and prev_current["status"] == "shadow")

        total = len(rows)
        for idx, row in enumerate(rows):
            if idx < total - 1:
                nxt = rows[idx + 1]
                self._conn.execute(
                    """
                    UPDATE event_revisions
                    SET superseded_by = ?, invalid_at = ?, status = 'superseded'
                    WHERE revision_id = ?
                    """,
                    (nxt["revision_id"], nxt["valid_at"], row["revision_id"]),
                )
            else:
                latest_status = "active"
                if was_shadow and not wake_shadow and not row["is_correction"]:
                    latest_status = "shadow"
                self._conn.execute(
                    """
                    UPDATE event_revisions
                    SET superseded_by = NULL, invalid_at = NULL, status = ?
                    WHERE revision_id = ?
                    """,
                    (latest_status, row["revision_id"]),
                )

        latest = rows[-1]
        latest_meta = json.loads(latest["meta_json"] or "{}")
        final_status = "active"
        if was_shadow and (wake_shadow or latest["is_correction"]):
            latest_meta["rehydrated_at"] = now_iso
            final_status = "active"
        elif was_shadow:
            final_status = "shadow"

        self._conn.execute(
            """
            INSERT INTO events_current (
                event_id, latest_revision_id, latest_seq, revision_count,
                doc_id, source, title, summary, body_text, url, is_correction,
                status, valid_at, ingested_at, updated_at, facts_json, meta_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                latest_revision_id=excluded.latest_revision_id,
                latest_seq=excluded.latest_seq,
                revision_count=excluded.revision_count,
                doc_id=excluded.doc_id,
                source=excluded.source,
                title=excluded.title,
                summary=excluded.summary,
                body_text=excluded.body_text,
                url=excluded.url,
                is_correction=excluded.is_correction,
                status=excluded.status,
                valid_at=excluded.valid_at,
                ingested_at=excluded.ingested_at,
                updated_at=excluded.updated_at,
                facts_json=excluded.facts_json,
                meta_json=excluded.meta_json
            """,
            (
                event_id,
                latest["revision_id"],
                latest["event_seq"],
                total,
                latest["doc_id"],
                latest["source"],
                latest["title"],
                latest["summary"],
                latest["body_text"],
                latest["url"],
                latest["is_correction"],
                final_status,
                latest["valid_at"],
                latest["ingested_at"],
                now_iso,
                latest["facts_json"],
                json.dumps(latest_meta, ensure_ascii=False, sort_keys=True),
            ),
        )

        return {
            "event_id": event_id,
            "latest_revision_id": latest["revision_id"],
            "latest_seq": latest["event_seq"],
            "revision_count": total,
            "doc_id": latest["doc_id"],
            "source": latest["source"],
            "title": latest["title"],
            "summary": latest["summary"],
            "body_text": latest["body_text"],
            "url": latest["url"],
            "is_correction": bool(latest["is_correction"]),
            "status": final_status,
            "valid_at": latest["valid_at"],
            "facts": json.loads(latest["facts_json"] or "{}"),
            "meta": latest_meta,
        }

    def get_event_as_of(
        self,
        event_id: str,
        as_of_iso: str | None = None,
        *,
        valid_as_of_iso: str | None = None,
    ) -> dict[str, Any] | None:
        """Bi-temporal time-travel query separating transaction time (as_of) and valid time (valid_as_of)."""
        tx_cutoff = parse_utc_iso(as_of_iso) if as_of_iso else None
        valid_cutoff = parse_utc_iso(valid_as_of_iso) if valid_as_of_iso else None
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM event_revisions
                WHERE event_id = ?
                ORDER BY event_seq ASC, valid_at ASC, revision_id ASC
                """,
                (event_id,),
            ).fetchall()

        visible: list[sqlite3.Row] = []
        for row in rows:
            if tx_cutoff is not None and parse_utc_iso(row["ingested_at"]) > tx_cutoff:
                continue
            if valid_cutoff is not None and parse_utc_iso(row["valid_at"]) > valid_cutoff:
                continue
            visible.append(row)

        if not visible:
            return None
        snap = self._row_to_revision(visible[-1])
        # Point-in-time reconstruction: at (as_of, valid_as_of), this revision was the latest visible state.
        snap["superseded_by"] = None
        snap["invalid_at"] = None
        if snap["status"] == "superseded":
            snap["status"] = "active"
        return snap

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM events_current WHERE event_id = ?", (event_id,)).fetchone()
        return self._row_to_event(row) if row else None

    def get_event_history(self, event_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM event_revisions
                WHERE event_id = ?
                ORDER BY event_seq ASC, valid_at ASC, revision_id ASC
                """,
                (event_id,),
            ).fetchall()
        return [self._row_to_revision(r) for r in rows]

    def list_events(self, *, status: str | None = None, limit: int = 50, live_only: bool = False,
                    facets: dict[str, str] | None = None) -> list[dict[str, Any]]:
        predicates = []
        args = []
        if status:
            predicates.append("status = ?")
            args.append(status)
        if live_only:
            predicates.append("json_extract(meta_json,'$.collection_mode') = 'live'")
        for axis, code in (facets or {}).items():
            if code:
                codes = code.split(",")
                placeholders = ",".join("?" for _ in codes)
                predicates.append(f"event_id IN (SELECT event_id FROM event_facets WHERE facet_type=? AND code IN ({placeholders}))")
                args.extend((axis, *codes))
        where = " WHERE " + " AND ".join(predicates) if predicates else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM events_current{where} ORDER BY valid_at DESC, event_id ASC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [self._row_to_event(r) for r in rows]

    def count_primary_changes(self, since: dt.datetime) -> int:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) FROM event_revisions
                WHERE julianday(valid_at) >= julianday(?)
                  AND (source IN ('dart', 'koneps', 'rss') OR json_extract(meta_json, '$.authority_tier') = 'T1')
                """,
                (since.isoformat(),),
            ).fetchone()
        return int(row[0])

    def find_doc_by_rcept_no(self, rcept_no: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM canonical_docs WHERE rcept_no = ?", (rcept_no,)).fetchone()
        return dict(row) if row else None

    def find_doc_by_url(self, url: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM canonical_docs WHERE url = ? LIMIT 1", (url,)).fetchone()
        return dict(row) if row else None

    def set_event_status(self, event_id: str, status: str, *, meta_patch: dict[str, Any] | None = None) -> bool:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT latest_revision_id, meta_json FROM events_current WHERE event_id = ?",
                    (event_id,),
                ).fetchone()
                if not row:
                    self._conn.execute("ROLLBACK")
                    return False
                meta = json.loads(row["meta_json"] or "{}")
                if meta_patch:
                    meta.update(meta_patch)
                self._conn.execute(
                    "UPDATE events_current SET status = ?, meta_json = ?, updated_at = ? WHERE event_id = ?",
                    (status, json.dumps(meta, ensure_ascii=False, sort_keys=True), utc_now_iso(), event_id),
                )
                self._conn.execute(
                    "UPDATE event_revisions SET status = ? WHERE revision_id = ?",
                    (status, row["latest_revision_id"]),
                )
                self._conn.execute("COMMIT")
                return True
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def record_feedback(
        self,
        *,
        event_id: str,
        lens_id: str,
        action: str,
        client_seq: str,
        restore_seq: str | None = None,
    ) -> dict[str, Any]:
        """Idempotently record user feedback and return previous_state for optimistic rollback."""
        action_deltas = {"important": 0.15, "pin": 0.20, "mute": -0.25, "dismiss": -0.20, "wrong": -0.20, "revert": 0.0}
        if action == "restore" and isinstance(restore_seq, str) and restore_seq:
            action = f"restore:{restore_seq}"
        elif action not in action_deltas or restore_seq is not None:
            raise ValueError(f"Unsupported feedback action: {action}")

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT * FROM feedback_log WHERE client_seq = ?",
                    (client_seq,),
                ).fetchone()
                if existing:
                    if (
                        existing["event_id"] != event_id
                        or existing["lens_id"] != lens_id
                        or existing["action"] != action
                    ):
                        raise ValueError(f"Conflicting reuse of client_seq '{client_seq}' for different feedback payload")
                    self._conn.execute("COMMIT")
                    return {
                        "status": "ok",
                        "idempotent_replay": True,
                        "client_seq": client_seq,
                        "event_id": existing["event_id"],
                        "lens_id": existing["lens_id"],
                        "action": existing["action"],
                        "previous_state": json.loads(existing["previous_state_json"]),
                        "new_state": json.loads(existing["new_state_json"]),
                    }

                row = self._conn.execute(
                    "SELECT weight_delta, last_action FROM event_feedback_state WHERE event_id = ? AND lens_id = ?",
                    (event_id, lens_id),
                ).fetchone()
                previous_state = {
                    "weight_delta": float(row["weight_delta"]) if row else 0.0,
                    "last_action": str(row["last_action"]) if row else "none",
                }

                if restore_seq:
                    latest = self._conn.execute(
                        "SELECT client_seq,previous_state_json FROM feedback_log "
                        "WHERE event_id=? AND lens_id=? ORDER BY rowid DESC LIMIT 1",
                        (event_id, lens_id),
                    ).fetchone()
                    if not latest or latest["client_seq"] != restore_seq:
                        raise ValueError("Feedback has changed since this action")
                    new_state = json.loads(latest["previous_state_json"])
                elif action == "revert":
                    last_log = self._conn.execute(
                        """
                        SELECT previous_state_json FROM feedback_log
                        WHERE event_id = ? AND lens_id = ? AND action != 'revert' AND action NOT LIKE 'restore:%'
                        ORDER BY rowid DESC LIMIT 1
                        """,
                        (event_id, lens_id),
                    ).fetchone()
                    if last_log:
                        restored = json.loads(last_log["previous_state_json"])
                        new_delta = float(restored.get("weight_delta", 0.0))
                        new_action = str(restored.get("last_action", "none"))
                    else:
                        new_delta = 0.0
                        new_action = "none"
                    new_state = {"weight_delta": round(new_delta, 4), "last_action": new_action}
                else:
                    new_delta = round(max(-1.0, min(1.0, previous_state["weight_delta"] + action_deltas[action])), 4)
                    new_state = {"weight_delta": new_delta, "last_action": action}
                now_iso = utc_now_iso()

                self._conn.execute(
                    """
                    INSERT INTO event_feedback_state (event_id, lens_id, weight_delta, last_action, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(event_id, lens_id) DO UPDATE SET
                        weight_delta=excluded.weight_delta,
                        last_action=excluded.last_action,
                        updated_at=excluded.updated_at
                    """,
                    (event_id, lens_id, new_state["weight_delta"], new_state["last_action"], now_iso),
                )
                self._conn.execute(
                    """
                    INSERT INTO feedback_log (
                        client_seq, event_id, lens_id, action,
                        previous_state_json, new_state_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        client_seq,
                        event_id,
                        lens_id,
                        action,
                        json.dumps(previous_state, ensure_ascii=False),
                        json.dumps(new_state, ensure_ascii=False),
                        now_iso,
                    ),
                )
                self._conn.execute("COMMIT")
                return {
                    "status": "ok",
                    "idempotent_replay": False,
                    "client_seq": client_seq,
                    "event_id": event_id,
                    "lens_id": lens_id,
                    "action": action,
                    "previous_state": previous_state,
                    "new_state": new_state,
                }
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_feedback_delta(self, event_id: str, lens_id: str) -> float:
        with self._lock:
            row = self._conn.execute(
                "SELECT weight_delta FROM event_feedback_state WHERE event_id = ? AND lens_id = ?",
                (event_id, lens_id),
            ).fetchone()
        return float(row["weight_delta"]) if row else 0.0

    def consume_llm_quota(self, day_key: str, *, cap: int = DAILY_LLM_CALL_CAP) -> tuple[bool, int]:
        """Atomically increment daily LLM usage if below cap; returns (allowed, count)."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT call_count FROM llm_usage WHERE day_key = ?", (day_key,)).fetchone()
                count = int(row["call_count"]) if row else 0
                if count >= cap:
                    self._conn.execute("COMMIT")
                    return False, count
                new_count = count + 1
                self._conn.execute(
                    """
                    INSERT INTO llm_usage (day_key, call_count) VALUES (?, ?)
                    ON CONFLICT(day_key) DO UPDATE SET call_count = excluded.call_count
                    """,
                    (day_key, new_count),
                )
                self._conn.execute("COMMIT")
                return True, new_count
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_llm_usage(self, day_key: str) -> int:
        with self._lock:
            row = self._conn.execute("SELECT call_count FROM llm_usage WHERE day_key = ?", (day_key,)).fetchone()
        return int(row["call_count"]) if row else 0

    def rcept_no_for_event(self, event: dict[str, Any]) -> str:
        """Resolve the filing id that distinguishes one version of an event. Empty when the source has none."""
        direct = event.get("rcept_no")
        if direct:
            return str(direct)
        doc_id = str(event.get("doc_id") or "")
        event_id = str(event.get("event_id") or "")
        with self._lock:
            if doc_id:
                row = self._conn.execute(
                    "SELECT rcept_no FROM canonical_docs WHERE doc_id = ?",
                    (doc_id,),
                ).fetchone()
                if row and row["rcept_no"]:
                    return str(row["rcept_no"])
            if event_id:
                row = self._conn.execute(
                    """
                    SELECT rcept_no FROM canonical_docs
                    WHERE event_id = ? AND rcept_no IS NOT NULL AND rcept_no != ''
                    ORDER BY ingested_at DESC LIMIT 1
                    """,
                    (event_id,),
                ).fetchone()
                if row and row["rcept_no"]:
                    return str(row["rcept_no"])
        return ""

    def _migrate_llm_cache_key(self) -> None:
        """Drop a pre-body-hash cache. Those rows would keep serving a summary after the filing text changed."""
        cols = {str(row[1]) for row in self._conn.execute("PRAGMA table_info(llm_response_cache)")}
        if "content_sha256" in cols:
            return
        self._conn.execute("DROP TABLE llm_response_cache")
        self._conn.execute(
            """
            CREATE TABLE llm_response_cache (
                event_id TEXT NOT NULL,
                rcept_no TEXT NOT NULL,
                lens_hash TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                response_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (event_id, rcept_no, lens_hash, content_sha256)
            )
            """
        )

    def get_llm_cache(
        self,
        event_id: str,
        rcept_no: str,
        lens_hash: str,
        content_sha256: str,
    ) -> dict[str, Any] | None:
        """Return a stored model response for the same event, filing, lens, and body. None on miss."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT response_json FROM llm_response_cache
                WHERE event_id = ? AND rcept_no = ? AND lens_hash = ? AND content_sha256 = ?
                """,
                (event_id, rcept_no, lens_hash, content_sha256),
            ).fetchone()
        if not row:
            return None
        parsed = json.loads(row["response_json"])
        return parsed if isinstance(parsed, dict) else None

    def put_llm_cache(
        self,
        event_id: str,
        rcept_no: str,
        lens_hash: str,
        content_sha256: str,
        response: dict[str, Any],
    ) -> None:
        """Store a successful model response. Same key replaces the previous payload."""
        payload = json.dumps(response, ensure_ascii=False, sort_keys=True)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO llm_response_cache (
                        event_id, rcept_no, lens_hash, content_sha256, response_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(event_id, rcept_no, lens_hash, content_sha256) DO UPDATE SET
                        response_json = excluded.response_json,
                        created_at = excluded.created_at
                    """,
                    (event_id, rcept_no, lens_hash, content_sha256, payload, utc_now_iso()),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def has_llm_cache(self, event_id: str) -> bool:
        """True when any lens already stored a response for this event."""
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM llm_response_cache WHERE event_id = ? LIMIT 1",
                (event_id,),
            ).fetchone()
        return row is not None

    def record_event_trace(self, event_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Merge one structured trace receipt. Later fields replace earlier ones for the same event."""
        if not str(event_id or "").strip():
            raise ValueError("event_id is required")
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM event_traces WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            current: dict[str, Any] = {}
            if row:
                parsed = json.loads(row["payload_json"] or "{}")
                if isinstance(parsed, dict):
                    current = parsed
            current.update({key: value for key, value in patch.items() if key != "event_id"})
            payload = {
                "event_id": event_id,
                "rrf_score": float(current.get("rrf_score") or 0),
                "fts_match": 1 if current.get("fts_match") else 0,
                "vec_score": float(current.get("vec_score") or 0),
                "fire_hops": int(current.get("fire_hops") or 0),
                "deeptrace_quote": str(current.get("deeptrace_quote") or ""),
                "cache_hit": 1 if current.get("cache_hit") else 0,
                "elapsed_ms": int(current.get("elapsed_ms") or 0),
            }
            blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            own_tx = not self._conn.in_transaction
            if own_tx:
                self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO event_traces (
                        event_id, rrf_score, fts_match, vec_score, fire_hops,
                        deeptrace_quote, cache_hit, elapsed_ms, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(event_id) DO UPDATE SET
                        rrf_score = excluded.rrf_score,
                        fts_match = excluded.fts_match,
                        vec_score = excluded.vec_score,
                        fire_hops = excluded.fire_hops,
                        deeptrace_quote = excluded.deeptrace_quote,
                        cache_hit = excluded.cache_hit,
                        elapsed_ms = excluded.elapsed_ms,
                        payload_json = excluded.payload_json,
                        created_at = excluded.created_at
                    """,
                    (
                        event_id,
                        payload["rrf_score"],
                        payload["fts_match"],
                        payload["vec_score"],
                        payload["fire_hops"],
                        payload["deeptrace_quote"],
                        payload["cache_hit"],
                        payload["elapsed_ms"],
                        blob,
                        utc_now_iso(),
                    ),
                )
                if own_tx:
                    self._conn.execute("COMMIT")
            except Exception:
                if own_tx:
                    self._conn.execute("ROLLBACK")
                raise
        return payload

    def get_event_trace(self, event_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM event_traces WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        if not row:
            return None
        parsed = json.loads(row["payload_json"] or "{}")
        return parsed if isinstance(parsed, dict) else None

    @staticmethod
    def _row_to_revision(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "revision_id": row["revision_id"],
            "event_id": row["event_id"],
            "event_seq": row["event_seq"],
            "doc_id": row["doc_id"],
            "source": row["source"],
            "title": row["title"],
            "summary": row["summary"],
            "body_text": row["body_text"],
            "url": row["url"],
            "is_correction": bool(row["is_correction"]),
            "valid_at": row["valid_at"],
            "invalid_at": row["invalid_at"],
            "ingested_at": row["ingested_at"],
            "superseded_by": row["superseded_by"],
            "status": row["status"],
            "facts": json.loads(row["facts_json"] or "{}"),
            "meta": json.loads(row["meta_json"] or "{}"),
        }

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "event_id": row["event_id"],
            "latest_revision_id": row["latest_revision_id"],
            "latest_seq": row["latest_seq"],
            "revision_count": int(row["revision_count"]),
            "doc_id": row["doc_id"],
            "source": row["source"],
            "title": row["title"],
            "summary": row["summary"],
            "body_text": row["body_text"],
            "url": row["url"],
            "is_correction": bool(row["is_correction"]),
            "status": row["status"],
            "valid_at": row["valid_at"],
            "ingested_at": row["ingested_at"],
            "updated_at": row["updated_at"],
            "facts": json.loads(row["facts_json"] or "{}"),
            "meta": json.loads(row["meta_json"] or "{}"),
        }
