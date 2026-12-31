#!/usr/bin/env python3
"""Write a public briefing snapshot. No secrets and no home paths."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService  # noqa: E402
from mangroo.config import DEFAULT_DB_PATH, SNAPSHOT_MAX_EVENTS  # noqa: E402
from mangroo.models import project_public_extract  # noqa: E402
from mangroo.storage.ledger import utc_now_iso  # noqa: E402

_PRIVATE_MARKS = ("/" + "Users/", "sk-", "ghp_", "github_pat_", "AKIA", "BEGIN PRIVATE")


def _public_extract(item: dict, text: str) -> dict:
    return project_public_extract(
        item.get("extract"),
        text,
        source=str(item.get("source") or ""),
        title=str(item.get("title") or ""),
    )


def _public_item(item: dict) -> dict:
    brief = item.get("brief") if isinstance(item.get("brief"), dict) else {}
    line = brief.get("brief") or ""
    return {
        "event_id": item.get("event_id"),
        "source": item.get("source"),
        "title": item.get("title"),
        "valid_at": item.get("valid_at"),
        "is_correction": bool(item.get("is_correction")),
        "brief": line,
        "extract": _public_extract(item, line),
    }


_DOSSIER_CORPS = ("00126380", "00413046")
_STANCE_LABELS = ("긍정·호재", "우려·반대", "중립·공시")


def _safe_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        return None


def _json_clean(value):
    try:
        text = json.dumps(value, ensure_ascii=False)
    except TypeError:
        return None
    for mark in _PRIVATE_MARKS:
        if mark in text:
            return None
    return value


def _as_dossier(raw):
    if not isinstance(raw, dict):
        return None
    if "dossier" in raw:
        if raw.get("status") != "ok" or not isinstance(raw.get("dossier"), dict):
            return None
        return _json_clean(raw["dossier"])
    if any(key in raw for key in ("corp_code", "name", "segments")):
        return _json_clean(raw)
    return None


def _stance_label(title: str, brief: str) -> str:
    text = f"{title} {brief}"
    if any(tok in text for tok in ("수출", "규제", "인증", "우려", "고시")):
        return "우려·반대"
    if any(tok in text for tok in ("증설", "기재정정", "체결", "낙찰", "상향")):
        return "긍정·호재"
    return "중립·공시"


def _stance_balance(items: list[dict]) -> dict:
    rows = []
    for item in items:
        title = str(item.get("title") or "")
        line = item.get("line") if isinstance(item.get("line"), str) else ""
        brief = item.get("brief") if isinstance(item.get("brief"), str) else line
        label = item.get("label") if item.get("label") in _STANCE_LABELS else _stance_label(title, brief)
        row = {
            "label": label,
            "event_id": item.get("event_id"),
            "title": title,
            "line": brief,
            "extract": _public_extract(item, f"{title}\n{brief}"),
        }
        premise = item.get("premise") if isinstance(item.get("premise"), str) else ""
        if label == "우려·반대":
            row["premise"] = premise or brief
        elif premise:
            row["premise"] = premise
        rows.append(row)
    counts = {label: sum(1 for row in rows if row["label"] == label) for label in _STANCE_LABELS}
    total = len(rows)
    ratios = {label: (round(counts[label] / total, 4) if total else 0.0) for label in _STANCE_LABELS}
    return {"counts": counts, "ratios": ratios, "items": rows}


def _api_balance(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("stance"), dict):
        return None
    stance = raw["stance"]
    counts = stance.get("counts")
    items = stance.get("items")
    if not isinstance(counts, dict) or not isinstance(items, list) or not items:
        return None
    if not any(label in counts for label in _STANCE_LABELS):
        return None
    return _json_clean(_stance_balance(items))


def _reading_view(raw: dict) -> dict | None:
    reading = raw.get("reading") if isinstance(raw.get("reading"), dict) else None
    if reading is None and any(key in raw for key in ("wiki", "youtube", "blog")):
        reading = raw
    if not isinstance(reading, dict):
        return None
    view: dict = {}
    for key in ("wiki", "youtube", "blog", "highlight"):
        if key in reading:
            view[key] = reading[key]
    reasons: list[str] = []
    if isinstance(reading.get("reasons"), list):
        reasons.extend(str(item) for item in reading["reasons"] if item)
    elif isinstance(reading.get("reason"), str) and reading["reason"]:
        reasons.append(reading["reason"])
    for key in ("wiki", "youtube", "blog"):
        block = reading.get(key)
        seq = block if isinstance(block, list) else [block] if isinstance(block, dict) else []
        for item in seq:
            if isinstance(item, dict) and item.get("reason"):
                reasons.append(str(item["reason"]))
    if reasons:
        view["reasons"] = reasons
    return view or None


def _extra_slices(service: MangrooService, public_items: list[dict]) -> tuple[list, dict, dict]:
    dossiers: list = []
    reading_out: dict = {}
    api_balance = None
    dossier_fn = getattr(service, "dossier", None)
    if callable(dossier_fn):
        for corp in _DOSSIER_CORPS:
            item = _as_dossier(_safe_call(dossier_fn, corp))
            if item is not None:
                dossiers.append(item)
    read_fn = getattr(service, "reading", None)
    if callable(read_fn):
        for item in public_items:
            event_id = str(item.get("event_id") or "")
            if not event_id:
                continue
            raw = _safe_call(read_fn, event_id, lens="semi_sales", depth="실무")
            if not isinstance(raw, dict):
                continue
            view = _reading_view(raw)
            if view is not None:
                clean = _json_clean(view)
                if clean is not None:
                    reading_out[event_id] = clean
            if api_balance is None:
                candidate = _api_balance(raw)
                if candidate and len(candidate.get("items") or []) >= max(1, len(public_items)):
                    api_balance = candidate
    stances = api_balance or _stance_balance(public_items)
    return dossiers, stances, reading_out


def build_snapshot(service: MangrooService, *, max_events: int = SNAPSHOT_MAX_EVENTS) -> dict:
    events = service.ledger.list_events(limit=max_events)
    timelines = []
    traces = {}
    for event in events:
        history = service.ledger.get_event_history(str(event["event_id"]))
        timelines.append(
            {
                "event_id": event["event_id"],
                "source": event["source"],
                "title": event["title"],
                "valid_at": event["valid_at"],
                "ingested_at": event["ingested_at"],
                "event_seq": event["latest_seq"],
                "revisions": [
                    {
                        "event_seq": row["event_seq"],
                        "valid_at": row["valid_at"],
                        "invalid_at": row["invalid_at"],
                        "ingested_at": row["ingested_at"],
                        "superseded_by": row["superseded_by"],
                        "is_correction": row["is_correction"],
                        "summary": row["summary"],
                    }
                    for row in history
                ],
            }
        )
        trace = service.trace_event(str(event["event_id"]))
        if trace:
            traces[str(event["event_id"])] = trace
    limit = min(10, max_events)
    briefing = service.briefing(lens_id="semi_sales", limit=limit, live_llm=False) if events else {"items": []}
    public_items = [_public_item(item) for item in briefing.get("items") or []]
    dossiers, stances, reading = _extra_slices(service, public_items)
    return {
        "generated_at": utc_now_iso(),
        "event_count": len(events),
        "briefing": {"items": public_items},
        "events": timelines,
        "traces": traces,
        "eval": {"status": "미실행"},
        "dossiers": dossiers,
        "stances": stances,
        "reading": reading,
    }


def assert_public(text: str) -> None:
    for mark in _PRIVATE_MARKS:
        if mark in text:
            raise RuntimeError("snapshot contains a private marker")


def write_snapshot(payload: dict, dest: Path) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    assert_public(text)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, dest)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export a public live_snapshot.json from the ledger")
    ap.add_argument("--db", default=str(DEFAULT_DB_PATH))
    ap.add_argument("--out", default=str(APP_ROOT / "assets" / "live_snapshot.json"))
    args = ap.parse_args(argv)
    service = MangrooService(db_path=Path(args.db))
    try:
        payload = build_snapshot(service)
        dest = Path(args.out)
        write_snapshot(payload, dest)
    finally:
        service.close()
    print(f"snapshot events={payload['event_count']} -> {dest.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
