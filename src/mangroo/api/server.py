"""MANGROO HTTP API (FastAPI auto-upgrade with stdlib ThreadingHTTPServer fallback)."""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import KOREA_TIME, official_today
from mangroo.collectors.registry import adapter_kind, load_registry
from mangroo.config import (
    APP_ROOT,
    DEFAULT_DB_PATH,
    DEFAULT_FIXTURES_DIR,
    DEFAULT_LENSES_DIR,
    FETCH_TIMEOUT_SEC,
    MAX_RESPONSE_BYTES,
    XRAY_TIMEOUT_SEC,
)
from mangroo.engine.diff_xray import build_revision_diff, build_xray_card
from mangroo.engine.lens_runner import ModelNeutralAdapter, cap_prompt_body, load_lens, score_event_for_lens
from mangroo.models import resolve_extract
from mangroo.engine.merger import EventMerger
from mangroo.engine.pipeline import collect_sources, commit_receipts
from mangroo.engine.verifier import FIREVerifier
from mangroo.engine.more_reading import recommend
from mangroo.engine.stance_balancer import balance
from mangroo.security import (
    PolicyViolationError,
    SSRFBlockedError,
    fence_untrusted_doc,
    safe_fetch_bytes,
    sanitize_untrusted_text,
    validate_url,
)
from mangroo.storage.hybrid_index import HybridIndex, SQLITE_VEC_AVAILABLE
from mangroo.storage.ledger import BiTemporalLedger, parse_utc_iso, utc_now_iso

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
    if any(part.endswith((".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm")) for part in lowered):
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


