"""Shared SourceReceipt model and bounded graceful-degradation collector wrapper."""

from __future__ import annotations

import datetime as dt
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable


KOREA_TIME = dt.timezone(dt.timedelta(hours=9))


def official_today() -> dt.date:
    return dt.datetime.now(KOREA_TIME).date()


@dataclass(slots=True)
class SourceReceipt:
    """Per-source collection receipt guaranteeing graceful degradation on failure."""

    source: str
    status: str  # "ok" | "degraded"
    items: list[dict[str, Any]] = field(default_factory=list)
    elapsed_ms: float = 0.0
    error: str | None = None
    not_modified: bool = False
    metrics: dict[str, Any] = field(default_factory=dict)
    dart_status: str | None = None
    dart_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result.pop("not_modified")
        if self.dart_status is None and self.dart_message is None:
            result.pop("dart_status")
            result.pop("dart_message")
        if not self.metrics:
            result.pop("metrics")
        return result


def run_with_receipt(source: str, fn: Callable[[], list[dict[str, Any]] | None]) -> SourceReceipt:
    """Execute a collector callable and degrade cleanly to a receipt on any error/timeout."""
    started = time.perf_counter()
    try:
        items = fn()
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return SourceReceipt(
            source=source, status="ok", items=items or [], elapsed_ms=elapsed_ms, not_modified=items is None,
        )
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return SourceReceipt(
            source=source,
            status="degraded",
            items=[],
            elapsed_ms=elapsed_ms,
            error=f"{type(exc).__name__}: {exc}",
        )
