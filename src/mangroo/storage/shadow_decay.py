"""FadeMem differential decay, 90-day shadow hibernation, and correction rehydration."""

from __future__ import annotations

import datetime as dt
import math

from mangroo.config import DECAY_LAMBDA_EVENT, DECAY_LAMBDA_ONGOING, SHADOW_IDLE_DAYS
from mangroo.storage.ledger import BiTemporalLedger, utc_now_iso


def _parse_iso(ts: str) -> dt.datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def compute_strength(age_days: float, *, kind: str = "ongoing", reinforcements: int = 0) -> float:
    """Compute FadeMem memory strength with faster decay for ongoing chatter than primary events."""
    lam = DECAY_LAMBDA_ONGOING if kind == "ongoing" else DECAY_LAMBDA_EVENT
    base = math.exp(-lam * max(0.0, float(age_days)))
    boost = 1.0 + 0.15 * max(0, int(reinforcements))
    return round(min(1.0, base * boost), 4)


def apply_shadow_hibernation(
    ledger: BiTemporalLedger,
    *,
    now_iso: str | None = None,
    idle_days: int = SHADOW_IDLE_DAYS,
) -> list[str]:
    """Move active events with no updates for >= idle_days into shadow hibernation."""
    now_dt = _parse_iso(now_iso or utc_now_iso())
    hibernated: list[str] = []
    for event in ledger.list_events(status="active", limit=500):
        last_dt = _parse_iso(event["valid_at"])
        elapsed_days = (now_dt - last_dt).total_seconds() / 86400.0
        if elapsed_days >= idle_days:
            changed = ledger.set_event_status(
                event["event_id"],
                "shadow",
                meta_patch={"shadowed_at": now_dt.isoformat().replace("+00:00", "Z"), "idle_days": round(elapsed_days, 2)},
            )
            if changed:
                hibernated.append(event["event_id"])
    return hibernated


def rehydrate_on_correction(ledger: BiTemporalLedger, event_id: str, *, now_iso: str | None = None) -> bool:
    """Wake a hibernated shadow event back to active when a correction arrives."""
    event = ledger.get_event(event_id)
    if not event or event["status"] != "shadow":
        return False
    ts = now_iso or utc_now_iso()
    return ledger.set_event_status(event_id, "active", meta_patch={"rehydrated_at": ts})