class MangrooService:
    """Framework-agnostic backend service backing both FastAPI and stdlib HTTP server."""

    def __init__(
        self,
        *,
        db_path: str | Path = DEFAULT_DB_PATH,
        lenses_dir: Path = DEFAULT_LENSES_DIR,
        fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    ) -> None:
        self.lenses_dir = Path(lenses_dir)
        self.fixtures_dir = Path(fixtures_dir)
        self.ledger = BiTemporalLedger(db_path)
        self.index = HybridIndex(self.ledger)
        self.merger = EventMerger(self.ledger, self.index)
        self.verifier = FIREVerifier()
        self.llm = ModelNeutralAdapter(self.ledger)
        self._last_collection: tuple[float, dt.date, list[dict[str, str]], bool] | None = None

    def close(self) -> None:
        self.ledger.close()

    def health(self) -> dict[str, Any]:
        with self.ledger.write_lock:
            events = self.ledger.list_events(limit=500)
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
        result = {
            "status": "ok",
            "backend": "fastapi" if FASTAPI_AVAILABLE else "stdlib",
            "sqlite_vec": SQLITE_VEC_AVAILABLE and self.index.uses_sqlite_vec,
            "journal_mode": self.ledger.journal_mode(),
            "event_count": len(events),
        }
        if collection is not None:
            result["collection"] = collection
        return result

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
        ingested, merged_count = commit_receipts(self, receipts)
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
        events = self.ledger.list_events(limit=500)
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
                }
                for r in receipts
            ],
            "ingested_docs": ingested,
            "merged_docs": merged_count,
            "active_events": len(events),
        }

    def _enrich_event(self, event: dict[str, Any], *, seen_text: str = "") -> dict[str, Any]:
        history = self.ledger.get_event_history(event["event_id"])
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
        ver = self.verifier.verify(
            claim=event["title"],
            quotes=raw_quotes,
            source_texts=[event["body_text"]],
        )
        return {
            "event": event,
            "history_count": len(history),
            "diff": diff,
            "xray": xray,
            "verification": ver.to_dict(),
        }

    def briefing(self, *, lens_id: str = "semi_sales", limit: int = 10, live_llm: bool = True) -> dict[str, Any]:
        if limit < 1 or limit > 100:
            raise ValueError("limit must be between 1 and 100")
        lens = load_lens(lens_id, lenses_dir=self.lenses_dir)
        events = self.ledger.list_events(status="active", limit=100)
        scored: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for ev in events:
            fb_delta = self.ledger.get_feedback_delta(ev["event_id"], lens.lens_id)
            scoring = score_event_for_lens(ev, lens, feedback_delta=fb_delta)
            scored.append((ev, scoring))
        scored.sort(key=lambda pair: (pair[1]["score"], pair[0]["valid_at"]), reverse=True)
        ranked: list[dict[str, Any]] = []
        for ev, scoring in scored[:limit]:
            enriched = self._enrich_event(ev)
            brief = self.llm.summarize_event(ev, lens, allow_network=live_llm)
            extract = brief.get("extract") if isinstance(brief, dict) else None
            if not isinstance(extract, dict):
                extract = resolve_extract(ev)
            ranked.append(
                {
                    "event_id": ev["event_id"],
                    "title": ev["title"],
                    "source": ev["source"],
                    "url": ev["url"],
                    "valid_at": ev["valid_at"],
                    "revision_count": ev["revision_count"],
                    "is_correction": ev["is_correction"],
                    "score": scoring["score"],
                    "scoring": scoring,
                    "brief": brief,
                    "extract": extract,
                    "diff": enriched["diff"],
                    "xray": enriched["xray"],
                    "verification": enriched["verification"],
                }
            )
        return {
            "status": "ok",
            "lens": {"lens_id": lens.lens_id, "name": lens.name, "token_count": lens.token_count},
            "count": len(ranked),
            "items": ranked,
        }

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
        }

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
        )
        result["rollback_supported"] = True
        return result

    def xray(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Compare pasted text, or one fetched URL, with the local ledger."""
        raw_text = str((payload or {}).get("text") or "")
        url = str((payload or {}).get("url") or "").strip()
        if url:
            validate_url(url, resolve_dns=True)
            fetched = safe_fetch_bytes(
                url,
                timeout=XRAY_TIMEOUT_SEC,
                max_bytes=MAX_RESPONSE_BYTES,
                resolve_dns=True,
            )
            raw_text = fetched.decode("utf-8", errors="replace")
        if not raw_text.strip():
            raise ValueError("text or url is required")
        sanitized = sanitize_untrusted_text(raw_text)
        analyzed = cap_prompt_body(sanitized)
        fenced = fence_untrusted_doc(analyzed, source="xray")
        hits = self.index.search_rrf(analyzed[:500] or analyzed, limit=5)
        top = hits[0] if hits else None
        seen = ""
        if top:
            matched = self.ledger.get_event(str(top["event_id"]))
            if matched:
                seen = str(matched.get("body_text") or "")
        card = build_xray_card(analyzed, seen_text=seen)
        quote = ""
        fields = card.get("fields") or {}
        for key in ("amount", "subject", "deadline"):
            if fields.get(key):
                quote = str(fields[key])
                break
        sources = [analyzed]
        if seen:
            sources.append(seen)
        verdict = self.verifier.verify(
            claim=analyzed[:180],
            quotes=[quote] if quote else [],
            source_texts=sources,
        )
        seen_n = len(card["already_seen_sentences"])
        new_n = len(card["new_only_sentences"])
        total = seen_n + new_n
        return {
            "status": "ok",
            "fenced": fenced.startswith("<UNTRUSTED_DOC"),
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
        verified = self.verifier.verify(
            claim=str(event.get("title") or "")[:180],
            quotes=[quote] if quote else [],
            source_texts=[body] if body else [],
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
        folded = self.ledger.ingest_document(doc, ingested_at=ingested_at)
        self.index.index_document(
            doc_id=str(doc["doc_id"]),
            event_id=event_id,
            title=str(doc["title"]),
            summary=str(doc["summary"]),
            body_text=new_body,
        )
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


def is_loopback_host(host: str) -> bool:
    """True only for a loopback peer. Host headers are not trusted."""
    raw = (host or "").strip().strip("[]")
    if raw.lower() in {"127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(raw).is_loopback
    except ValueError:
        return False


def create_app(service: MangrooService) -> Any:
    """Create FastAPI app if fastapi is installed; otherwise return the service for stdlib server."""
    if not FASTAPI_AVAILABLE or FastAPI is None:
        return service

    app = FastAPI(title="MANGROO Tier 1 API", version="0.1.0")

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return service.health()

    @app.get("/api/briefing")
    def api_briefing(lens: str = "semi_sales", limit: int = 10) -> dict[str, Any]:
        try:
            return service.briefing(lens_id=lens, limit=limit)
        except Exception as exc:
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
    """Create stdlib ThreadingHTTPServer exposing the exact same 5-endpoint JSON contract."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 1024 * 1024))
            return json.loads(raw.decode("utf-8")) if raw else {}

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            path = parsed.path

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, service.health())
                return
            if path == "/api/briefing":
                lens = (qs.get("lens") or ["semi_sales"])[0]
                raw_limit = (qs.get("limit") or ["10"])[0]
                try:
                    limit = int(raw_limit)
                    self._send_json(HTTPStatus.OK, service.briefing(lens_id=lens, limit=limit))
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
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

            if path == "/api/feedback":
                try:
                    self._send_json(HTTPStatus.OK, service.post_feedback(payload))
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

    return ThreadingHTTPServer((host, port), Handler)
