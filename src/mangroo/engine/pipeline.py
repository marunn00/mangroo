"""Parallel primary-source collection with a single main-thread ledger commit."""

from __future__ import annotations

import datetime as dt
from collections import Counter
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt
from mangroo.collectors.dart import collect_dart
from mangroo.collectors.koneps import collect_koneps
from mangroo.collectors.normalizer import screen_batch
from mangroo.collectors.registry import (
    CADENCE_SEC,
    DAILY_CADENCE_SEC,
    HOURLY_CADENCE_SEC,
    SourceHealth,
    adapter_kind,
    attach_source_meta,
    load_registry,
)
from mangroo.collectors.rss import collect_rss
from mangroo.collectors.http_gate import fetch_url as default_live_fetcher
import logging
from mangroo.config import FETCH_TIMEOUT_SEC
from mangroo.storage.chunker import ChunkProvenanceError

# 3개 출처를 한 번에 돌리고 남은 1슬롯은 늦은 출처가 나머지를 줄 세우지 않게 비워 둔다.
COLLECT_WORKERS = 4
SOURCE_ORDER = ("dart", "koneps", "rss")
# One receipt per kind. koneps stays a single job even though the registry has three rows.
_EXTRA_KIND_ORDER = ("gdelt", "guardian", "frontier", "hn_algolia", "html_diff", "wiki")
# Keys filled only when the caller did not pass a fetcher and the run is live.
LIVE_FETCH_KEYS = ("gdelt", "guardian", "geeknews", "wiki", "wikidata", "rss", "frontier", "hn_algolia")


def enabled_rss_feed_urls() -> list[str]:
    """Enabled registry RSS URLs. Ids are never returned as URLs."""
    try:
        sources = load_registry().get("sources") or []
    except Exception:
        return []
    urls: list[str] = []
    for src in sources:
        if not isinstance(src, dict) or src.get("enabled") is not True:
            continue
        source_id = str(src.get("id") or "")
        if adapter_kind(src) != "rss" and not source_id.endswith("_rss"):
            continue
        url = src.get("url")
        if isinstance(url, str) and url.startswith("https://"):
            urls.append(url)
    return urls


def _with_live_fetchers(
    fetchers: dict[str, Callable[..., Any]] | None,
    *,
    offline: bool,
) -> dict[str, Callable[..., Any]]:
    merged: dict[str, Callable[..., Any]] = dict(fetchers or {})
    if offline:
        return merged
    for key in LIVE_FETCH_KEYS:
        merged.setdefault(key, default_live_fetcher)
    return merged


def _resolve_fetcher(
    fetchers: dict[str, Callable[..., Any]],
    kind: str,
    source_id: str,
    ids: list[str],
) -> Callable[..., Any] | None:
    for key in (kind, source_id, *ids):
        found = fetchers.get(key)
        if found is not None and found is not default_live_fetcher:
            return found
    return fetchers.get(kind)


def _enabled_ids() -> set[str]:
    try:
        sources = load_registry().get("sources") or []
    except Exception:
        return set()
    return {
        str(src["id"])
        for src in sources
        if isinstance(src, dict) and src.get("enabled") is True and src.get("id")
    }


def _fold_rss(parts: list[SourceReceipt]) -> SourceReceipt:
    """One rss receipt after each live feed ran in its own timeout.

    A failed feed does not discard items from the feeds that succeeded.
    """
    items: list[dict] = []
    errors: list[str] = []
    elapsed = 0.0
    any_ok = False
    all_unmodified = bool(parts)
    for part in parts:
        elapsed += float(part.elapsed_ms or 0.0)
        if part.status != "ok":
            all_unmodified = False
            if part.error:
                errors.append(str(part.error))
            continue
        any_ok = True
        if part.items:
            all_unmodified = False
            items.extend(item for item in part.items if isinstance(item, dict))
        elif not part.not_modified:
            all_unmodified = False
    if any_ok or not errors:
        return SourceReceipt(
            source="rss",
            status="ok",
            items=items,
            elapsed_ms=round(elapsed, 2),
            error=None,
            not_modified=bool(items) is False and all_unmodified and any_ok,
        )
    return SourceReceipt(
        source="rss",
        status="degraded",
        items=[],
        elapsed_ms=round(elapsed, 2),
        error="; ".join(errors),
    )


