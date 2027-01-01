"""Human-editable reader profile. Markdown import is one-way and never overwrites the file."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from mangroo.collectors.registry import load_taxonomy
from mangroo.models import FRAMING_AXES, TIME_HORIZONS
from mangroo.storage.ledger import utc_now_iso

GOAL_LENSES = ("semi_sales", "battery_job", "risk_auditor", "bio_research")
MOODS = ("paper", "cool", "linen", "noir")
SIGNAL_MODES = ("calm", "balanced", "alert")
COGNITIVE_STYLES = ("analytic", "narrative", "scan")
READ_SCOPES = ("all", "read_only", "frontier")
_LIST_FIELDS = ("preferred_domains", "preferred_desks", "preferred_geos", "watch_entities")
_FIELDS = (
    "goal_lens",
    *_LIST_FIELDS,
    "time_horizon",
    "max_arousal_y",
    "signal_mode",
    "framing_focus",
    "decision_maker_only",
    "unfamiliarity_hop",
    "cognitive_style",
    "read_scope",
    "ephemeral_mode",
    "mood",
)

DEFAULT_PROFILE: dict[str, Any] = {
    "goal_lens": "semi_sales",
    "preferred_domains": [],
    "preferred_desks": [],
    "preferred_geos": [],
    "watch_entities": [],
    "time_horizon": "months",
    "max_arousal_y": 1.0,
    "signal_mode": "balanced",
    "framing_focus": "",
    "decision_maker_only": False,
    "unfamiliarity_hop": 0,
    "cognitive_style": "analytic",
    "read_scope": "all",
    "ephemeral_mode": False,
    "mood": "paper",
}

DEFAULT_MARKDOWN = """# 읽는 사람 프로필

이 파일을 직접 고칠 수 있습니다. 내용이 바뀌면 다음 읽기 때 한 번만 반영됩니다. 앱은 이 파일을 다시 쓰지 않습니다.

