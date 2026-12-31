"""Parallel primary-source collection with a single main-thread ledger commit."""

from __future__ import annotations

import datetime as dt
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
    load_registry,
)
from mangroo.collectors.rss import collect_rss
from mangroo.config import FETCH_TIMEOUT_SEC

# 3개 출처를 한 번에 돌리고 남은 1슬롯은 늦은 출처가 나머지를 줄 세우지 않게 비워 둔다.
COLLECT_WORKERS = 4
SOURCE_ORDER = ("dart", "koneps", "rss")
# One receipt per kind. koneps stays a single job even though the registry has three rows.
_EXTRA_KIND_ORDER = ("gdelt", "guardian", "frontier", "html_diff", "wiki")
_FRONTIER_FEEDS = ("geeknews", "openalex", "hn_algolia", "kagi_small_web")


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
    for src in sources:
        if not isinstance(src, dict):
            continue
        kind = adapter_kind(src)
        if kind not in grouped:
            continue
        grouped[kind].append(str(src["id"]))
        cadence.setdefault(kind, int(CADENCE_SEC.get(src.get("cadence"), HOURLY_CADENCE_SEC)))
    if not grouped["html_diff"]:
        grouped["html_diff"].append("html_diff")
    cadence.setdefault("html_diff", DAILY_CADENCE_SEC)
    plans: list[dict[str, Any]] = []
    for kind in _EXTRA_KIND_ORDER:
        registry_ids = grouped.get(kind) or []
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


def _items_of(result: Any) -> list[dict]:
    receipt = _coerce_receipt("frontier", result)
    if receipt.status != "ok":
        raise RuntimeError(receipt.error or "frontier adapter failed")
    return list(receipt.items)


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

    if kind == "guardian":
        import mangroo.collectors.frontier_feeds as frontier_feeds

        fn = _feed_callable(frontier_feeds, "guardian")
        if fn is None:
            raise AttributeError("guardian")

        def _run_guardian() -> SourceReceipt:
            return _coerce_receipt(kind, _call_feed(fn, offline=offline, fetcher=fetcher, timeout=timeout))

        return _run_guardian

    if kind == "frontier":
        import mangroo.collectors.frontier_feeds as frontier_feeds

        def _run_frontier() -> SourceReceipt:
            found = False
            items: list[dict] = []
            errors: list[str] = []
            for name in _FRONTIER_FEEDS:
                fn = _feed_callable(frontier_feeds, name)
                if fn is None:
                    continue
                found = True
                try:
                    items.extend(_items_of(_call_feed(fn, offline=offline, fetcher=fetcher, timeout=timeout)))
                except Exception as exc:
                    errors.append(f"{name}: {type(exc).__name__}: {exc}")
            if not found:
                raise ImportError("frontier adapters missing")
            if errors and not items:
                raise RuntimeError("; ".join(errors))
            return SourceReceipt(source=kind, status="ok", items=items, error=None)

        return _run_frontier

    if kind == "html_diff":
        from mangroo.collectors.html_diff import watch_pages

        def _run_html() -> SourceReceipt:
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
                published_at="2026-12-20T00:00:00Z",
                feed_label="wiki_rest",
                seq=1,
            )
            return SourceReceipt(source=kind, status="ok", items=[doc], error=None)

        return _run_wiki

    raise ImportError(f"unknown adapter {kind}")


