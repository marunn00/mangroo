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


# FadeMem half-life buckets. λ = ln(2) / days, so strength is 0.5 at that age.
# Unannotated calls keep the historical ongoing/event lambdas.
HALF_LIFE_DAYS: dict[str, float] = {
    "hours": 0.5,
    "weeks": 14.0,
    "months": 30.0,
    "years": 365.0,
}


def decay_lambda(half_life: str) -> float:
    """Exponential decay constant whose half-life is the named bucket."""
    days = HALF_LIFE_DAYS[half_life]
    return math.log(2) / days


def compute_strength(
    age_days: float,
    *,
    kind: str = "ongoing",
    reinforcements: int = 0,
    half_life: str | None = None,
) -> float:
    """Compute FadeMem memory strength. Omit half_life to keep the old kind-based default."""
    if half_life and half_life in HALF_LIFE_DAYS:
        lam = decay_lambda(half_life)
    else:
        lam = DECAY_LAMBDA_ONGOING if kind == "ongoing" else DECAY_LAMBDA_EVENT
    base = math.exp(-lam * max(0.0, float(age_days)))
    boost = 1.0 + 0.15 * max(0, int(reinforcements))
    return round(min(1.0, base * boost), 4)


_PRIMARY_SOURCES = frozenset({"dart", "koneps", "hwpx", "law", "statute"})


def _stored_half_life(event: dict) -> str | None:
    meta = event.get("meta") if isinstance(event.get("meta"), dict) else {}
    extract = meta.get("extract") if isinstance(meta, dict) else None
    if not isinstance(extract, dict):
        return None
    life = extract.get("half_life")
    if life in HALF_LIFE_DAYS:
        return str(life)
    return None


def event_memory_strength(event: dict, age_days: float) -> float:
    """FadeMem strength for one event. Missing half_life keeps the old kind default."""
    kind = "event" if str(event.get("source") or "") in _PRIMARY_SOURCES else "ongoing"
    return compute_strength(age_days, kind=kind, half_life=_stored_half_life(event))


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
            shown_age = round(elapsed_days, 2)
            changed = ledger.set_event_status(
                event["event_id"],
                "shadow",
                meta_patch={
                    "shadowed_at": now_dt.isoformat().replace("+00:00", "Z"),
                    "idle_days": shown_age,
                    "memory_strength": event_memory_strength(event, shown_age),
                },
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
