"""Parallel primary-source collection with a single main-thread ledger commit."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt
from mangroo.collectors.dart import collect_dart
from mangroo.collectors.koneps import collect_koneps
from mangroo.collectors.rss import collect_rss
from mangroo.config import FETCH_TIMEOUT_SEC

# 3개 출처를 한 번에 돌리고 남은 1슬롯은 늦은 출처가 나머지를 줄 세우지 않게 비워 둔다.
COLLECT_WORKERS = 4
SOURCE_ORDER = ("dart", "koneps", "rss")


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


def collect_sources(
    *,
    offline: bool,
    fixtures_dir: Path,
    timeout: float = FETCH_TIMEOUT_SEC,
    fetchers: dict[str, Callable[..., bytes]] | None = None,
    feed_urls: list[str] | None = None,
) -> list[SourceReceipt]:
    """Fetch dart, koneps, and rss concurrently. Each source fails alone when it exceeds `timeout`."""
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
    return [receipts[name] for name in SOURCE_ORDER]


def commit_receipts(service: Any, receipts: list[SourceReceipt]) -> tuple[int, int]:
    """Write every successful document on the calling thread inside one BEGIN IMMEDIATE transaction."""
    ingested = 0
    merged_count = 0
    with service.ledger.write_lock:
        service.ledger.conn.execute("BEGIN IMMEDIATE")
        try:
            for receipt in receipts:
                if receipt.status != "ok":
                    continue
                for doc in receipt.items:
                    result = service.merger.merge_and_ingest(doc, in_transaction=True)
                    ingested += 1
                    if result["merged"]:
                        merged_count += 1
            service.ledger.conn.execute("COMMIT")
        except Exception:
            service.ledger.conn.execute("ROLLBACK")
            raise
    return ingested, merged_count