- goal_lens: semi_sales
- preferred_domains:
- preferred_desks:
- preferred_geos:
- watch_entities:
- time_horizon: months
- max_arousal_y: 1
- signal_mode: balanced
- framing_focus:
- decision_maker_only: false
- unfamiliarity_hop: 0
- cognitive_style: analytic
- read_scope: all
- ephemeral_mode: false
- mood: paper
"""


def _csv(value: Any) -> list[str]:
    if isinstance(value, list):
        items = value
    elif isinstance(value, str):
        items = value.split(",")
    else:
        return []
    found: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in found:
            found.append(text)
    return found


def _known_codes(value: Any, allowed: dict[str, Any], field: str) -> list[str]:
    codes = _csv(value)
    unknown = [code for code in codes if code not in allowed]
    if unknown:
        raise ValueError(f"{field} has unknown code: {unknown[0]}")
    return codes


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def validate_profile(fields: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    """Return a normalized profile. Unknown keys are rejected."""
    unknown = set(fields) - set(_FIELDS)
    if unknown:
        raise ValueError(f"Unknown profile field: {sorted(unknown)[0]}")
    base = dict(DEFAULT_PROFILE)
    if partial:
        base.update({key: fields[key] for key in _FIELDS if key in fields})
        incoming = {key: base[key] for key in _FIELDS}
    else:
        incoming = {key: fields.get(key, base[key]) for key in _FIELDS}
    goal = str(incoming["goal_lens"] or "").strip()
    if goal not in GOAL_LENSES:
        raise ValueError("goal_lens must be one of the four lenses")
    horizon = str(incoming["time_horizon"] or "").strip()
    if horizon not in TIME_HORIZONS:
        raise ValueError("time_horizon must be hours, months, or years")
    try:
        arousal = float(incoming["max_arousal_y"])
    except (TypeError, ValueError) as exc:
        raise ValueError("max_arousal_y must be between 0 and 1") from exc
    if arousal < 0 or arousal > 1:
        raise ValueError("max_arousal_y must be between 0 and 1")
    signal = str(incoming["signal_mode"] or "").strip()
    if signal not in SIGNAL_MODES:
        raise ValueError("invalid signal_mode")
    focus = str(incoming["framing_focus"] or "").strip()
    if focus and focus not in FRAMING_AXES:
        raise ValueError("invalid framing_focus")
    try:
        hop = int(incoming["unfamiliarity_hop"])
    except (TypeError, ValueError) as exc:
        raise ValueError("unfamiliarity_hop must be 0, 1, or 2") from exc
    if hop not in (0, 1, 2):
        raise ValueError("unfamiliarity_hop must be 0, 1, or 2")
    style = str(incoming["cognitive_style"] or "").strip()
    if style not in COGNITIVE_STYLES:
        raise ValueError("invalid cognitive_style")
    scope = str(incoming["read_scope"] or "").strip()
    if scope not in READ_SCOPES:
        raise ValueError("invalid read_scope")
    taxonomy = load_taxonomy()
    domains = _known_codes(incoming["preferred_domains"], taxonomy.get("domains") or {}, "preferred_domains")
    desks = _known_codes(incoming["preferred_desks"], taxonomy.get("desks") or {}, "preferred_desks")
    geos = _known_codes(incoming["preferred_geos"], taxonomy.get("geos") or {}, "preferred_geos")
    mood = str(incoming["mood"] or "").strip()
    if mood not in MOODS:
        raise ValueError("mood must be paper, cool, linen, or noir")
    return {
        "goal_lens": goal,
        "preferred_domains": domains,
        "preferred_desks": desks,
        "preferred_geos": geos,
        "watch_entities": _csv(incoming["watch_entities"]),
        "time_horizon": horizon,
        "max_arousal_y": arousal,
        "signal_mode": signal,
        "framing_focus": focus,
        "decision_maker_only": _bool(incoming["decision_maker_only"]),
        "unfamiliarity_hop": hop,
        "cognitive_style": style,
        "read_scope": scope,
        "ephemeral_mode": _bool(incoming["ephemeral_mode"]),
        "mood": mood,
    }


def parse_profile_markdown(text: str) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for line in text.splitlines():
        body = line.strip()
        if body.startswith("- "):
            body = body[2:]
        if ":" not in body:
            continue
        key, value = body.split(":", 1)
        key = key.strip()
        if key in _FIELDS:
            found[key] = value.strip()
    if not found:
        return dict(DEFAULT_PROFILE)
    return validate_profile(found, partial=True)


def compress_profile_300b(profile: dict[str, Any]) -> str:
    """Deterministic JSON at most 300 UTF-8 bytes."""
    data = validate_profile(profile, partial=True)
    watch = list(data["watch_entities"])
    desks = list(data["preferred_desks"])
    domains = list(data["preferred_domains"])
    geos = list(data["preferred_geos"])
    while True:
        data["watch_entities"] = watch
        data["preferred_desks"] = desks
        data["preferred_domains"] = domains
        data["preferred_geos"] = geos
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(raw.encode("utf-8")) <= 300:
            return raw
        if watch:
            watch = watch[:-1]
        elif desks:
            desks = desks[:-1]
        elif domains:
            domains = domains[:-1]
        elif geos:
            geos = geos[:-1]
        elif data["framing_focus"]:
            data["framing_focus"] = ""
        else:
            switches = ("cognitive_style", "max_arousal_y", "signal_mode", "unfamiliarity_hop")
            return json.dumps({key: data[key] for key in switches}, separators=(",", ":"))


class ReaderProfile:
    """SQLite profile beside a markdown file. Writes use BEGIN IMMEDIATE. The file is never rewritten."""

    def __init__(self, ledger: Any, *, markdown_path: str | Path) -> None:
        self.ledger = ledger
        self.conn = ledger.conn
        self.lock = ledger.write_lock
        self.markdown_path = Path(markdown_path)
        self._ensure_schema()
        self._ensure_markdown()

    def _ensure_schema(self) -> None:
        with self.lock:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS reader_profile (
                    field TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS profile_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS profile_ops (
                    op_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _ensure_markdown(self) -> None:
        """Create the default file only when it is absent. Never replace personal text."""
        if self.markdown_path.exists():
            return
        self.markdown_path.parent.mkdir(parents=True, exist_ok=True)
        self.markdown_path.write_text(DEFAULT_MARKDOWN, encoding="utf-8")

    def _meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM profile_meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def _set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            """
            INSERT INTO profile_meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )

    def _read_fields(self) -> dict[str, Any]:
        rows = self.conn.execute("SELECT field, value_json FROM reader_profile").fetchall()
        if not rows:
            return dict(DEFAULT_PROFILE)
        raw = {str(row["field"]): json.loads(row["value_json"]) for row in rows}
        return validate_profile(raw, partial=True)

    def _write_fields(self, fields: dict[str, Any]) -> None:
        clean = validate_profile(fields, partial=False)
        self.conn.execute("DELETE FROM reader_profile")
        self.conn.executemany(
            "INSERT INTO reader_profile (field, value_json) VALUES (?, ?)",
            [(key, json.dumps(clean[key], ensure_ascii=False)) for key in _FIELDS],
        )

    def _import_if_changed(self) -> None:
        if not self.markdown_path.is_file():
            return
        digest = hashlib.sha256(self.markdown_path.read_bytes()).hexdigest()
        if self._meta("md_sha256") == digest:
            return
        fields = parse_profile_markdown(self.markdown_path.read_text(encoding="utf-8"))
        self._write_fields(fields)
        self._set_meta("md_sha256", digest)

    def _begin(self) -> None:
        self.conn.execute("BEGIN IMMEDIATE")

    def get(self) -> dict[str, Any]:
        with self.lock:
            self._begin()
            try:
                self._import_if_changed()
                fields = self._read_fields()
                self.conn.execute("COMMIT")
                return fields
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def export(self) -> dict[str, Any]:
        return {"profile": self.get()}

    def _payload_hash(self, kind: str, payload: dict[str, Any]) -> str:
        raw = json.dumps({"kind": kind, "payload": payload}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _apply(self, kind: str, op_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(op_id, str) or not op_id.strip():
            raise ValueError("op_id is required")
        op_id = op_id.strip()
        digest = self._payload_hash(kind, payload)
        with self.lock:
            self._begin()
            try:
                self._import_if_changed()
                existing = self.conn.execute(
                    "SELECT kind, payload_sha256, result_json FROM profile_ops WHERE op_id = ?",
                    (op_id,),
                ).fetchone()
                if existing is not None:
                    if existing["kind"] != kind or existing["payload_sha256"] != digest:
                        raise ValueError(f"Conflicting reuse of op_id '{op_id}'")
                    result = json.loads(existing["result_json"])
                    result["idempotent_replay"] = True
                    self.conn.execute("COMMIT")
                    return result
                if kind == "reset":
                    self.conn.execute("DELETE FROM profile_ops")
                    if self.markdown_path.is_file():
                        stamped = hashlib.sha256(self.markdown_path.read_bytes()).hexdigest()
                        self._set_meta("md_sha256", stamped)
                    fields = dict(DEFAULT_PROFILE)
                else:
                    current = self._read_fields()
                    current.update(payload)
                    fields = validate_profile(current, partial=True)
                self._write_fields(fields)
                result = {
                    "status": "ok",
                    "op_id": op_id,
                    "idempotent_replay": False,
                    "profile": fields,
                    "compact": compress_profile_300b(fields),
                }
                self.conn.execute(
                    """
                    INSERT INTO profile_ops (op_id, kind, payload_sha256, result_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (op_id, kind, digest, json.dumps(result, ensure_ascii=False), utc_now_iso()),
                )
                self.conn.execute("COMMIT")
                return result
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def update(self, fields: dict[str, Any], *, op_id: str) -> dict[str, Any]:
        if not isinstance(fields, dict):
            raise ValueError("profile fields must be an object")
        return self._apply("update", op_id, fields)

    def reset(self, *, op_id: str) -> dict[str, Any]:
        return self._apply("reset", op_id, {})