def _run_bounded(source: str, fn: Callable[[], SourceReceipt], timeout: float) -> SourceReceipt:
    """Run one collector on a daemon thread so a slow source cannot hold the pool past its own timeout."""
    box: dict[str, Any] = {}

    def _target() -> None:
        try:
            box["receipt"] = fn()
        except Exception as exc:
            box["error"] = exc

    worker = threading.Thread(target=_target, name=f"mangroo-collect-{source}", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        return SourceReceipt(
            source=source,
            status="degraded",
            items=[],
            elapsed_ms=round(timeout * 1000.0, 2),
            error=f"TimeoutError: {source} exceeded {timeout}s",
        )
    if "error" in box:
        exc = box["error"]
        return SourceReceipt(
            source=source,
            status="degraded",
            items=[],
            error=f"{type(exc).__name__}: {exc}",
        )
    receipt = box.get("receipt")
    if isinstance(receipt, SourceReceipt):
        return receipt
    return SourceReceipt(source=source, status="degraded", items=[], error="collector returned no receipt")


def _timestamp(now: str | None, clock: Callable[[], str] | None) -> str:
    if clock is not None:
        stamped = clock()
        if not isinstance(stamped, str) or not stamped.strip():
            raise ValueError("clock must return an ISO-8601 timestamp")
        return stamped
    if now:
        return now
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _plan_extras() -> list[dict[str, Any]]:
    """One job per adapter kind. Registry ids share that single call."""
    grouped: dict[str, list[str]] = {kind: [] for kind in _EXTRA_KIND_ORDER}
    cadence: dict[str, int] = {}
    try:
        sources = load_registry().get("sources") or []
    except Exception:
        sources = []
    wikidata_cadence = DAILY_CADENCE_SEC
    for src in sources:
        if not isinstance(src, dict) or src.get("enabled") is not True:
            continue
        source_id = str(src.get("id") or "")
        if source_id == "wikidata":
            wikidata_cadence = int(CADENCE_SEC.get(src.get("cadence"), DAILY_CADENCE_SEC))
        kind = adapter_kind(src)
        if kind not in grouped or source_id == "wikidata":
            continue
        grouped[kind].append(source_id)
        cadence.setdefault(kind, int(CADENCE_SEC.get(src.get("cadence"), HOURLY_CADENCE_SEC)))
    if not grouped["html_diff"]:
        grouped["html_diff"].append("html_diff")
    cadence.setdefault("html_diff", DAILY_CADENCE_SEC)
    plans: list[dict[str, Any]] = []
    for kind in _EXTRA_KIND_ORDER:
        registry_ids = grouped.get(kind) or []
        if not registry_ids:
            continue
        ids = list(registry_ids)
        if kind not in ids:
            ids.append(kind)
        plans.append(
            {
                "kind": kind,
                "source_id": registry_ids[0] if registry_ids else kind,
                "ids": ids,
                "cadence": cadence.get(kind, HOURLY_CADENCE_SEC),
            }
        )
    if "wikidata" in _enabled_ids():
        plans.append(
            {
                "kind": "wikidata",
                "source_id": "wikidata",
                "ids": ["wikidata"],
                "cadence": wikidata_cadence,
            }
        )
    return plans


def _health_blocks(
    health: SourceHealth,
    source_ids: list[str],
    *,
    now_iso: str,
    cadence_sec: int,
) -> bool:
    """Skip a cooled source. Ask is_available, but do not open a probe we will not use."""
    ordered: list[str] = []
    deferred: list[str] = []
    seen: set[str] = set()
    for source_id in source_ids:
        if not source_id or source_id in seen:
            continue
        seen.add(source_id)
        row = health.get(source_id)
        if row and row.get("cooldown_started") and not int(row.get("probe_open") or 0):
            deferred.append(source_id)
        else:
            ordered.append(source_id)
    for source_id in ordered + deferred:
        if not health.is_available(source_id, now_iso=now_iso, cadence_sec=cadence_sec):
            return True
    return False


def _coerce_receipt(kind: str, result: Any) -> SourceReceipt:
    if isinstance(result, SourceReceipt):
        return result
    if isinstance(result, list):
        return SourceReceipt(source=kind, status="ok", items=list(result), error=None)
    if isinstance(result, dict):
        items = result.get("items")
        if isinstance(items, list):
            status = str(result.get("status") or "ok")
            return SourceReceipt(source=kind, status=status, items=list(items), error=result.get("error"))
        if result.get("doc_id"):
            return SourceReceipt(source=kind, status="ok", items=[result], error=None)
    return SourceReceipt(source=kind, status="degraded", items=[], error="adapter returned no documents")


def _feed_callable(module: Any, name: str) -> Callable[..., Any] | None:
    for candidate in (name, "collect_" + name):
        fn = getattr(module, candidate, None)
        if callable(fn):
            return fn
    return None


def _call_feed(
    fn: Callable[..., Any],
    *,
    offline: bool,
    fetcher: Callable[..., bytes] | None,
    timeout: float,
) -> Any:
    try:
        return fn(offline=offline, fetcher=fetcher, timeout=timeout)
    except TypeError:
        return fn(offline=offline, fetcher=fetcher)


def _adapter_runner(
    kind: str,
    *,
    offline: bool,
    fetcher: Callable[..., bytes] | None,
    timeout: float,
) -> Callable[[], SourceReceipt]:
    if kind == "gdelt":
        from mangroo.collectors.gdelt import collect_gdelt

        def _run_gdelt() -> SourceReceipt:
            try:
                result = collect_gdelt(
                    offline=offline,
                    query="sourcelang:korean",
                    fixture_bytes=None,
                    fetcher=fetcher,
                    timeout=timeout,
                )
            except TypeError:
                result = collect_gdelt(
                    offline=offline,
                    query="sourcelang:korean",
                    fixture_bytes=None,
                    fetcher=fetcher,
                )
            return _coerce_receipt(kind, result)

        return _run_gdelt

    if kind in ("guardian", "frontier", "hn_algolia"):
        import mangroo.collectors.frontier_feeds as frontier_feeds

        fn = _feed_callable(frontier_feeds, "geeknews" if kind == "frontier" else kind)
        if fn is None:
            raise AttributeError(kind)

        def _run_frontier() -> SourceReceipt:
            if kind == "hn_algolia":
                result = fn(offline=offline, fetcher=fetcher, timeout=timeout, query="open source AI")
            else:
                result = _call_feed(fn, offline=offline, fetcher=fetcher, timeout=timeout)
            receipt = _coerce_receipt(kind, result)
            receipt.source = kind
            if kind == "hn_algolia":
                for doc in receipt.items:
                    doc["source"] = "rss"
                    doc["meta"]["feed_source"] = kind
            return receipt

        return _run_frontier

    if kind == "html_diff":
        from mangroo.collectors.html_diff import watch_pages

        def _run_html() -> SourceReceipt:
            if offline and fetcher is None:
                # Offline first-snapshot baseline produces no diff and avoids worker-thread sqlite3.connect.
                return SourceReceipt(source=kind, status="ok", items=[], error=None)
            import tempfile

            page = "https://www.korea.kr/news/offline-diff"
            with tempfile.TemporaryDirectory() as tmp:
                kwargs: dict[str, Any] = {
                    "store_path": Path(tmp) / "diff.sqlite3",
                    "fetcher": fetcher,
                }
                if offline:
                    kwargs["offline_html"] = {page: "<body><p>그대로</p></body>"}
                events = watch_pages([page], **kwargs)
            return _coerce_receipt(kind, events)

        return _run_html

    if kind == "wiki":
        from mangroo.collectors.wiki import wiki_summary

        def _run_wiki() -> SourceReceipt:
            summary = wiki_summary("대한민국", offline=offline, fetcher=fetcher, timeout=timeout)
            if not isinstance(summary, dict):
                return _coerce_receipt(kind, summary)
            from mangroo.collectors.rss import canonical_index_doc

            url = str(summary.get("url") or "https://ko.wikipedia.org/wiki/대한민국")
            title = str(summary.get("title") or "대한민국")
            text = str(summary.get("extract") or summary.get("description") or title)
            doc = canonical_index_doc(
                source="wiki",
                title=title,
                link=url,
                summary=text,
                external_id=url,
                published_at="2026-12-20T00:00:00Z" if offline else _timestamp(None, None),
                feed_label="wiki_rest",
                seq=1,
            )
            return SourceReceipt(source=kind, status="ok", items=[attach_source_meta(doc, "wiki_rest")], error=None)

        return _run_wiki

    if kind == "wikidata":
        from mangroo.collectors.rss import canonical_index_doc
        from mangroo.collectors.wiki import wikidata_aliases

        # Q884 is 대한민국. The collector builds the wbgetentities URL; the registry id is not a URL.
        entity_id = "Q884"

        def _run_wikidata() -> SourceReceipt:
            aliases = wikidata_aliases(entity_id, offline=offline, fetcher=fetcher, timeout=timeout)
            names = [str(name).strip() for name in aliases if str(name).strip()] if isinstance(aliases, list) else []
            if not names:
                return SourceReceipt(source=kind, status="ok", items=[], error=None)
            doc = canonical_index_doc(
                source="wiki",
                title="대한민국",
                link=f"https://www.wikidata.org/wiki/{entity_id}",
                summary=", ".join(names),
                external_id=entity_id,
                published_at="2026-12-20T00:00:00Z" if offline else _timestamp(None, None),
                feed_label="wikidata",
                seq=1,
            )
            return SourceReceipt(source=kind, status="ok", items=[attach_source_meta(doc, "wikidata")], error=None)

        return _run_wikidata

    raise ImportError(f"unknown adapter {kind}")


def _record(health: SourceHealth | None, source_id: str, receipt: SourceReceipt, now_iso: str) -> None:
    if health is None:
        return
    health.record_result(
        source_id,
        ok=receipt.status == "ok",
        latency_ms=float(receipt.elapsed_ms or 0),
        valid_yield=1.0 if receipt.items else 0.0,
        now=now_iso,
    )


def _record_health_in_conn(conn: Any, receipts: list[SourceReceipt], now_iso: str) -> None:
    """Update source_health inside the caller-owned BEGIN IMMEDIATE transaction."""
    for receipt in receipts:
        source_id = str(receipt.source or "").strip()
        if not source_id:
            continue
        row = conn.execute(
            "SELECT * FROM source_health WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        n_ok = int(row["n_ok"]) if row is not None else 0
        n_fail = int(row["n_fail"]) if row is not None else 0
        consecutive = int(row["consecutive_failures"]) if row is not None else 0
        avg_latency = float(row["avg_latency_ms"]) if row is not None else 0.0
        probe_open = int(row["probe_open"]) if row is not None else 0
        cooldown_started = row["cooldown_started"] if row is not None else None
        last_ok_at = row["last_ok_at"] if row is not None else None
        latency_ms = float(receipt.elapsed_ms or 0.0)
        yield_ratio = 1.0 if receipt.items else 0.0
        if receipt.status == "ok":
            avg_latency = latency_ms if n_ok == 0 else (0.8 * avg_latency + 0.2 * latency_ms)
            n_ok += 1
            consecutive = 0
            last_ok_at = now_iso
            cooldown_started = None
            probe_open = 0
        else:
            n_fail += 1
            consecutive += 1
            if probe_open:
                cooldown_started = now_iso
                probe_open = 0
            elif consecutive >= 3 and cooldown_started is None:
                cooldown_started = now_iso
        trust = (1 + n_ok) / (2 + n_ok + n_fail)
        conn.execute(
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
        if source_id == "dart":
            columns = {row[1] for row in conn.execute("PRAGMA table_info(source_health)")}
            for field in ("dart_status", "dart_message"):
                if field not in columns:
                    conn.execute(f"ALTER TABLE source_health ADD COLUMN {field} TEXT")
            conn.execute(
                "UPDATE source_health SET dart_status = ?, dart_message = ? WHERE source_id = 'dart'",
                (receipt.dart_status, receipt.dart_message),
            )


def collect_sources(
    *,
    offline: bool,
    fixtures_dir: Path,
    timeout: float = FETCH_TIMEOUT_SEC,
    fetchers: dict[str, Callable[..., bytes]] | None = None,
    feed_urls: list[str] | None = None,
    health_db_path: str | Path | None = None,
    now: str | None = None,
    clock: Callable[[], str] | None = None,
    extended: bool = False,
) -> list[SourceReceipt]:
    """Fetch primary and optional extended sources concurrently in one bounded pool.

    Results are returned in deterministic plan order regardless of thread completion order.
    All SQLite health checks and writes happen strictly on the calling thread.
    """
    fetchers = _with_live_fetchers(fetchers, offline=offline)
    timeout = min(timeout, FETCH_TIMEOUT_SEC)
    if not offline and not feed_urls:
        feed_urls = enabled_rss_feed_urls()
    rss_fetcher = fetchers.get("rss")
    live_rss_urls = list(feed_urls or [])
    split_live_rss = (not offline) and rss_fetcher is default_live_fetcher and bool(live_rss_urls)
    core_jobs: dict[str, Callable[[], SourceReceipt]] = {
        "dart": lambda: collect_dart(
            offline=offline,
            fixture_path=fixtures_dir / "dart_out_of_order.json",
            fetcher=fetchers.get("dart"),
            timeout=timeout,
        ),
        "koneps": lambda: collect_koneps(
            offline=offline,
            fixture_path=fixtures_dir / "koneps_3stage.json",
            fetcher=fetchers.get("koneps"),
            timeout=timeout,
        ),
    }
    rss_job_keys: list[str] = []
    if split_live_rss:
        for index, url in enumerate(live_rss_urls):
            key = f"rss#{index}"
            rss_job_keys.append(key)
            core_jobs[key] = lambda url=url: collect_rss(
                offline=False,
                feed_urls=[url],
                fetcher=None,
                timeout=timeout,
                hydrate_articles=False,
            )
    else:
        core_jobs["rss"] = lambda: collect_rss(
            offline=offline,
            fixture_path=fixtures_dir / "rss_rehash.xml",
            fetcher=rss_fetcher,
            feed_urls=feed_urls,
            timeout=timeout,
            hydrate_articles=not offline and rss_fetcher is not None and rss_fetcher is not default_live_fetcher,
        )

    extra_plans: list[dict[str, Any]] = _plan_extras() if extended else []
    health: SourceHealth | None = SourceHealth(health_db_path) if (extended and health_db_path is not None) else None
    try:
        now_iso = _timestamp(now, clock) if health is not None else ""
        preset: dict[str, SourceReceipt | None] = {}
        extra_jobs: dict[str, tuple[str, Callable[[], SourceReceipt]]] = {}
        extra_order: list[str] = []

        for plan in extra_plans:
            kind = str(plan["kind"])
            source_id = str(plan["source_id"])
            if not offline and kind == "html_diff" and "html_diff" not in _enabled_ids():
                continue
            extra_order.append(kind)
            if health is not None and _health_blocks(
                health,
                list(plan["ids"]),
                now_iso=now_iso,
                cadence_sec=int(plan["cadence"]),
            ):
                preset[kind] = SourceReceipt(source=kind, status="degraded", items=[], error="cooldown")
                continue
            fetcher = _resolve_fetcher(fetchers, kind, source_id, list(plan["ids"]))
            if not offline and fetcher is None:
                preset[kind] = SourceReceipt(source=kind, status="degraded", items=[], error="no fetcher")
                continue
            try:
                # Adapters already call fetch_url: nesting the gate would acquire a host slot twice.
                runner = _adapter_runner(kind, offline=offline,
                                         fetcher=None if fetcher is default_live_fetcher else fetcher, timeout=timeout)
            except (ImportError, ModuleNotFoundError, AttributeError):
                preset[kind] = None
            except Exception as exc:
                rec = SourceReceipt(
                    source=kind,
                    status="degraded",
                    items=[],
                    error=f"{type(exc).__name__}: {exc}",
                )
                preset[kind] = rec
                _record(health, source_id, rec, now_iso)
            else:
                extra_jobs[kind] = (source_id, runner)

        receipts: dict[str, SourceReceipt] = {}
        with ThreadPoolExecutor(max_workers=COLLECT_WORKERS) as pool:
            futures: dict[str, Any] = {
                name: pool.submit(_run_bounded, name, fn, timeout)
                for name, fn in core_jobs.items()
            }
            for kind, (_source_id, runner) in extra_jobs.items():
                futures[kind] = pool.submit(_run_bounded, kind, runner, timeout)
            for key, fut in futures.items():
                receipts[key] = fut.result()

        ordered = [receipts["dart"], receipts["koneps"]]
        if rss_job_keys:
            rss = _fold_rss([receipts[key] for key in rss_job_keys])
            ordered.append(rss)
            registered = {src["url"]: src["id"] for src in load_registry()["sources"] if src["enabled"]}
            rss.metrics["feeds"] = [
                {"source": part.metrics.get("source_id") or registered[url],
                 "status": "not_modified" if part.not_modified else part.status,
                 "count": len(part.items), "elapsed_ms": part.elapsed_ms,
                 "fetch_count": int(part.metrics.get("fetch_count") or 0)}
                for url, key in zip(live_rss_urls, rss_job_keys) if url in registered
                for part in (receipts[key],)
            ]
            rss.metrics["fetch_counts"] = {row["source"]: row["fetch_count"] for row in rss.metrics["feeds"]}
            rss.metrics["fetch_count"] = sum(rss.metrics["fetch_counts"].values())
            for url, key in zip(live_rss_urls, rss_job_keys):
                if receipts[key].status != "ok" and url in registered:
                    ordered.append(SourceReceipt(source=registered[url], status="degraded", items=[],
                                                 error=receipts[key].error, elapsed_ms=receipts[key].elapsed_ms))
        else:
            ordered.append(receipts["rss"])
        for kind in extra_order:
            if kind in extra_jobs:
                source_id = extra_jobs[kind][0]
                rec = receipts[kind]
                _record(health, source_id, rec, now_iso)
                ordered.append(rec)
            elif preset.get(kind) is not None:
                ordered.append(preset[kind])  # type: ignore[arg-type]
        return ordered
    finally:
        if health is not None:
            health.close()


def _ingestible(doc: Any) -> bool:
    if not isinstance(doc, dict):
        return False
    required = ("doc_id", "event_id", "event_seq", "title", "url", "published_at")
    return all(doc.get(key) not in (None, "") for key in required)


def _ledger_file(service: Any) -> Path | None:
    ledger = getattr(service, "ledger", None)
    if ledger is None:
        return None
    raw = getattr(ledger, "db_path", None)
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text == ":memory:" or "mode=memory" in text:
        return None
    return Path(text)


def _index_chunks(service: Any, writes: list) -> None:
    """Index kept documents after the ledger commit. A failure here must not roll the ledger back."""
    if not writes:
        return
    db_path = _ledger_file(service)
    if db_path is None:
        return
    from mangroo.storage.vector_store import HybridChunkStore

    store = HybridChunkStore(str(db_path.parent / "chunks.sqlite3"))
    try:
        for text, meta, parsed in writes:
            store.index_document(meta["doc_id"], text, meta=meta, parsed=parsed)
    finally:
        store.close()


def commit_receipts(
    service: Any,
    receipts: list[SourceReceipt],
    *,
    offline: bool | None = None,
    record_health: bool = False,
    now_iso: str | None = None,
) -> tuple[int, int]:
    """Write every successful document (and optional source_health) on the calling thread in one BEGIN IMMEDIATE tx."""
    from mangroo.collectors.registry import _CREATE_HEALTH

    pending: list[dict] = []
    tiers = {s["id"]: s["authority_tier"] for s in load_registry()["sources"] if s["enabled"]}
    for position, receipt in enumerate(receipts):
        if receipt.status != "ok":
            continue
        receipt.metrics.update(domain_counts=Counter(), geo_counts=Counter(), accepted=0)
        for doc in receipt.items:
            if isinstance(doc, dict) and "event_id" in doc:
                for field in ("url", "doc_id"):
                    if not str(doc.get(field) or "").strip():
                        raise ChunkProvenanceError(f"Missing {field}")
                for fields in (doc, doc.get("meta") or {}):
                    if "authority_tier" in fields and fields["authority_tier"] not in ("T1", "T2", "T3", "T4"):
                        raise ChunkProvenanceError("Invalid authority_tier")
            if not _ingestible(doc):
                continue
            source = doc.get("source")
            source_id = (doc.get("meta") or {}).get("source_id") or {
                "gdelt": "gdelt_doc", "guardian": "guardian_world", "dart": "dart_filings",
                "koneps": "koneps_bid", "wiki": "wiki_rest"}.get(source, source)
            if source_id in tiers and "authority_tier" not in doc and "authority_tier" not in (doc.get("meta") or {}):
                doc = {**doc, "authority_tier": tiers[source_id]}
            if not doc.get("raw_text") and doc.get("body_text"):
                doc = {**doc, "raw_text": doc["body_text"]}
            pending.append({**doc, "_receipt_position": position})
    docs = screen_batch(pending)
    for doc in docs:
        metrics = receipts[doc.pop("_receipt_position")].metrics
        metrics["accepted"] += 1
        for axis in ("domain", "geo"):
            metrics[axis + "_counts"].update(doc["meta"]["facets"][axis])
    indexed = {}
    ingested = 0
    merged_count = 0
    stamped = now_iso or _timestamp(None, None)
    with service.ledger.write_lock:
        # ClaimStore is built on the service, once, before this transaction.
        claim_store = service.claim_store
        if record_health:
            service.ledger.conn.execute(_CREATE_HEALTH)
        service.ledger.conn.execute("BEGIN IMMEDIATE")
        try:
            if record_health:
                _record_health_in_conn(service.ledger.conn, receipts, stamped)
                service.memory.record_failures(receipts, stamped)
            for doc in docs:
                if offline is not None:
                    doc["meta"]["collection_mode"] = "fixture" if offline else "live"
                result = service.merger.merge_and_ingest(doc, in_transaction=True)
                claim_store.index_document(doc, result["event_id"])
                ingested += 1
                if result["merged"]:
                    merged_count += 1
            db = service.ledger.conn
            if docs:
                claim_store.precompute_hops()
                db.executemany("INSERT OR IGNORE INTO pending_chunk_index VALUES (?)",
                               ((doc["doc_id"],) for doc in docs))
            pending_ids = [row[0] for row in db.execute("SELECT doc_id FROM pending_chunk_index")]
            if pending_ids:
                from mangroo.storage.vector_store import prepare_document
                indexed = service.views.rebuild()
                writes = []
                for key in pending_ids:
                    if key in indexed:
                        text, meta = indexed[key]
                        writes.append((text, meta, prepare_document(key, text, meta=meta)))
            service.ledger.conn.execute("COMMIT")
        except Exception:
            service.ledger.conn.execute("ROLLBACK")
            raise
        if pending_ids:
            try:
                _index_chunks(service, writes)
            except Exception as exc:
                logging.getLogger(__name__).warning("Chunk indexing pending: %s (%d documents)",
                                                    type(exc).__name__, len(pending_ids))
            else:
                db.execute("DELETE FROM pending_chunk_index")
    return ingested, merged_count
