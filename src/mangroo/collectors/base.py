"""Shared SourceReceipt model and bounded graceful-degradation collector wrapper."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable


@dataclass(slots=True)
class SourceReceipt:
    """Per-source collection receipt guaranteeing graceful degradation on failure."""

    source: str
    status: str  # "ok" | "degraded"
    items: list[dict[str, Any]] = field(default_factory=list)
    elapsed_ms: float = 0.0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_with_receipt(source: str, fn: Callable[[], list[dict[str, Any]]]) -> SourceReceipt:
    """Execute a collector callable and degrade cleanly to a receipt on any error/timeout."""
    started = time.perf_counter()
    try:
        items = fn()
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return SourceReceipt(source=source, status="ok", items=items, elapsed_ms=elapsed_ms, error=None)
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return SourceReceipt(
            source=source,
            status="degraded",
            items=[],
            elapsed_ms=elapsed_ms,
            error=f"{type(exc).__name__}: {exc}",
        )