def _run_extra(
    plan: dict[str, Any],
    *,
    offline: bool,
    fetchers: dict[str, Callable[..., bytes]],
    timeout: float,
    health: SourceHealth | None,
    now_iso: str,
) -> SourceReceipt | None:
    kind = str(plan["kind"])
    source_id = str(plan["source_id"])
    if health is not None and _health_blocks(
        health,
        list(plan["ids"]),
        now_iso=now_iso,
        cadence_sec=int(plan["cadence"]),
    ):
        return SourceReceipt(source=kind, status="degraded", items=[], error="cooldown")

    fetcher = fetchers.get(kind)
    if fetcher is None:
        fetcher = fetchers.get(source_id)
    # No fetcher and not offline: do not import or call, and do not open a socket.
    if not offline and fetcher is None:
        return SourceReceipt(source=kind, status="degraded", items=[], error="no fetcher")

    try:
        runner = _adapter_runner(kind, offline=offline, fetcher=fetcher, timeout=timeout)
    except (ImportError, ModuleNotFoundError, AttributeError):
        return None
    except Exception as exc:
        receipt = SourceReceipt(
            source=kind,
            status="degraded",
            items=[],
            error=f"{type(exc).__name__}: {exc}",
        )
        _record(health, source_id, receipt, now_iso)
        return receipt

    receipt = _run_bounded(kind, runner, timeout)
    _record(health, source_id, receipt, now_iso)
    return receipt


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
    """Fetch dart, koneps, and rss concurrently. Each source fails alone when it exceeds `timeout`.

    Extra adapters run only when extended=True, and then they are appended after those three.
    The default stays off so the public collect API still returns exactly the original three receipts.
    Offline uses the adapter's offline path.
    A live call with no fetcher returns a degraded empty receipt and does not touch the network.
    """
    fetchers = fetchers or {}
    jobs: dict[str, Callable[[], SourceReceipt]] = {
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
        "rss": lambda: collect_rss(
            offline=offline,
            fixture_path=fixtures_dir / "rss_rehash.xml",
            fetcher=fetchers.get("rss"),
            feed_urls=feed_urls,
            timeout=timeout,
        ),
    }
    receipts: dict[str, SourceReceipt] = {}
    with ThreadPoolExecutor(max_workers=COLLECT_WORKERS) as pool:
        futures = {
            name: pool.submit(_run_bounded, name, fn, timeout)
            for name, fn in jobs.items()
        }
        for name, fut in futures.items():
            receipts[name] = fut.result()
    ordered = [receipts[name] for name in SOURCE_ORDER]
    if not extended:
        return ordered

    health: SourceHealth | None = None
    if health_db_path is not None:
        health = SourceHealth(health_db_path)
    try:
        now_iso = _timestamp(now, clock) if health is not None else ""
        for plan in _plan_extras():
            extra = _run_extra(
                plan,
                offline=offline,
                fetchers=fetchers,
                timeout=timeout,
                health=health,
                now_iso=now_iso,
            )
            if extra is not None:
                ordered.append(extra)
    finally:
        if health is not None:
            health.close()
    return ordered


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


def _index_chunks(service: Any, docs: list[dict]) -> None:
    """Index kept documents after the ledger commit. A failure here must not roll the ledger back."""
    if not docs:
        return
    db_path = _ledger_file(service)
    if db_path is None:
        return
    from mangroo.storage.vector_store import HybridChunkStore

    store = HybridChunkStore(str(db_path.parent / "chunks.sqlite3"))
    try:
        for doc in docs:
            text = str(doc.get("raw_text") or doc.get("body_text") or doc.get("summary") or "")
            meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
            store.index_document(str(doc.get("doc_id") or ""), text, meta=meta)
    finally:
        store.close()


def commit_receipts(service: Any, receipts: list[SourceReceipt]) -> tuple[int, int]:
    """Write every successful document on the calling thread inside one BEGIN IMMEDIATE transaction."""
    pending: list[dict] = []
    for receipt in receipts:
        if receipt.status != "ok":
            continue
        pending.extend(doc for doc in receipt.items if _ingestible(doc))
    docs = screen_batch(pending)
    ingested = 0
    merged_count = 0
    with service.ledger.write_lock:
        service.ledger.conn.execute("BEGIN IMMEDIATE")
        try:
            for doc in docs:
                result = service.merger.merge_and_ingest(doc, in_transaction=True)
                ingested += 1
                if result["merged"]:
                    merged_count += 1
            service.ledger.conn.execute("COMMIT")
        except Exception:
            service.ledger.conn.execute("ROLLBACK")
            raise
    try:
        _index_chunks(service, docs)
    except Exception:
        return ingested, merged_count
    return ingested, merged_count
