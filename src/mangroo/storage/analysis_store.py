"""Local SQLite WAL cache for article analyses. Notes survive a repeat and a restart."""

from __future__ import annotations

import html
import json
import os
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Any

from mangroo.config import APP_ROOT
from mangroo.storage.ledger import parse_utc_iso, utc_now_iso


class AnalysisStore:
    """content_sha256 is the key. Markdown is replaced in the same directory."""

    def __init__(self, db_path: str | Path, memory_dir: str | Path) -> None:
        self.db_path = Path(db_path)
        self._env_path = APP_ROOT / ".env"
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            if str(self.db_path) != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("PRAGMA synchronous=NORMAL;")
            self.conn.execute("PRAGMA busy_timeout=5000;")
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS analyzed_articles (
                        content_sha256 TEXT PRIMARY KEY,
                        slug TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        notes_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def journal_mode(self) -> str:
        row = self.conn.execute("PRAGMA journal_mode;").fetchone()
        return str(row[0]).lower() if row else "unknown"

    def get(self, content_sha256: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT payload_json, notes_json, slug, created_at, updated_at FROM analyzed_articles WHERE content_sha256 = ?",
                (content_sha256,),
            ).fetchone()
        if row is None:
            return None
        return _merge(row["payload_json"], row["notes_json"], row["slug"], row["created_at"], row["updated_at"])

    def _env_mtime(self) -> float:
        return self._env_path.stat().st_mtime if self._env_path.is_file() and not self._env_path.is_symlink() else 0.0

    def _live_cache_hit(self, payload: dict[str, Any], fallback_ts: str) -> bool:
        status = payload.get("model_status")
        if status in ("http_401", "http_403", "no_key"):
            ts = str(payload.get("analyzed_at") or fallback_ts)
            return parse_utc_iso(ts).timestamp() > self._env_mtime()
        return status in ("ok", "private", "no_claims")

    def get_for_analysis(self, content_sha256: str, *, live: bool) -> dict[str, Any] | None:
        card = self.get(content_sha256)
        if card and live and not self._live_cache_hit(card, card["created_at"]):
            return None
        return card

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        sha = str(payload.get("content_sha256") or "")
        slug = str(payload.get("slug") or "")
        if not sha or not slug:
            raise ValueError("분석 키가 없습니다.")
        stored = {key: value for key, value in payload.items() if key not in ("cached", "status")}
        for claim in stored.get("claim_checks") or []:
            if isinstance(claim, dict):
                claim["hitl_note"] = ""
        notes = "{}"
        now = utc_now_iso()
        stored["analyzed_at"] = now
        created = now
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self.conn.execute(
                    "SELECT payload_json, notes_json, slug, created_at, updated_at FROM analyzed_articles WHERE content_sha256 = ?",
                    (sha,),
                ).fetchone()
                previous = json.loads(existing["payload_json"]) if existing is not None else {}
                same_card = (previous.get("numeric_triage_version") == stored.get("numeric_triage_version")
                             and previous.get("input", {}).get("url") == stored.get("input", {}).get("url"))
                if existing is not None and same_card and (
                    not stored.get("model_status") or self._live_cache_hit(previous, existing["created_at"])
                ):
                    self.conn.execute("COMMIT")
                    merged = _merge(
                        existing["payload_json"],
                        existing["notes_json"],
                        existing["slug"],
                        existing["created_at"],
                        existing["updated_at"],
                    )
                    merged["cached"] = True
                    return merged
                if existing is not None:
                    notes, slug, created = existing["notes_json"], existing["slug"], existing["created_at"]
                self.conn.execute(
                    """
                    INSERT INTO analyzed_articles (
                        content_sha256, slug, payload_json, notes_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(content_sha256) DO UPDATE SET
                        payload_json=excluded.payload_json, updated_at=excluded.updated_at
                    """,
                    (sha, slug, json.dumps(stored, ensure_ascii=False, sort_keys=True), notes, created, now),
                )
                _replace_markdown(self.memory_dir, slug, stored, json.loads(notes))
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
        stored = _merge(json.dumps(stored, ensure_ascii=False), notes, slug, created, now)
        stored["cached"] = False
        return stored

    def set_note(self, content_sha256: str, claim: str, note: str, *, undo: bool, clear: bool = False) -> dict[str, Any]:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                row = self.conn.execute(
                    "SELECT payload_json, notes_json, slug, created_at FROM analyzed_articles WHERE content_sha256 = ?",
                    (content_sha256,),
                ).fetchone()
                if row is None:
                    raise ValueError("저장된 분석이 없습니다.")
                payload = json.loads(row["payload_json"])
                known = [item.get("claim") for item in payload.get("claim_checks") or [] if isinstance(item, dict)]
                if claim not in known:
                    raise ValueError("주장을 찾지 못했습니다.")
                notes = json.loads(row["notes_json"] or "{}")
                if not isinstance(notes, dict):
                    notes = {}
                previous = notes.setdefault("\0previous", {})
                if clear:
                    notes.pop(claim, None)
                    previous.pop(claim, None)
                elif undo:
                    if claim in previous:
                        old = previous.pop(claim)
                        if old:
                            notes[claim] = old
                        else:
                            notes.pop(claim, None)
                    elif "\0previous" not in json.loads(row["notes_json"]):
                        notes.pop(claim, None)
                elif notes.get(claim) != note:
                    previous[claim] = notes.get(claim, "")
                    notes[claim] = note
                updated = utc_now_iso()
                self.conn.execute(
                    "UPDATE analyzed_articles SET notes_json = ?, updated_at = ? WHERE content_sha256 = ?",
                    (json.dumps(notes, ensure_ascii=False, sort_keys=True), updated, content_sha256),
                )
                _replace_markdown(self.memory_dir, row["slug"], payload, notes)
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
        merged = self.get(content_sha256)
        assert merged is not None
        return merged

    def list_public(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT payload_json, notes_json, slug, updated_at, content_sha256 FROM analyzed_articles ORDER BY updated_at, content_sha256"
            ).fetchall()
        items = []
        for row in rows:
            merged = _merge(row["payload_json"], row["notes_json"], row["slug"], "", row["updated_at"])
            items.append(
                {
                    "content_sha256": row["content_sha256"],
                    "slug": row["slug"],
                    "updated_at": row["updated_at"],
                    "claims": [
                        {
                            "claim": claim.get("claim") or "",
                            "verdict": claim.get("verdict") or "UNVERIFIABLE",
                            "hitl_note": claim.get("hitl_note") or "",
                        }
                        for claim in merged.get("claim_checks") or []
                        if isinstance(claim, dict)
                    ],
                }
            )
        return items


def _merge(payload_json: str, notes_json: str, slug: str, created_at: str, updated_at: str) -> dict[str, Any]:
    payload = json.loads(payload_json)
    notes = json.loads(notes_json or "{}")
    if not isinstance(notes, dict):
        notes = {}
    payload["slug"] = slug
    if created_at:
        payload["created_at"] = created_at
    if updated_at:
        payload["updated_at"] = updated_at
    for claim in payload.get("claim_checks") or []:
        if isinstance(claim, dict):
            claim["hitl_note"] = str(notes.get(claim.get("claim") or "") or "")
    return payload


def _replace_markdown(directory: Path, slug: str, payload: dict[str, Any], notes: dict[str, Any]) -> None:
    def plain(value: str) -> str:
        return html.escape(" ".join(value.split()), quote=False).replace("[", "&#91;").replace("]", "&#93;")

    path = directory / f"{slug}.md"
    lines = [f"# 분석 {slug}", "", f"- 해시: {payload.get('content_sha256') or ''}", ""]
    for claim in payload.get("claim_checks") or []:
        if not isinstance(claim, dict):
            continue
        text = str(claim.get("claim") or "")
        verdict = str(claim.get("verdict") or "UNVERIFIABLE")
        note = str(notes.get(text) or "")
        lines.append(f"- {verdict}: {plain(text)}")
        if note:
            lines.append(f"  - 메모: {plain(note)}")
    lines.append("")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as handle:
        tmp = Path(handle.name)
        handle.write("\n".join(lines))
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
