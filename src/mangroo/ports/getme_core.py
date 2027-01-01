"""Local getme-lens ports using the same reader state as the briefing."""

from __future__ import annotations

from mangroo.ports.getme_factcheck import check, map_verdict
from mangroo.ports.getme_research import card, counter_query, research, safe_url, wiki
from mangroo.ports.getme_text import trim, words
from mangroo.storage.reader_profile import ReaderProfile, compress_profile_300b

def profile(store: ReaderProfile, fields: dict | None = None, *, op_id: str = "") -> dict:
    if fields is not None:
        return store.update(fields, op_id=op_id)
    current = store.get()
    return {"status": "ok", "profile": current, "compact": compress_profile_300b(current)}


__all__ = [
    "card",
    "check",
    "counter_query",
    "map_verdict",
    "profile",
    "research",
    "safe_url",
    "trim",
    "wiki",
    "words",
]
