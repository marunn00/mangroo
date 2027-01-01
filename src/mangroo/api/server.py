"""MANGROO HTTP API (FastAPI auto-upgrade with stdlib ThreadingHTTPServer fallback)."""

from __future__ import annotations

import datetime as dt
import importlib.util
import ipaddress
import json
import tempfile
import time
import urllib.parse
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import KOREA_TIME, official_today
from mangroo.collectors.dart import dart_health
from mangroo.collectors.registry import adapter_kind, load_registry
from mangroo.config import (
    APP_ROOT,
    DEFAULT_DB_PATH,
    DEFAULT_FIXTURES_DIR,
    DEFAULT_LENSES_DIR,
    FETCH_TIMEOUT_SEC,
    FORBIDDEN_PROVIDERS,
    MAX_RESPONSE_BYTES,
    XRAY_TIMEOUT_SEC,
    live_readiness,
    load_live_keys,
)
from mangroo.collectors.normalizer import fact_chronology
from mangroo.engine.article_analyzer import _public_card, analyze_article
from mangroo.engine import storm_bridge
from mangroo.engine.diff_xray import build_revision_diff, build_xray_card
from mangroo.engine.lens_runner import ModelNeutralAdapter, cap_prompt_body, load_lens, score_event_for_lens
from mangroo.models import resolve_extract
from mangroo.engine.merger import EventMerger
from mangroo.engine.pipeline import collect_sources, commit_receipts
from mangroo.engine.verifier import FIREVerifier
from mangroo.engine.more_reading import recommend
from mangroo.engine.stance_balancer import balance
from mangroo.engine.synthesizer import cited_chunks, synthesize_issue
from mangroo.storage.intelligence_views import IntelligenceViews
from mangroo.security import (
    PolicyViolationError,
    ResponseTooLargeError,
    SSRFBlockedError,
    fence_untrusted_doc,
    safe_fetch_bytes,
    sanitize_untrusted_text,
    validate_url,
)
from mangroo.storage.hybrid_index import HybridIndex, SQLITE_VEC_AVAILABLE
from mangroo.collectors.registry import load_taxonomy
from mangroo.storage.analysis_store import AnalysisStore
from mangroo.storage.analytics_views import cached_keyword, cached_overview, parse_domain, parse_keyword, parse_window, wiki_card
from mangroo.storage.ledger import BiTemporalLedger, document_facets, parse_utc_iso, utc_now_iso
from mangroo.ports import getme_core
from mangroo.storage.reader_profile import ReaderProfile
from mangroo.collectors.wiki import lookup_term
from mangroo.storage.claim_store import ClaimStore
from mangroo.storage.read_memory import ReadMemory, document_version

try:
    from fastapi import FastAPI, HTTPException, Query, Request  # type: ignore[import-not-found]
    from fastapi.responses import HTMLResponse, JSONResponse, Response  # type: ignore[import-not-found]

    FASTAPI_AVAILABLE = True
except ImportError:
    FastAPI = None
    HTTPException = None
    Query = None
    JSONResponse = None
    HTMLResponse = None
    Response = None
    FASTAPI_AVAILABLE = False

# 브라우저가 그대로 열 수 있는 정적 확장자만 허용한다. 그 밖은 원장·비밀·소스 유출을 막기 위해 거절한다.
_PUBLIC_ASSET_SUFFIXES = {
    ".css",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".json",
    ".map",
    ".mjs",
    ".png",
    ".svg",
    ".txt",
    ".webp",
    ".woff",
    ".woff2",
}
_CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".gif": "image/gif",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}
_PUBLIC_ROOT_FILES = frozenset({"index.html", "app.html", "manifest.webmanifest", "sw.js"})
_REQUIRED_PRIMARY_SOURCES = frozenset({"dart", "koneps"})


def _collect_scope(query: str) -> str:
    sources = urllib.parse.parse_qs(query, keep_blank_values=True).get("sources", ["core"])
    if sources not in (["core"], ["all"]):
        raise ValueError("sources must be core or all")
    return sources[0]


def resolve_public_file(url_path: str) -> tuple[int, Path | None]:
    """Map a URL to index.html or one whitelist asset. Traversal and private files are 403."""
    raw = urllib.parse.unquote((url_path or "/").split("?", 1)[0])
    if raw in ("", "/"):
        index = APP_ROOT / "index.html"
        return (HTTPStatus.OK, index) if index.is_file() else (HTTPStatus.NOT_FOUND, None)
    if "\\" in raw or "\x00" in raw:
        return HTTPStatus.FORBIDDEN, None
    parts = [part for part in raw.split("/") if part]
    lowered = [part.lower() for part in parts]
    if any(part == ".." for part in parts):
        return HTTPStatus.FORBIDDEN, None
    if any(part == ".env" or part.startswith(".env.") for part in lowered):
        return HTTPStatus.FORBIDDEN, None
    if any(part.startswith("src") and part == "src" for part in lowered):
        return HTTPStatus.FORBIDDEN, None
    if any(
        part.endswith((".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm"))
        or ".db-" in part
        or ".sqlite" in part
        for part in lowered
    ):
        return HTTPStatus.FORBIDDEN, None
    if len(parts) == 1 and lowered[0] in _PUBLIC_ROOT_FILES:
        target = APP_ROOT / lowered[0]
        return (HTTPStatus.OK, target) if target.is_file() else (HTTPStatus.NOT_FOUND, None)
    if not lowered or lowered[0] != "assets":
        return HTTPStatus.NOT_FOUND, None
    root = (APP_ROOT / "assets").resolve()
    candidate = root.joinpath(*parts[1:]).resolve() if len(parts) > 1 else root
    try:
        candidate.relative_to(root)
    except ValueError:
        return HTTPStatus.FORBIDDEN, None
    if candidate.suffix.lower() not in _PUBLIC_ASSET_SUFFIXES:
        return HTTPStatus.FORBIDDEN, None
    if not candidate.is_file():
        return HTTPStatus.NOT_FOUND, None
    return HTTPStatus.OK, candidate


def _public_facets(event: dict[str, Any]) -> dict[str, Any]:
    meta = event.get("meta") if isinstance(event.get("meta"), dict) else {}
    facets = meta.get("facets") if isinstance(meta.get("facets"), dict) else None
    if not isinstance(facets, dict) or not isinstance(facets.get("domain"), list):
        facets = document_facets(
            {
                "source": event.get("source") or "",
                "title": event.get("title") or "",
                "raw_text": event.get("body_text") or event.get("summary") or "",
                "meta": meta,
            }
        )
    weights = facets.get("weights") if isinstance(facets.get("weights"), dict) else {}
    return {
        "domain": [code for code in facets.get("domain") or [] if isinstance(code, str)],
        "desk": [code for code in facets.get("desk") or [] if isinstance(code, str)],
        "geo": [code for code in facets.get("geo") or [] if isinstance(code, str)],
        "weights": {str(key): float(value) for key, value in weights.items() if isinstance(value, (int, float)) and not isinstance(value, bool)},
    }


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


