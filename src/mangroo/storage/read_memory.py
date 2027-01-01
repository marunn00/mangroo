"""Human-edited Markdown owns memory. SQLite is only a derived read model."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile

from mangroo.storage.claim_store import ClaimStore
from mangroo.collectors.registry import adapter_kind, load_registry
from mangroo.storage.ledger import utc_now_iso


def document_version(doc_id, title, body):
    return hashlib.sha256(json.dumps([doc_id, title, body], ensure_ascii=False).encode()).hexdigest()


class ReadMemory:
    names = {"my_manual.md": "내 설명서", "redlines.md": "레드라인 기억", "read_log.md": "읽은 경계"}

    def __init__(self, ledger, memory_dir, store=None):
        self.ledger = ledger
        self.db = ledger.conn
        self.db.create_function("document_version", 3, document_version, deterministic=True)
        self.store = store or ClaimStore(ledger)
        self.root = Path(memory_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        for name, label in self.names.items():
            path = self._path(name)
            if not path.exists():
                with path.open("x", encoding="utf-8") as f:
                    f.write(f"# {label}\n\n")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS read_boundary(
              event_id TEXT, read_at TEXT, exposure_kind TEXT, doc_id TEXT, claim_id TEXT,
              PRIMARY KEY(event_id,doc_id,claim_id));
            CREATE TABLE IF NOT EXISTS redline_rules(pattern TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS manual_entries(entry TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS failed_fetches(
              url TEXT NOT NULL,source_id TEXT NOT NULL,error TEXT NOT NULL,failed_at TEXT NOT NULL,attempts INTEGER NOT NULL);
        """)
        if "version" not in {r[1] for r in self.db.execute("PRAGMA table_info(read_boundary)")}:
            self.db.execute("ALTER TABLE read_boundary ADD COLUMN version TEXT")
        self._signature = None
        self.project()

    def _path(self, name):
        if name not in self.names or self.root.is_symlink() or (self.root / name).is_symlink():
            raise ValueError("Invalid memory file")
        return self.root / name

    def _lines(self, name):
        path = self._path(name)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), encoding="utf-8", newline="") as f:
            return f.readlines()

    @staticmethod
    def _entries(lines):
        for index, line in enumerate(lines):
            text = line.strip()
            if not text or text == "-" or text.startswith(("#", "<!--")):
                continue
            key = hashlib.sha256(f"{index}:{line}".encode()).hexdigest()
            yield index, key, text.removeprefix("- ").strip()

    def files(self):
        with self.ledger.write_lock:
            self.project()
            return {name: [{"entry_id": key, "text": text} for _, key, text in self._entries(self._lines(name))]
                    for name in self.names}

    def _replace(self, name, lines, original):
        path = self._path(name)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root, delete=False) as out:
            tmp = Path(out.name)
            try:
                out.writelines(lines)
                out.flush()
                os.fsync(out.fileno())
                out.close()
                if self._lines(name) != original:
                    raise ValueError("Memory was edited; reload before saving")
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
        self.project()

    def delete_entry(self, filename, entry_id):
        with self.ledger.write_lock:
            lines = self._lines(filename)
            for index, key, _ in self._entries(lines):
                if key == entry_id:
                    self._replace(filename, lines[:index] + lines[index + 1:], lines)
                    return
            raise ValueError("Entry no longer exists")

    def project(self):
        with self.ledger.write_lock:
            paths = [self._path(name).stat() for name in self.names]
            stamp = tuple((s.st_ino, s.st_mtime_ns, s.st_size) for s in paths)
            if stamp == self._signature:
                return
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                for name, table in (("my_manual.md", "manual_entries"), ("redlines.md", "redline_rules")):
                    self.db.execute(f"DELETE FROM {table}")
                    self.db.executemany(f"INSERT OR IGNORE INTO {table} VALUES(?)",
                                        [(text,) for _, _, text in self._entries(self._lines(name))])
                self.db.execute("DELETE FROM read_boundary")
                for _, _, text in self._entries(self._lines("read_log.md")):
                    try:
                        entry = json.loads(text)
                    except ValueError:
                        continue
                    if not isinstance(entry, dict):
                        continue
                    keys = ("event_id", "read_at", "exposure_kind", "doc_id", "claim_id", "version")
                    values = [entry.get(k, "") for k in keys]
                    if not all(isinstance(v, str) for v in values) or not all(values[:4]):
                        continue
                    if values[2] != ("claim" if values[4] else "event"):
                        continue
                    self.db.execute("INSERT OR REPLACE INTO read_boundary VALUES(?,?,?,?,?,?)", values)
            self._signature = stamp

    def mark_read(self, event_id, exposure_kind="event", claim_id=None):
        with self.ledger.write_lock:
            self.project()
            event = self.ledger.get_event(event_id)
            if not event or event["status"] != "active":
                raise ValueError("Unknown event")
            doc_id = event["doc_id"]
            version = document_version(doc_id, event["title"], event["body_text"])
            if claim_id and not self.db.execute(
                "SELECT 1 FROM claims WHERE event_id=? AND source_doc_id=? AND claim_id=?",
                (event_id, doc_id, claim_id),
            ).fetchone():
                raise ValueError("Claim does not belong to current document")
            if self.db.execute("SELECT 1 FROM read_boundary WHERE event_id=? AND doc_id=? AND version=? AND claim_id IN ('',?)",
                               (event_id, doc_id, version, claim_id or "")).fetchone():
                return
            entry = dict(event_id=event_id, doc_id=doc_id, exposure_kind="claim" if claim_id else "event",
                         read_at=utc_now_iso(), claim_id=claim_id or "", version=version)
            lines = self._lines("read_log.md")
            prefix = "\n" if lines and not lines[-1].endswith("\n") else ""
            self._replace("read_log.md", [*lines, prefix + "- " + json.dumps(entry, ensure_ascii=False) + "\n"], lines)

    def _read_versions(self):
        return dict(self.db.execute("""
            SELECT r.event_id,r.version FROM read_boundary r JOIN events_current e
            ON e.event_id=r.event_id AND e.doc_id=r.doc_id WHERE r.claim_id='' AND e.status='active'
            AND r.version=document_version(e.doc_id,e.title,e.body_text)
        """))

    def record_failures(self, receipts, stamped):
        targets = {}
        for source in load_registry()["sources"]:
            if source["enabled"]:
                targets[source["id"]] = source["url"]
                targets.setdefault(adapter_kind(source), source["url"])
        for rec in receipts:
            if rec.status != "ok" and rec.source in targets and "not configured" not in (rec.error or ""):
                self.db.execute("INSERT INTO failed_fetches VALUES(?,?,?,?,1)",
                                (targets[rec.source], rec.source, "degraded", stamped))

    def bridge(self, a, b, scope):
        self.project()
        return self.store.graph.find_concept_bridge(a, b, allowed=set(self._read_versions()) if scope == "read_only" else None)

    def _warnings(self, query, allowed):
        text = query.casefold().strip()
        if not text:
            return []
        warnings = []
        if any(rule.casefold() in text for rule, in self.db.execute("SELECT pattern FROM redline_rules")):
            warnings.append("레드라인과 일치합니다.")
        if self.db.execute("""SELECT 1 FROM failed_fetches WHERE instr(?,lower(url)) OR instr(lower(url),?)
                              OR instr(?,lower(source_id)) AND source_id!='' LIMIT 1""", (text, text, text)).fetchone():
            warnings.append("이전에 가져오지 못한 출처입니다.")
        rows = self.db.execute("""
            SELECT c.event_id, c.quote, c.verdict, f.last_action FROM claims c
            JOIN events_current e ON e.doc_id=c.source_doc_id AND e.event_id=c.event_id
            LEFT JOIN event_feedback_state f ON f.event_id=c.event_id
            WHERE (c.verdict='CONFLICT' OR f.last_action='wrong') AND (instr(lower(c.quote),?) OR instr(?,lower(c.quote)))
        """, (text, text))
        for event, _, verdict, action in rows:
            if allowed is None or event in allowed:
                warnings.append("과거 반려한 주장입니다." if action == "wrong" else "상충한 근거가 있습니다.")
        return list(dict.fromkeys(warnings))

    def query_with_boundary(self, query, scope="all", unfamiliarity=2):
        if scope not in ("all", "read_only", "frontier") or unfamiliarity not in (0, 1, 2):
            raise ValueError("Invalid boundary")
        with self.ledger.write_lock:
            self.project()
            versions = self._read_versions()
            read = set(versions)
            links = {}
            if read:
                clusters = [[r[0].removeprefix("concept:") for r in self.db.execute(
                    "SELECT dst_id FROM claim_edges WHERE src_id=? AND rel='MENTIONS'", (event,))] for event in sorted(read)]
                ranked = self.store.graph.rank_by_unfamiliarity(clusters, unfamiliarity, seeds=read)
                active = dict(self.db.execute("SELECT event_id,url FROM events_current WHERE status='active'"))
                for item in ranked:
                    event = item["event_id"]
                    if event in active and event not in read:
                        links[event] = {"event_id": event, "url": active[event], "hop": item["hop"]}
            cards = self.store.search(query, scope=scope, frontier=links)
            if scope == "frontier":
                order = {key: i for i, key in enumerate(links)}
                cards.sort(key=lambda c: order[c["event_id"]])
            return {"claims": cards, "read_event_ids": sorted(read), "read_versions": versions,
                    "unknown_frontier": list(links.values()),
                    "warnings": self._warnings(query, read if scope == "read_only" else None)}