class MangrooService:
    """Framework-agnostic backend service backing both FastAPI and stdlib HTTP server."""

    def __init__(
        self,
        *,
        db_path: str | Path = DEFAULT_DB_PATH,
        lenses_dir: Path = DEFAULT_LENSES_DIR,
        fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
        memory_dir: Path | None = None,
    ) -> None:
        self.lenses_dir = Path(lenses_dir)
        self.fixtures_dir = Path(fixtures_dir)
        self._project_db = Path(db_path) == DEFAULT_DB_PATH
        self._analysis_lock = threading.Lock()
        self.ledger = BiTemporalLedger(db_path)
        self.index = HybridIndex(self.ledger)
        self.merger = EventMerger(self.ledger, self.index)
        self.verifier = FIREVerifier()
        self.llm = ModelNeutralAdapter(self.ledger)
        self.claim_store = ClaimStore(self.ledger)
        self.views = IntelligenceViews(self.ledger)
        home = APP_ROOT if Path(db_path) == DEFAULT_DB_PATH else Path(db_path).parent
        self._temp = None
        if str(db_path) == ":memory:" and memory_dir is None:
            self._temp = tempfile.TemporaryDirectory()
            home = Path(self._temp.name)
        memory_home = Path(memory_dir) if memory_dir is not None else home / "memory"
        self.memory = ReadMemory(self.ledger, memory_home, self.claim_store)
        self.analyses = AnalysisStore(memory_home / "analyzed_articles.sqlite", memory_home / "analyses")
        self.reader_profile = ReaderProfile(self.ledger, markdown_path=memory_home / "reader_profile.md")
        if self.ledger.conn.execute("SELECT 1 FROM pending_chunk_index LIMIT 1").fetchone():
            commit_receipts(self, [])
        self._wiki_cards = {}
        self._wiki_lock = threading.Lock()
        self._viz_wiki = {}
        if Path(db_path) == DEFAULT_DB_PATH:
            self.viz_overview()
            try:
                snapshot = json.loads((APP_ROOT / "assets/live_snapshot.json").read_text(encoding="utf-8"))
                for term, entry in snapshot.get("viz_views", {}).get("mba_index", {}).items():
                    if entry.get("wiki", {}).get("extract"):
                        self._viz_wiki[term] = wiki_card(term, entry["wiki"])
            except (OSError, ValueError, AttributeError):
                self._viz_wiki.clear()
        self._last_collection: tuple[float, dt.date, list[dict[str, str]], bool] | None = None

    def close(self) -> None:
        self.analyses.close()
        self.ledger.close()
        if self._temp:
            self._temp.cleanup()

    def analyze(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("JSON 객체가 필요합니다.")
        text = payload.get("text")
        if payload.get("content_sha256") and not any(payload.get(key) for key in ("url", "source_url", "text", "event_id")):
            saved = self.analyses.get(str(payload["content_sha256"]))
            if saved is None:
                raise ValueError("저장된 분석이 없습니다.")
            return {"status": "ok", **(_public_card(saved) if "claims" in saved else saved), "cached": True}
        if "live" in payload and not isinstance(payload["live"], bool):
            raise ValueError("실시간 조회 여부는 참 또는 거짓이어야 합니다.")
        if any(payload.get(field) is not None and not isinstance(payload[field], str)
               for field in ("text", "url", "source_url", "event_id")):
            raise ValueError("기사 입력은 문자열이어야 합니다.")
        live = payload.get("live", True)
        # Serialize cache misses without holding either SQLite lock during network calls.
        if not self._analysis_lock.acquire(timeout=storm_bridge.ANALYSIS_TIMEOUT_SEC):
            raise TimeoutError("분석 대기 시간이 초과됐습니다.")
        try:
            card = analyze_article(
                url=payload.get("url") or (payload.get("source_url") if not payload.get("event_id") else None),
                text=text if isinstance(text, str) else None,
                event_id=payload.get("event_id"),
                live=live,
                service=self,
                store=self.analyses,
            )
        finally:
            self._analysis_lock.release()
        return {"status": "ok", **card}

    def list_analyses(self) -> dict[str, Any]:
        return {"status": "ok", "items": self.analyses.list_public()}

    def analyze_note(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("JSON 객체가 필요합니다.")
        sha = str(payload.get("content_sha256") or "").strip()
        claim = str(payload.get("claim") or "").strip()
        op = str(payload.get("op") or "save").strip()
        note = str(payload.get("note") or "").strip()
        if op not in ("save", "undo", "clear"):
            raise ValueError("저장, 삭제 또는 되돌리기만 할 수 있습니다.")
        if op == "save" and not note:
            raise ValueError("노트는 비울 수 없습니다. 지우려면 되돌리기를 쓰세요.")
        if not sha or not claim:
            raise ValueError("분석 키와 주장이 필요합니다.")
        merged = self.analyses.set_note(sha, claim, note, undo=op == "undo", clear=op == "clear")
        hitl = ""
        for row in merged.get("claim_checks") or []:
            if isinstance(row, dict) and row.get("claim") == claim:
                hitl = str(row.get("hitl_note") or "")
        return {"status": "ok", "content_sha256": sha, "claim": claim, "hitl_note": hitl, "op": op}

    def health(self) -> dict[str, Any]:
        with self.ledger.write_lock:
            event_count = self.ledger.conn.execute("SELECT COUNT(*) FROM events_current").fetchone()[0]
            vault_count = self.ledger.conn.execute(
                "SELECT COUNT(*) FROM events_current WHERE status='active' AND source!='wiki' "
                "AND json_extract(meta_json,'$.collection_mode')='live'"
            ).fetchone()[0]
            dart = dart_health(self.ledger.conn)
            last = self._last_collection
            collection = None
            if last is not None:
                _, day, sources, saw_primary = last
                if day == official_today():
                    since = dt.datetime.combine(day - dt.timedelta(days=1), dt.time.min, KOREA_TIME)
                    changes = self.ledger.count_primary_changes(since)
                    checked = {row["source"] for row in sources if row["status"] != "rest"}
                    collection = {
                        "sources": sources,
                        "primary_changes": (
                            changes if _REQUIRED_PRIMARY_SOURCES <= checked and (changes or not saw_primary) else None
                        ),
                    }
            if last is None and self.ledger.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_health'"
            ).fetchone():
                checks = [{"source": row["source_id"], "status": "rest" if row["consecutive_failures"] else "ok"}
                          for row in self.ledger.conn.execute("SELECT source_id,consecutive_failures FROM source_health")]
                if checks:
                    collection = {"sources": checks, "primary_changes": None}
        result = {
            "status": "ok",
            "backend": "fastapi" if FASTAPI_AVAILABLE else "stdlib",
            "sqlite_vec": SQLITE_VEC_AVAILABLE and self.index.uses_sqlite_vec,
            "journal_mode": self.ledger.journal_mode(),
            "event_count": event_count,
            "vault_count": vault_count,
            "llm_calls_used": storm_bridge.budget(self)["used"],
            "storm_installed": importlib.util.find_spec("knowledge_storm") is not None,
            **live_readiness(),
            **dart,
        }
        if dart.get("dart_status") in {"010", "011", "100"}:
            result["dart_ready"] = False
        if collection is not None:
            targets = {}
            registry = load_registry()["sources"]
            for source in registry:
                if source["enabled"]:
                    targets[source["id"]] = source["url"]
                    targets.setdefault(adapter_kind(source), source["url"])
            collection["source_labels"] = {s["id"]: s["name"] for s in registry}
            collection["inspect_urls"] = {
                row["source"]: targets[row["source"]] for row in collection["sources"]
                if row["status"] == "rest" and row["source"] in targets
            }
            result["collection"] = collection
        return result

    def vault(self, *, domain: str = "", desk: str = "", geo: str = "", q: str = "",
              offset: int = 0, limit: int = 100) -> dict[str, Any]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("수집함 페이지 범위가 올바르지 않습니다.")
        taxonomy = load_taxonomy()
        if any(value and value not in taxonomy[axis] for axis, value in (
            ("domains", domain), ("desks", desk), ("geos", geo)
        )):
            raise ValueError("분야, 부서 또는 지역을 확인하세요.")
        query = q.strip().casefold()
        events = self.ledger.list_events(status="active", live_only=True, limit=-1,
                                         facets={"domain": domain, "desk": desk, "geo": geo})
        rows = [ev for ev in events if ev["source"] != "wiki"
                and (not query or query in " ".join((ev["title"], ev["summary"], ev["body_text"])).casefold())]
        names = {src["id"]: src["name"] for src in load_registry()["sources"]}
        items = []
        for ev in rows[offset:offset + limit]:
            meta = ev["meta"]
            items.append({
                **{key: ev[key] for key in ("event_id", "title", "valid_at", "summary", "is_correction")},
                "url": getme_core.safe_url(ev["url"]),
                "source_name": names.get(meta.get("source_id"), meta.get("source_name") or ev["source"]),
                "authority_tier": meta.get("authority_tier") or ("T1" if ev["source"] in ("dart", "koneps") else "T3"),
                "facets": _public_facets(ev),
            })
        return {"items": items, "total": len(rows), "offset": offset, "limit": limit}

    def collect(
        self,
        *,
        offline: bool = True,
        timeout: float | None = None,
        fetchers: dict[str, Callable[..., bytes]] | None = None,
        feed_urls: list[str] | None = None,
        sources: str = "core",
    ) -> dict[str, Any]:
        if sources not in ("core", "all"):
            raise ValueError("sources must be core or all")
        started = time.monotonic()
        day = official_today()
        if not offline and feed_urls is None:
            feed_urls = [
                source["url"] for source in load_registry()["sources"]
                if source["enabled"] and adapter_kind(source) == "rss"
            ]
        receipts = collect_sources(
            offline=offline,
            fixtures_dir=self.fixtures_dir,
            timeout=FETCH_TIMEOUT_SEC if timeout is None else timeout,
            fetchers=fetchers,
            feed_urls=feed_urls,
            extended=sources == "all",
        )
        ingested, merged_count = commit_receipts(self, receipts, offline=offline, record_health=not offline)
        if not offline:
            checks = [
                {
                    "source": r.source,
                    "status": ("not_modified" if r.not_modified else "ok") if r.status == "ok" else "rest",
                }
                for r in receipts
            ]
            saw_primary = any(r.items for r in receipts if r.source in _REQUIRED_PRIMARY_SOURCES)
            with self.ledger.write_lock:
                if self._last_collection is None or started > self._last_collection[0]:
                    self._last_collection = (started, day, checks, saw_primary)
        with self.ledger.write_lock:
            active_count = self.ledger.conn.execute(
                "SELECT COUNT(*) FROM events_current WHERE status='active'"
            ).fetchone()[0]
        return {
            "status": "ok",
            "offline": offline,
            "receipts": [
                {
                    "source": r.source,
                    "status": r.status,
                    "count": len(r.items),
                    "elapsed_ms": r.elapsed_ms,
                    "error": r.error,
                    **(r.metrics if isinstance(getattr(r, "metrics", None), dict) else {}),
                }
                for r in receipts
            ],
            "ingested_docs": ingested,
            "merged_docs": merged_count,
            "active_events": active_count,
        }

    def _enrich_event(self, event: dict[str, Any], *, seen_text: str = "", include_history: bool = True,
                      live_only: bool = False) -> dict[str, Any]:
        history = self.ledger.get_event_history(event["event_id"]) if include_history else []
        if live_only:
            history = [row for row in history if row["meta"].get("collection_mode") == "live"]
        diff = {"changed": False, "line_count": 0, "lines": [], "numeric_changes": []}
        if len(history) >= 2:
            diff = build_revision_diff(history[-2]["body_text"], history[-1]["body_text"], max_lines=3)
            if not seen_text:
                seen_text = history[-2]["body_text"]
        xray = build_xray_card(
            event["body_text"],
            facts=event.get("facts"),
            seen_text=seen_text,
            source=str(event.get("source") or ""),
            title=str(event.get("title") or ""),
        )
        # Verify concrete extracted fact claims (or explicit meta.quotes) against primary body_text.
        raw_quotes = list((event.get("meta") or {}).get("quotes") or [])
        if not raw_quotes:
            fields = xray.get("fields") or {}
            for key in ("amount", "deadline"):
                val = str(fields.get(key) or "").strip()
                if val:
                    raw_quotes.append(val)
        doc_id = str(event.get("doc_id") or "")
        ver = self.verifier.verify(
            claim=event["title"],
            quotes=raw_quotes,
            source_texts=[event["body_text"]],
            evidence_ids=[doc_id] if doc_id else [],
            opposite_slot=(event.get("meta") or {}).get("opposite_slot") if isinstance(event.get("meta"), dict) else None,
        )
        return {
            "event": event,
            "history_count": len(history),
            "previous_doc_id": history[-2]["doc_id"] if len(history) >= 2 else None,
            "diff": diff,
            "xray": xray,
            "verification": ver.to_dict(),
        }

    def briefing(self, *, lens_id: str = "semi_sales", limit: int = 10, live_llm: bool = True,
                 live_only: bool = False, domain: str = "", desk: str = "", geo: str = "",
                 profile: bool = False) -> dict[str, Any]:
        if limit < 1 or limit > 100:
            raise ValueError("limit must be between 1 and 100")
        taxonomy = load_taxonomy()
        for label, code, table in (
            ("domain", domain, "domains"),
            ("desk", desk, "desks"),
            ("geo", geo, "geos"),
        ):
            if code and any(item not in taxonomy[table] for item in code.split(",")):
                raise ValueError(f"unknown {label}: {code}")
        reader = self._reader_for_briefing() if profile else None
        restricted = reader is not None and reader["read_scope"] != "all"
        lens = load_lens(reader["goal_lens"] if reader else lens_id, lenses_dir=self.lenses_dir)
        events = self.ledger.list_events(status="active", limit=-1, live_only=live_only,
                                         facets={"domain": domain, "desk": desk, "geo": geo})
        scored: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for ev in events:
            if live_only and ev["source"] == "wiki":
                continue
            if restricted and reader["read_scope"] == "read_only" and reader["read_versions"].get(ev["event_id"]) != document_version(
                ev["doc_id"], ev["title"], ev["body_text"]
            ):
                continue
            fb_delta = self.ledger.get_feedback_delta(ev["event_id"], lens.lens_id)
            scoring = score_event_for_lens(ev, lens, feedback_delta=fb_delta, profile=reader)
            if reader is not None and scoring.get("kept") is False:
                continue
            scored.append((ev, scoring))
            if live_only and len(scored) == limit:
                break
        scored.sort(key=lambda pair: (pair[1]["score"], pair[0]["valid_at"]), reverse=True)
        ranked: list[dict[str, Any]] = []
        for ev, scoring in scored[:limit]:
            enriched = self._enrich_event(ev, include_history=not restricted, live_only=live_only)
            brief = self.llm.summarize_event(ev, lens, allow_network=live_llm)
            extract = brief.get("extract") if isinstance(brief, dict) else None
            if not isinstance(extract, dict):
                extract = resolve_extract(ev)
            facts = {key: ev["facts"][key] for key in ("bullets", "chronology", "evidence_spans")
                     if key in ev.get("facts", {})}
            if live_only and facts.get("bullets") and not facts.get("chronology"):
                facts["chronology"] = fact_chronology([line for line in facts["bullets"] if isinstance(line, str)])
            ranked.append(
                {
                    "event_id": ev["event_id"],
                    "doc_id": ev["doc_id"],
                    "version": document_version(ev["doc_id"], ev["title"], ev["body_text"]),
                    "authority_tier": (ev.get("meta") or {}).get("authority_tier") if ev["source"] not in ("dart", "koneps") else "T1",
                    "title": ev["title"],
                    "source": ev["source"],
                    "url": ev["url"],
                    "valid_at": ev["valid_at"],
                    "revision_count": ev["revision_count"],
                    "is_correction": ev["is_correction"],
                    "score": scoring["score"],
                    "scoring": scoring,
                    "brief": brief,
                    "facts": facts,
                    "extract": extract,
                    "diff": enriched["diff"],
                    "xray": enriched["xray"],
                    "verification": enriched["verification"],
                    "chunks": self._chunks_for(ev.get("doc_id")),
                    "previous_chunks": [] if restricted else self._chunks_for(enriched["previous_doc_id"]),
                    "facets": _public_facets(ev),
                }
            )
        return {
            "status": "ok",
            "lens": {"lens_id": lens.lens_id, "name": lens.name, "token_count": lens.token_count},
            "count": len(ranked),
            "items": ranked,
        }

    def _reader_for_briefing(self) -> dict[str, Any]:
        """Attach the real read boundary and concept hops. Scoring does not invent either."""
        reader = dict(self.reader_profile.get())
        try:
            hop = int(reader.get("unfamiliarity_hop") or 0)
        except (TypeError, ValueError):
            hop = 0
        if hop not in (0, 1, 2):
            hop = 0
        with self.ledger.write_lock:
            boundary = self.memory.query_with_boundary("", scope="all", unfamiliarity=hop)
        read_ids = [str(item) for item in boundary.get("read_event_ids") or []]
        reader["read_event_ids"] = read_ids
        reader["read_versions"] = boundary["read_versions"]
        reader["frontier_event_ids"] = [
            str(item.get("event_id"))
            for item in boundary.get("unknown_frontier") or []
            if isinstance(item, dict) and item.get("event_id")
        ]
        with self.ledger.write_lock:
            reader["concept_hops"] = self._concept_hop_cards(read_ids, hop)
        return reader

    def _concept_hop_cards(self, origins: list[str], hop: int) -> list[dict[str, Any]]:
        if hop < 1 or not origins:
            return []
        placeholders = ",".join("?" for _ in origins)
        rows = self.ledger.conn.execute(
            f"""
            SELECT h.destination AS event_id, MIN(h.hop) AS hop, e.title AS title, e.summary AS summary
            FROM concept_hops AS h
            JOIN events_current AS e ON e.event_id = h.destination
            WHERE h.origin IN ({placeholders}) AND h.hop <= ? AND e.status = 'active'
            GROUP BY h.destination
            ORDER BY hop ASC, h.destination ASC
            """,
            (*origins, hop),
        ).fetchall()
        return [
            {
                "event_id": str(row["event_id"]),
                "hop": int(row["hop"]),
                "title": str(row["title"] or ""),
                "summary": str(row["summary"] or ""),
            }
            for row in rows
        ]

    def list_storm(self) -> dict[str, Any]:
        from mangroo.engine.storm_bridge import budget, list_reports

        return {"items": list_reports(self), "budget": budget(self)}

    def post_storm(self, payload: dict[str, Any]) -> dict[str, Any]:
        from mangroo.engine.storm_bridge import generate

        if not isinstance(payload, dict):
            raise ValueError("JSON 객체가 필요합니다.")
        topic = payload.get("topic")
        if not isinstance(topic, str) or not topic.strip():
            raise ValueError("topic is required")
        event_id = payload.get("event_id")
        if event_id is not None and not isinstance(event_id, str):
            raise ValueError("event_id must be a string")
        if "refresh" in payload and not isinstance(payload.get("refresh"), bool):
            raise ValueError("refresh must be a boolean")
        report = generate(self, topic, event_id=event_id or None, refresh=bool(payload.get("refresh")))
        return {"dossier": report, "storm_executed": report["mode"] == "storm" and report["status"] != "cached",
                "storm_status": report.get("model_status", report["mode"]), "budget": storm_bridge.budget(self)}

    def get_storm(self, slug: str) -> dict[str, Any] | None:
        from mangroo.engine.storm_bridge import get_report

        report = get_report(self, str(slug or "").strip())
        if report is None:
            return None
        return {"dossier": report}

    def get_event_detail(
        self,
        event_id: str,
        *,
        as_of: str | None = None,
        valid_as_of: str | None = None,
    ) -> dict[str, Any] | None:
        if as_of or valid_as_of:
            snap = self.ledger.get_event_as_of(event_id, as_of_iso=as_of, valid_as_of_iso=valid_as_of)
            if not snap:
                return None
            history = self.ledger.get_event_history(event_id)
            return {
                "status": "ok",
                "mode": "as_of",
                "as_of": as_of,
                "valid_as_of": valid_as_of,
                "snapshot": snap,
                "history": history,
                "chunks": self._chunks_for(snap.get("doc_id")),
            }
        ev = self.ledger.get_event(event_id)
        if not ev:
            return None
        enriched = self._enrich_event(ev)
        history = self.ledger.get_event_history(event_id)
        return {
            "status": "ok",
            "mode": "current",
            "event": ev,
            "history": history,
            "diff": enriched["diff"],
            "xray": enriched["xray"],
            "verification": enriched["verification"],
            "chunks": self._chunks_for(ev.get("doc_id")),
        }

    def post_read(self, payload: dict[str, Any]) -> dict[str, Any]:
        event_id = payload.get("event_id")
        claim_id = payload.get("claim_id")
        ephemeral = payload.get("ephemeral", False)
        if not isinstance(ephemeral, bool) or not isinstance(event_id, str) or not event_id:
            raise ValueError("Invalid read request")
        if claim_id is not None and (not isinstance(claim_id, str) or not claim_id):
            raise ValueError("Invalid claim_id")
        with self.ledger.write_lock:
            event = self.ledger.get_event(event_id)
            if not event or payload.get("doc_id", event["doc_id"]) != event["doc_id"]:
                raise ValueError("Event unavailable or changed")
            if "version" in payload and payload["version"] != document_version(event["doc_id"], event["title"], event["body_text"]):
                raise ValueError("Document changed")
            if not ephemeral:
                self.memory.mark_read(event_id, exposure_kind="claim" if claim_id else "event", claim_id=claim_id)
        return {"event_id": event_id, "recorded": not ephemeral}

    def claims(self, q: str = "", scope: str = "all", unfamiliarity: int = 2,
               bridge_a: str = "", bridge_b: str = "") -> dict[str, Any]:
        if scope not in ("read_only", "all", "frontier") or unfamiliarity not in (0, 1, 2):
            raise ValueError("Invalid scope or unfamiliarity")
        if bool(bridge_a) != bool(bridge_b):
            raise ValueError("Both bridge endpoints are required")
        with self.ledger.write_lock:
            result = self.memory.query_with_boundary(q, scope=scope, unfamiliarity=unfamiliarity)
            if scope == "read_only":
                result["read_docs"] = self._read_current_docs()
            if bridge_a:
                result["bridge"] = self.memory.bridge(bridge_a, bridge_b, scope)
            return result

    def memory_view(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.ledger.write_lock:
            if payload is not None:
                name, entry = payload.get("filename"), payload.get("entry_id")
                if name not in ("my_manual.md", "redlines.md", "read_log.md") or not isinstance(entry, str) or not entry:
                    raise ValueError("Invalid memory entry")
                self.memory.delete_entry(name, entry)
            return {"files": self.memory.files()}

    def post_feedback(self, payload: dict[str, Any]) -> dict[str, Any]:
        event_id = str(payload.get("event_id") or "").strip()
        lens_id = str(payload.get("lens_id") or "semi_sales").strip()
        action = str(payload.get("action") or "").strip()
        client_seq = str(payload.get("client_seq") or "").strip()
        if not event_id or not action or not client_seq:
            raise ValueError("event_id, action, and client_seq are required")
        result = self.ledger.record_feedback(
            event_id=event_id,
            lens_id=lens_id,
            action=action,
            client_seq=client_seq,
            restore_seq=payload.get("restore_seq"),
        )
        result["rollback_supported"] = True
        return result

    def profile_view(self) -> dict[str, Any]:
        return getme_core.profile(self.reader_profile)

    def profile_update(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        op_id = str(payload.get("op_id") or "")
        fields = payload.get("profile") if isinstance(payload.get("profile"), dict) else {
            key: value for key, value in payload.items() if key != "op_id"
        }
        return getme_core.profile(self.reader_profile, fields, op_id=op_id)

    def profile_reset(self, payload: dict[str, Any] | None = None, *, op_id: str = "") -> dict[str, Any]:
        body = payload or {}
        chosen = op_id or str(body.get("op_id") or "")
        return self.reader_profile.reset(op_id=chosen)

    def wiki_term(self, term: str) -> dict[str, Any]:
        with self._wiki_lock:
            try:
                card = lookup_term(term, offline=False, cache=self._wiki_cards)
            except (OSError, RuntimeError, json.JSONDecodeError):
                return {"status": "degraded", "term": term, "next": []}
        return {"status": "ok", **card}

    def facets(self) -> dict[str, Any]:
        taxonomy = load_taxonomy()
        public = {
            "version": str(taxonomy.get("version") or ""),
            "domains": taxonomy.get("domains") if isinstance(taxonomy.get("domains"), dict) else {},
            "desks": taxonomy.get("desks") if isinstance(taxonomy.get("desks"), dict) else {},
            "geos": taxonomy.get("geos") if isinstance(taxonomy.get("geos"), dict) else {},
        }
        if isinstance(taxonomy.get("legacy_beat_map"), dict):
            public["legacy_beat_map"] = taxonomy["legacy_beat_map"]
        return {"status": "ok", "taxonomy": public, "counts": self.ledger.facet_counts()}

    def viz_overview(self, window: str | None = None, domain: str | None = None) -> dict[str, Any]:
        days = parse_window(None if window is None else str(window))
        code = parse_domain(None if domain is None else str(domain))
        with self.ledger.write_lock:
            views = cached_overview(self.ledger.conn, days, code)
        return {"status": "ok", "window_days": days, "domain": code, "viz_views": views}

    def viz_keyword(self, q: str | None) -> dict[str, Any]:
        term = parse_keyword(q)
        with self.ledger.write_lock:
            result = cached_keyword(self.ledger.conn, term)
        wiki = self._viz_wiki.get(term) or wiki_card(term, self._wiki_cards.get(term.casefold(), {}))
        return {"status": "ok", **result, "wiki": wiki}

    @staticmethod
    def _enforce_xray_policy(url: str) -> None:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        banned: set[str] = {str(p).strip().lower().rstrip(".") for p in FORBIDDEN_PROVIDERS if p}
        try:
            for entry in load_registry().get("banned_sources") or []:
                if isinstance(entry, dict):
                    bid = str(entry.get("id") or "").strip().lower().rstrip(".")
                    if bid:
                        banned.add(bid)
                    for domain in entry.get("domains") or []:
                        d = str(domain).strip().lower().rstrip(".")
                        if d:
                            banned.add(d)
        except Exception:
            pass
        for domain in banned:
            if host == domain or host.endswith("." + domain):
                raise PolicyViolationError(f"Blocked domain: {host}")

    @staticmethod
    def _extract_xray_visible(decoded: str) -> str:
        if "<" in decoded and ">" in decoded:
            from mangroo.collectors.rss import extract_article_text

            extracted = extract_article_text(decoded)
            if extracted and extracted.strip():
                return extracted.strip()
        return decoded.strip()

    def xray(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Compare pasted text, or one fetched URL (with bounded Jina Reader fallback), with the local ledger."""
        raw_text = str((payload or {}).get("text") or "")
        url = str((payload or {}).get("url") or "").strip()
        via = "text"
        if url:
            self._enforce_xray_policy(url)
            validate_url(url, resolve_dns=True)
            via = "direct"
            inspect_feed = payload.get("inspect_feed") is True
            if inspect_feed and url not in {r["url"] for r in load_registry()["sources"] if r["enabled"]}:
                raise ValueError("Inspection requires an active registry URL")
            primary_text = ""
            try:
                fetched = safe_fetch_bytes(
                    url,
                    timeout=XRAY_TIMEOUT_SEC,
                    max_bytes=MAX_RESPONSE_BYTES,
                    resolve_dns=True,
                )
                if len(fetched) > MAX_RESPONSE_BYTES:
                    raise ResponseTooLargeError(f"Response exceeded {MAX_RESPONSE_BYTES} bytes")
                primary_text = self._extract_xray_visible(fetched.decode("utf-8", errors="replace"))
            except (PolicyViolationError, SSRFBlockedError, ResponseTooLargeError):
                raise
            except Exception:
                primary_text = ""

            # Fall back to Jina Reader only when primary hydration fails or yields <120 visible chars.
            if inspect_feed or len(primary_text.strip()) < 120:
                via = "jina"
                reader_url = f"https://r.jina.ai/{url}"
                validate_url(reader_url, resolve_dns=True)
                reader_bytes = safe_fetch_bytes(
                    reader_url,
                    timeout=XRAY_TIMEOUT_SEC,
                    max_bytes=MAX_RESPONSE_BYTES,
                    resolve_dns=True,
                )
                if len(reader_bytes) > MAX_RESPONSE_BYTES:
                    raise ResponseTooLargeError(f"Reader response exceeded {MAX_RESPONSE_BYTES} bytes")
                reader_text = reader_bytes.decode("utf-8", errors="replace").strip()
                raw_text = reader_text or primary_text
            else:
                raw_text = primary_text
        if not raw_text.strip():
            raise ValueError("text or url is required")
        sanitized = sanitize_untrusted_text(raw_text)
        analyzed = cap_prompt_body(sanitized)
        fenced = fence_untrusted_doc(analyzed, source="xray")
        hits = self.index.search_rrf(analyzed[:500] or analyzed, limit=5)
        top = hits[0] if hits else None
        seen = ""
        matched_doc = ""
        if top:
            matched = self.ledger.get_event(str(top["event_id"]))
            if matched:
                seen = str(matched.get("body_text") or "")
                matched_doc = str(matched.get("doc_id") or "")
        card = build_xray_card(analyzed, seen_text=seen)
        quote = ""
        fields = card.get("fields") or {}
        for key in ("amount", "subject", "deadline"):
            if fields.get(key):
                quote = str(fields[key])
                break
        verdict = self.verifier.verify(
            claim=analyzed[:180],
            quotes=[quote] if quote else [],
            source_texts=[seen] if seen else [],
            evidence_ids=[matched_doc] if matched_doc else [],
        )
        seen_n = len(card["already_seen_sentences"])
        new_n = len(card["new_only_sentences"])
        total = seen_n + new_n
        return {
            "status": "ok",
            "fenced": fenced.startswith("<UNTRUSTED_DOC"),
            "via": via,
            "duplicate_pct": round(100 * seen_n / total) if total else 0,
            "new_sentences": card["new_only_sentences"][:8],
            "warnings": card["warnings"],
            "missing_fields": card["missing_fields"],
            "verdict": verdict.verdict,
            "rrf_score": float(top["rrf_score"]) if top else 0.0,
            "matched_event_id": str(top["event_id"]) if top else None,
            "extract": card.get("extract") or resolve_extract({"text": analyzed}),
        }

    def trace_event(self, event_id: str) -> dict[str, Any] | None:
        """Build the RRF / FIRE / cache receipt for one event and store it."""
        event = self.ledger.get_event(event_id)
        if not event:
            return None
        started = time.perf_counter()
        query = " ".join(
            part for part in (str(event.get("title") or ""), str(event.get("summary") or "")) if part
        ).strip() or event_id
        hits = self.index.search_rrf(query, limit=5)
        chosen = next((hit for hit in hits if hit.get("event_id") == event_id), None)
        if chosen is None and hits:
            chosen = hits[0]
        body = str(event.get("body_text") or "")
        quote = body.strip().split("\n", 1)[0][:180]
        trace_doc = str(event.get("doc_id") or "")
        verified = self.verifier.verify(
            claim=str(event.get("title") or "")[:180],
            quotes=[quote] if quote else [],
            source_texts=[body] if body else [],
            evidence_ids=[trace_doc] if trace_doc else [],
            opposite_slot=(event.get("meta") or {}).get("opposite_slot") if isinstance(event.get("meta"), dict) else None,
        )
        return self.ledger.record_event_trace(
            event_id,
            {
                "rrf_score": round(float(chosen["rrf_score"]), 6) if chosen else 0.0,
                "fts_match": 1 if chosen and chosen.get("bm25_rank") else 0,
                "vec_score": round(float(chosen.get("cosine") or 0), 6) if chosen else 0.0,
                "fire_hops": int(verified.hops_used),
                "deeptrace_quote": verified.matched_quotes[0] if verified.matched_quotes else "",
                "cache_hit": 1 if self.ledger.has_llm_cache(event_id) else 0,
                "elapsed_ms": max(0, int((time.perf_counter() - started) * 1000)),
            },
        )

    def simulate_amendment(self, payload: dict[str, Any], *, client_host: str) -> dict[str, Any]:
        """Insert one [기재정정] revision. Only a loopback client may call this."""
        if not is_loopback_host(client_host):
            raise PermissionError("정정 시뮬레이션은 127.0.0.1 또는 ::1 에서만 허용됩니다")
        order = str((payload or {}).get("order") or "forward").strip().lower()
        if order not in {"forward", "reverse"}:
            raise ValueError("order must be forward or reverse")
        event_id = str((payload or {}).get("event_id") or "").strip()
        if not event_id:
            found = self.ledger.list_events(limit=1)
            if not found:
                raise KeyError("no events")
            event_id = str(found[0]["event_id"])
        current = self.ledger.get_event(event_id)
        history = self.ledger.get_event_history(event_id)
        if not current or not history:
            raise KeyError(event_id)
        latest_ingested = max(parse_utc_iso(str(row["ingested_at"])) for row in history)
        earliest_valid = min(parse_utc_iso(str(row["valid_at"])) for row in history)
        ingested_dt = max(parse_utc_iso(utc_now_iso()), latest_ingested + dt.timedelta(seconds=2))
        ingested_at = ingested_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        if order == "reverse":
            valid_at = (earliest_valid - dt.timedelta(hours=1)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        else:
            valid_at = ingested_at
        seq = "9" + ingested_dt.strftime("%Y%m%d%H%M%S")
        old_body = str(history[-1]["body_text"] or current.get("body_text") or "")
        new_body = (
            old_body.rstrip()
            + f" [기재정정] 접수 {seq} 투자금액을 1,280억원으로 정정하고 완료 기한을 2027-12-31로 바꾼다."
        )
        facts = dict(current.get("facts") or {})
        facts["amount"] = "1,280억원"
        facts["deadline"] = "2027-12-31"
        doc = {
            "doc_id": f"sim:{seq}",
            "source": str(current.get("source") or "dart"),
            "external_id": seq,
            "rcept_no": seq,
            "event_id": event_id,
            "event_seq": seq,
            "title": "[기재정정] " + str(current.get("title") or "사건"),
            "summary": "[기재정정] 투자금액 1,280억원, 완료 2027-12-31",
            "raw_text": new_body,
            "url": str(current.get("url") or "https://dart.fss.or.kr"),
            "is_correction": True,
            "published_at": valid_at,
            "facts": facts,
            "meta": {"simulated": True, "order": order},
        }
        with self.ledger.write_lock:
            self.ledger.conn.execute("BEGIN IMMEDIATE")
            try:
                folded = self.ledger.ingest_document(doc, ingested_at=ingested_at, in_transaction=True)
                self.index.index_document(
                    doc_id=str(doc["doc_id"]), event_id=event_id, title=str(doc["title"]),
                    summary=str(doc["summary"]), body_text=new_body, in_transaction=True,
                )
                self.claim_store.index_document(doc, event_id)
                self.claim_store.precompute_hops()
                self.views.rebuild()
                self.ledger.conn.execute("COMMIT")
            except Exception:
                self.ledger.conn.execute("ROLLBACK")
                raise
        before_at = (ingested_dt - dt.timedelta(seconds=1)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        diff = build_revision_diff(old_body, new_body, max_lines=3)
        return {
            "status": "ok",
            "order": order,
            "event_id": event_id,
            "inserted": {"event_seq": seq, "valid_at": valid_at, "ingested_at": ingested_at},
            "diff": diff,
            "before": self.ledger.get_event_as_of(event_id, before_at),
            "after": self.ledger.get_event_as_of(event_id, ingested_at),
            "revision_count": folded["revision_count"],
        }

    def dossier(self, corp: str) -> dict[str, Any] | None:
        from mangroo.collectors.dossier import get_dossier

        found = get_dossier(corp)
        if found is None:
            return None
        return {"status": "ok", "dossier": found}

    def reading(
        self,
        event_id: str,
        *,
        lens: str = "semi_sales",
        depth: str = "실무",
    ) -> dict[str, Any] | None:
        event = self.ledger.get_event(event_id)
        if not event:
            return None
        chosen = depth if depth in ("입문", "실무") else "실무"
        return {
            "status": "ok",
            "event_id": event_id,
            "lens": lens,
            "depth": chosen,
            "stance": balance([event]),
            "reading": recommend(event, lens=lens, depth=chosen),
        }

    def _chunks_for(self, doc_id: Any) -> list[dict[str, Any]]:
        if not isinstance(doc_id, str) or not doc_id:
            return []
        return cited_chunks(self.views.chunks(doc_id))

    def _read_current_docs(self) -> dict[str, str]:
        """event_id -> doc_id of the current document the reader opened."""
        with self.ledger.write_lock:
            self.memory.project()
            rows = self.ledger.conn.execute(
                """
                SELECT e.event_id, e.doc_id FROM read_boundary r
                JOIN events_current e ON e.event_id=r.event_id AND e.doc_id=r.doc_id
                WHERE r.claim_id='' AND e.status='active'
                AND r.version=document_version(e.doc_id, e.title, e.body_text)
                """
            )
            return {str(event_id): str(doc_id) for event_id, doc_id in rows}

    def _scope_docs(self, scope: str) -> dict[str, str] | None:
        if scope == "all":
            return None
        if scope == "read_only":
            return self._read_current_docs()
        if scope != "frontier":
            raise ValueError("Invalid scope")
        with self.ledger.write_lock:
            boundary = self.memory.query_with_boundary("", scope="frontier")
            frontier = {row["event_id"] for row in boundary["unknown_frontier"]}
            return {event: doc for event, doc in self.ledger.conn.execute(
                "SELECT event_id,doc_id FROM events_current WHERE status='active'"
            ) if event in frontier}

    def issues(self, issue_tracker_id: str = "", scope: str = "all") -> dict[str, Any]:
        allowed = self._scope_docs(scope)
        items = []
        for issue in self.views.issues(issue_tracker_id):
            presented = self._present_issue(issue, allowed)
            if presented is not None:
                items.append(presented)
        return {"status": "ok", "count": len(items), "issues": items}

    def statements(self, speaker: str = "", scope: str = "all") -> dict[str, Any]:
        allowed = self._scope_docs(scope)
        rows = list(self.views.statements(speaker))
        if allowed is not None:
            rows = [row for row in rows if _current_doc(row.get("provenance") or {}, allowed)]
        rows = _recompute_changes(rows)
        return {"status": "ok", "count": len(rows), "statements": rows}

    def _present_issue(self, issue: dict[str, Any], allowed: dict[str, str] | None) -> dict[str, Any] | None:
        chunks = [chunk for chunk in issue.get("chunks") or [] if isinstance(chunk, dict)]
        if allowed is not None:
            chunks = [
                chunk for chunk in chunks
                if _current_doc(chunk.get("provenance") or {}, allowed)
            ]
            if not chunks:
                return None
        kept = {chunk.get("chunk_id") for chunk in chunks}
        quotes = [str((chunk.get("provenance") or {}).get("evidence_quote") or "") for chunk in chunks]
        timeline = []
        for row in issue.get("timeline") or []:
            ids = [chunk_id for chunk_id in row.get("chunk_ids") or [] if chunk_id in kept]
            if allowed is not None and not ids:
                continue
            delta = _delta_text(row.get("delta"))
            if allowed is not None and delta and not any(delta in quote for quote in quotes if quote):
                delta = ""
            timeline.append(
                {
                    "event_id": row.get("event_id"),
                    "title": row.get("title"),
                    "published_at": row.get("published_at"),
                    "delta": delta,
                    "chunk_ids": ids,
                }
            )
        if allowed is None:
            summary = [line for line in issue.get("summary") or [] if isinstance(line, str)]
            title = issue.get("title") or ""
            distribution = issue.get("authority_distribution") or {}
            if not isinstance(distribution, dict):
                distribution = dict(distribution)
            chunk_ids = list(issue.get("chunk_ids") or [])
        else:
            summary = [line for line in issue.get("summary") or [] if isinstance(line, str) and any(line in quote for quote in quotes)]
            title = timeline[-1]["title"] if timeline else ""
            distribution = {}
            for chunk in chunks:
                tier = str((chunk.get("provenance") or {}).get("authority_tier") or "")
                if tier:
                    distribution[tier] = distribution.get(tier, 0) + 1
            chunk_ids = [chunk.get("chunk_id") for chunk in chunks]
        presented = {
            "issue_tracker_id": issue.get("issue_tracker_id"),
            "title": title,
            "summary": summary,
            "timeline": timeline,
            "authority_distribution": distribution,
            "chunk_ids": chunk_ids,
            "chunks": chunks,
        }
        presented["synthesis"] = synthesize_issue(presented)
        return presented


def _current_doc(provenance: dict[str, Any], allowed: dict[str, str]) -> bool:
    event_id = str(provenance.get("event_id") or "")
    doc_id = str(provenance.get("doc_id") or "")
    return bool(doc_id) and allowed.get(event_id) == doc_id


def _recompute_changes(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """SHIFT is relative only to statements still in view, in spoken order."""
    previous: dict[tuple[str, str], str] = {}
    visible: list[dict[str, Any]] = []
    for row in rows:
        copied = dict(row)
        polarity = copied.get("stance_polarity")
        speaker = str(copied.get("speaker") or "")
        change = "CONSISTENT"
        if polarity in ("support", "oppose") and speaker:
            key = (str((row.get("provenance") or {}).get("issue_tracker_id") or ""), speaker)
            prior = previous.get(key)
            if prior is not None and prior != polarity:
                change = "SHIFT"
            previous[key] = polarity
        copied["change"] = change
        visible.append(copied)
    return visible


def _delta_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        inner = value.get("summary") or value.get("text") or ""
        return inner if isinstance(inner, str) else ""
    return ""


def _private_route(path: str, scope: str = "", profile: str = "") -> bool:
    cleaned = path.rstrip("/")
    if cleaned == "/api/storm" or cleaned.startswith("/api/storm/"):
        return True
    if cleaned in ("/api/read", "/api/claims", "/api/memory", "/api/profile", "/api/analyze", "/api/analyses", "/api/analyze/note", "/api/vault"):
        return True
    if cleaned == "/api/briefing":
        return _as_bool(profile)
    if scope not in ("read_only", "frontier"):
        return False
    return cleaned == "/api/statements" or cleaned == "/api/issues" or cleaned.startswith("/api/issues/")


def is_loopback_host(host: str) -> bool:
    """True only for a loopback peer. Host headers are not trusted."""
    raw = (host or "").strip().strip("[]")
    if raw.lower() in {"127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(raw).is_loopback
    except ValueError:
        return False


def _local_request(peer: str, headers: Any) -> bool:
    authority = headers.get("host", "")
    origin = headers.get("origin")
    try:
        host = urllib.parse.urlsplit("//" + authority).hostname or ""
    except ValueError:
        return False
    return (is_loopback_host(peer) and (host == "localhost" or is_loopback_host(host))
            and (not origin or origin in ("http://" + authority, "https://" + authority)))


def create_app(service: MangrooService) -> Any:
    """Create FastAPI app if fastapi is installed; otherwise return the service for stdlib server."""
    if service._project_db:
        load_live_keys()
    if not FASTAPI_AVAILABLE or FastAPI is None:
        return service

    app = FastAPI(title="MANGROO Tier 1 API", version="0.1.0")

    @app.middleware("http")
    async def local_memory(request: Request, call_next: Any) -> Any:
        path = request.url.path
        scope = request.query_params.get("scope", "")
        if not _private_route(path, scope, request.query_params.get("profile", "")):
            return await call_next(request)
        if not _local_request(request.client.host if request.client else "", request.headers):
            return JSONResponse({"error": "loopback only"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/read")
    def api_read(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return service.post_read(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/claims")
    def api_claims(q: str = "", scope: str = "all", unfamiliarity: int = 2,
                   bridge_a: str = "", bridge_b: str = "") -> dict[str, Any]:
        try:
            return service.claims(q, scope, unfamiliarity, bridge_a, bridge_b)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/memory")
    def api_memory() -> dict[str, Any]:
        return service.memory_view()

    @app.post("/api/memory")
    def api_delete_memory(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return service.memory_view(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return service.health()

    @app.get("/api/vault")
    def api_vault(domain: str = "", desk: str = "", geo: str = "", q: str = "", offset: int = 0, limit: int = 100) -> dict[str, Any]:
        try:
            return service.vault(domain=domain, desk=desk, geo=geo, q=q, offset=offset, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/briefing")
    def api_briefing(
        lens: str = "semi_sales",
        limit: int = 10,
        live_only: bool = False,
        domain: str = "",
        desk: str = "",
        geo: str = "",
        profile: str = "",
    ) -> dict[str, Any]:
        try:
            return service.briefing(
                lens_id=lens,
                limit=limit,
                live_only=live_only,
                live_llm=False,
                domain=domain,
                desk=desk,
                geo=geo,
                profile=_as_bool(profile),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/facets")
    def api_facets() -> dict[str, Any]:
        return service.facets()

    @app.get("/api/viz/overview")
    def api_viz_overview(window: str = "30", domain: str = "") -> dict[str, Any]:
        try:
            return service.viz_overview(window, domain)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/viz/keyword")
    def api_viz_keyword(q: str = "") -> dict[str, Any]:
        try:
            return service.viz_keyword(q)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/profile")
    def api_profile() -> dict[str, Any]:
        return service.profile_view()

    @app.post("/api/profile")
    def api_profile_update(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return service.profile_update(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/profile")
    def api_profile_delete(op_id: str = "") -> dict[str, Any]:
        try:
            return service.profile_reset(op_id=op_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/storm")
    def api_storm_list() -> dict[str, Any]:
        return service.list_storm()

    @app.post("/api/storm/run")
    @app.post("/api/storm")
    def api_storm_create(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return service.post_storm(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/storm/{slug}")
    def api_storm_one(slug: str) -> dict[str, Any]:
        row = service.get_storm(urllib.parse.unquote(slug))
        if not row:
            raise HTTPException(status_code=404, detail="dossier not found")
        return row

    @app.get("/api/wiki/{term}")
    def api_wiki(term: str) -> dict[str, Any]:
        try:
            return service.wiki_term(term)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/issues")
    def api_issues(issue_tracker_id: str = "", scope: str = "all") -> dict[str, Any]:
        try:
            return service.issues(issue_tracker_id, scope)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/issues/{issue_tracker_id:path}")
    def api_issue_detail(issue_tracker_id: str, scope: str = "all") -> dict[str, Any]:
        try:
            result = service.issues(urllib.parse.unquote(issue_tracker_id), scope)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not result["issues"]:
            raise HTTPException(status_code=404, detail="Issue not found")
        return result

    @app.get("/api/statements")
    def api_statements(speaker: str = "", scope: str = "all") -> dict[str, Any]:
        try:
            return service.statements(speaker, scope)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/events/{event_id:path}")
    def api_event(
        event_id: str,
        as_of: str | None = None,
        valid_as_of: str | None = None,
    ) -> dict[str, Any]:
        try:
            detail = service.get_event_detail(event_id, as_of=as_of, valid_as_of=valid_as_of)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not detail:
            raise HTTPException(status_code=404, detail="Event not found")
        return detail

    @app.post("/api/feedback")
    def api_feedback(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return service.post_feedback(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/collect")
    def api_collect(request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            sources = _collect_scope(request.url.query)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        offline = True if not payload else bool(payload.get("offline", True))
        return service.collect(offline=offline, sources=sources)

    @app.post("/api/xray")
    def api_xray(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return service.xray(payload)
        except (ValueError, SSRFBlockedError, PolicyViolationError, OSError, TimeoutError) as exc:
            raise HTTPException(status_code=400, detail=type(exc).__name__) from exc

    @app.post("/api/analyze")
    def api_analyze(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return service.analyze(payload)
        except (SSRFBlockedError, PolicyViolationError, OSError, TimeoutError) as exc:
            raise HTTPException(status_code=400, detail=type(exc).__name__) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/analyses")
    def api_analyses() -> dict[str, Any]:
        return service.list_analyses()

    @app.post("/api/analyze/note")
    def api_analyze_note(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return service.analyze_note(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/trace/{event_id:path}")
    def api_trace(event_id: str) -> dict[str, Any]:
        row = service.trace_event(event_id)
        if not row:
            raise HTTPException(status_code=404, detail="Event not found")
        return row

    @app.post("/api/simulate/amendment")
    def api_simulate(payload: dict[str, Any], request: Request) -> dict[str, Any]:
        host = request.client.host if request.client else ""
        try:
            return service.simulate_amendment(payload, client_host=host)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="loopback only") from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Event not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/dossier/{corp:path}")
    def api_dossier(corp: str) -> Any:
        row = service.dossier(urllib.parse.unquote(corp))
        if not row:
            return JSONResponse(status_code=404, content={"error": "dossier not found"})
        return row

    @app.get("/api/reading/{event_id:path}")
    def api_reading(event_id: str, lens: str = "semi_sales", depth: str = "실무") -> Any:
        row = service.reading(urllib.parse.unquote(event_id), lens=lens, depth=depth)
        if not row:
            return JSONResponse(status_code=404, content={"error": "event not found"})
        return row

    @app.get("/", response_class=HTMLResponse)
    def spa_index() -> Any:
        code, public = resolve_public_file("/")
        if code != HTTPStatus.OK or public is None:
            raise HTTPException(status_code=int(code), detail="index.html missing")
        return HTMLResponse(public.read_text(encoding="utf-8"))

    @app.get("/app.html", response_class=HTMLResponse)
    def spa_app() -> Any:
        code, public = resolve_public_file("/app.html")
        if code != HTTPStatus.OK or public is None:
            raise HTTPException(status_code=int(code), detail="app.html missing")
        return HTMLResponse(public.read_text(encoding="utf-8"))

    @app.get("/manifest.webmanifest")
    def pwa_manifest() -> Any:
        code, public = resolve_public_file("/manifest.webmanifest")
        if code != HTTPStatus.OK or public is None:
            raise HTTPException(status_code=int(code), detail="manifest missing")
        return Response(content=public.read_bytes(), media_type=_CONTENT_TYPES[".webmanifest"])

    @app.get("/sw.js")
    def pwa_sw() -> Any:
        code, public = resolve_public_file("/sw.js")
        if code != HTTPStatus.OK or public is None:
            raise HTTPException(status_code=int(code), detail="sw.js missing")
        return Response(content=public.read_bytes(), media_type=_CONTENT_TYPES[".js"])

    @app.get("/assets/{asset_path:path}")
    def spa_asset(asset_path: str) -> Any:
        code, public = resolve_public_file("/assets/" + asset_path)
        if code != HTTPStatus.OK or public is None:
            raise HTTPException(status_code=int(code), detail="asset unavailable")
        mime = _CONTENT_TYPES.get(public.suffix.lower(), "application/octet-stream")
        return Response(content=public.read_bytes(), media_type=mime)

    return app


def create_stdlib_server(
    service: MangrooService,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
) -> ThreadingHTTPServer:
    """Create a stdlib HTTP server with the same local-only routes as FastAPI."""
    if service._project_db and is_loopback_host(host):
        load_live_keys()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 1024 * 1024))
            return json.loads(raw.decode("utf-8")) if raw else {}

        def _dispatch_intel(self, path: str, qs: dict[str, list[str]]) -> None:
            scope = (qs.get("scope") or ["all"])[0]
            try:
                if path == "/api/statements":
                    speaker = (qs.get("speaker") or [""])[0]
                    self._send_json(HTTPStatus.OK, service.statements(speaker, scope))
                    return
                if path == "/api/issues":
                    issue_id = (qs.get("issue_tracker_id") or [""])[0]
                    self._send_json(HTTPStatus.OK, service.issues(issue_id, scope))
                    return
                issue_id = urllib.parse.unquote(path[len("/api/issues/"):])
                result = service.issues(issue_id, scope)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if not result["issues"]:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Issue not found"})
                return
            self._send_json(HTTPStatus.OK, result)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            path = parsed.path

            if _private_route(path, qs.get("scope", [""])[0], qs.get("profile", [""])[0]):
                if not _local_request(self.client_address[0], self.headers):
                    self._send_json(403, {"error": "loopback only"})
                    return
            if path in ("/api/claims", "/api/memory"):
                try:
                    result = service.memory_view() if path == "/api/memory" else service.claims(
                        qs.get("q", [""])[0], qs.get("scope", ["all"])[0],
                        int(qs.get("unfamiliarity", ["2"])[0]),
                        qs.get("bridge_a", [""])[0], qs.get("bridge_b", [""])[0])
                    self._send_json(200, result)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return
            if path == "/api/analyses":
                self._send_json(HTTPStatus.OK, service.list_analyses())
                return
            if path == "/api/health":
                self._send_json(HTTPStatus.OK, service.health())
                return
            if path == "/api/vault":
                try:
                    self._send_json(HTTPStatus.OK, service.vault(
                        domain=qs.get("domain", [""])[0], desk=qs.get("desk", [""])[0],
                        geo=qs.get("geo", [""])[0], q=qs.get("q", [""])[0], offset=int(qs.get("offset", ["0"])[0]),
                        limit=int(qs.get("limit", ["100"])[0]),
                    ))
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "수집함 조회 조건을 확인하세요."})
                return
            if path == "/api/storm":
                self._send_json(HTTPStatus.OK, service.list_storm())
                return
            if path.startswith("/api/storm/"):
                slug = urllib.parse.unquote(path[len("/api/storm/"):])
                row = service.get_storm(slug)
                if not row:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "dossier not found"})
                else:
                    self._send_json(HTTPStatus.OK, row)
                return
            if path == "/api/briefing":
                lens = (qs.get("lens") or ["semi_sales"])[0]
                raw_limit = (qs.get("limit") or ["10"])[0]
                try:
                    limit = int(raw_limit)
                    self._send_json(HTTPStatus.OK, service.briefing(
                        lens_id=lens,
                        limit=limit,
                        live_only=_as_bool((qs.get("live_only") or [""])[0]),
                        live_llm=False,
                        domain=(qs.get("domain") or [""])[0],
                        desk=(qs.get("desk") or [""])[0],
                        geo=(qs.get("geo") or [""])[0],
                        profile=_as_bool((qs.get("profile") or [""])[0]),
                    ))
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/facets":
                self._send_json(HTTPStatus.OK, service.facets())
                return
            if path == "/api/viz/overview":
                try:
                    self._send_json(HTTPStatus.OK, service.viz_overview(
                        (qs.get("window") or ["30"])[0],
                        (qs.get("domain") or [""])[0],
                    ))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/viz/keyword":
                try:
                    self._send_json(HTTPStatus.OK, service.viz_keyword((qs.get("q") or [""])[0]))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/profile":
                self._send_json(HTTPStatus.OK, service.profile_view())
                return
            if path.startswith("/api/wiki/"):
                term = urllib.parse.unquote(path[len("/api/wiki/"):])
                try:
                    self._send_json(HTTPStatus.OK, service.wiki_term(term))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/issues" or path.startswith("/api/issues/") or path == "/api/statements":
                self._dispatch_intel(path, qs)
                return
            if path.startswith("/api/trace/"):
                event_id = urllib.parse.unquote(path[len("/api/trace/"):])
                row = service.trace_event(event_id)
                if not row:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Event not found", "event_id": event_id})
                else:
                    self._send_json(HTTPStatus.OK, row)
                return
            if path.startswith("/api/events/"):
                event_id = urllib.parse.unquote(path[len("/api/events/"):])
                as_of = (qs.get("as_of") or [None])[0]
                valid_as_of = (qs.get("valid_as_of") or [None])[0]
                try:
                    detail = service.get_event_detail(event_id, as_of=as_of, valid_as_of=valid_as_of)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                if not detail:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Event not found", "event_id": event_id})
                else:
                    self._send_json(HTTPStatus.OK, detail)
                return
            if path.startswith("/api/dossier/"):
                corp = urllib.parse.unquote(path[len("/api/dossier/"):])
                row = service.dossier(corp)
                if not row:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "dossier not found"})
                else:
                    self._send_json(HTTPStatus.OK, row)
                return
            if path.startswith("/api/reading/"):
                event_id = urllib.parse.unquote(path[len("/api/reading/"):])
                lens = (qs.get("lens") or ["semi_sales"])[0]
                depth = (qs.get("depth") or ["실무"])[0]
                row = service.reading(event_id, lens=lens, depth=depth)
                if not row:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "event not found"})
                else:
                    self._send_json(HTTPStatus.OK, row)
                return
            code, public = resolve_public_file(path)
            if code == HTTPStatus.OK and public is not None:
                body = public.read_bytes()
                mime = _CONTENT_TYPES.get(public.suffix.lower(), "application/octet-stream")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if code == HTTPStatus.FORBIDDEN:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Route not found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                payload = self._read_json()
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
                return

            if _private_route(path) and not _local_request(self.client_address[0], self.headers):
                self._send_json(403, {"error": "loopback only"})
                return
            if path in ("/api/read", "/api/memory"):
                try:
                    if not isinstance(payload, dict):
                        raise ValueError("Expected a JSON object")
                    self._send_json(200, service.post_read(payload) if path == "/api/read" else service.memory_view(payload))
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return
            if path == "/api/feedback":
                try:
                    self._send_json(HTTPStatus.OK, service.post_feedback(payload))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/profile":
                try:
                    self._send_json(HTTPStatus.OK, service.profile_update(payload))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/collect":
                try:
                    sources = _collect_scope(parsed.query)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                offline = bool(payload.get("offline", True))
                self._send_json(HTTPStatus.OK, service.collect(offline=offline, sources=sources))
                return
            if path == "/api/xray":
                try:
                    self._send_json(HTTPStatus.OK, service.xray(payload))
                except (ValueError, SSRFBlockedError, PolicyViolationError, OSError, TimeoutError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": type(exc).__name__})
                return
            if path in ("/api/storm", "/api/storm/run"):
                try:
                    self._send_json(HTTPStatus.OK, service.post_storm(payload))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/analyze":
                try:
                    self._send_json(HTTPStatus.OK, service.analyze(payload))
                except (SSRFBlockedError, PolicyViolationError, OSError, TimeoutError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": type(exc).__name__})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/analyze/note":
                try:
                    self._send_json(HTTPStatus.OK, service.analyze_note(payload))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if path == "/api/simulate/amendment":
                host = self.client_address[0] if self.client_address else ""
                try:
                    self._send_json(HTTPStatus.OK, service.simulate_amendment(payload, client_host=host))
                except PermissionError:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "loopback only"})
                except KeyError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Event not found"})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Route not found"})

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/profile":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Route not found"})
                return
            if not _local_request(self.client_address[0], self.headers):
                self._send_json(403, {"error": "loopback only"})
                return
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                payload = self._read_json()
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
                return
            op_id = str(payload.get("op_id") or (qs.get("op_id") or [""])[0])
            try:
                self._send_json(HTTPStatus.OK, service.profile_reset(payload, op_id=op_id))
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return ThreadingHTTPServer((host, port), Handler)
