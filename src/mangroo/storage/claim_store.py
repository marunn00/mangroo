"""Materialize document-level evidence before grouping matching claims for a reader."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from urllib.parse import urlsplit

from mangroo.config import CLAIM_AUTHORITY
from mangroo.engine.verifier import FIREVerifier
from mangroo.storage.graph import ClaimGraph


def claim_fingerprint(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold().strip().rstrip(".!?。")
    return hashlib.sha256(" ".join(normalized.split()).encode()).hexdigest()


class ClaimStore:
    def __init__(self, ledger):
        self.ledger = ledger
        self.db = ledger.conn
        self.graph = ClaimGraph(self.db)
        self.verifier = FIREVerifier(max_hops=0)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS claims(
                claim_id TEXT PRIMARY KEY, claim_fingerprint TEXT NOT NULL, event_id TEXT NOT NULL,
                source_doc_id TEXT NOT NULL, quote TEXT NOT NULL, char_start INTEGER, char_end INTEGER,
                verdict TEXT NOT NULL, authority_weight REAL NOT NULL, medium TEXT NOT NULL,
                UNIQUE(source_doc_id,claim_fingerprint));
            CREATE INDEX IF NOT EXISTS claim_event ON claims(event_id,source_doc_id);
            CREATE INDEX IF NOT EXISTS concepts_source ON claim_edges(src_id,rel);
            CREATE INDEX IF NOT EXISTS concepts_target ON claim_edges(dst_id,rel);
            CREATE VIRTUAL TABLE IF NOT EXISTS claims_fts USING fts5(quote,title,tokenize='unicode61');
            CREATE TRIGGER IF NOT EXISTS claim_remove AFTER DELETE ON claims BEGIN
                DELETE FROM claims_fts WHERE rowid=old.rowid;
            END;
        """)

    def index_document(self, doc: dict, event_id: str) -> None:
        doc_id = doc["doc_id"]
        row = self.db.execute("SELECT * FROM canonical_docs WHERE doc_id=?", (doc_id,)).fetchone()
        if row is None:
            raise ValueError("Missing canonical document")
        body = row["raw_text"]
        meta = json.loads(row["meta_json"])
        tier = meta.get("authority_tier", "T4")
        if row["source"] in ("dart", "koneps"):
            tier = "T1"
        # Older demo filings share the official source names but have no live receipt.
        source_proven = meta.get("collection_mode") == "live" if row["source"] in ("dart", "koneps") else meta.get("collection_mode") != "fixture"
        medium = urlsplit(row["url"]).hostname or row["source"]
        self.db.execute("DELETE FROM claims WHERE source_doc_id=?", (doc_id,))
        for match in re.finditer(r"\S[^\n]*?(?:[.!?。](?=\s|$)|(?=\n|$))", body):
            quote = match.group().rstrip()
            start, end = match.start(), match.start() + len(quote)
            fp = claim_fingerprint(quote)
            cid = hashlib.sha256(f"{doc_id}\0{fp}".encode()).hexdigest()
            primary = tier == "T1" and source_proven and not meta.get("simulated") and body[start:end] == quote
            verdict = self.verifier.verify(claim=quote, quotes=[quote], source_texts=[body] if primary else [],
                                           evidence_ids=[doc_id] if primary else [],
                                           conflict_signal=bool(meta.get("conflict") or meta.get("verdict") == "CONFLICT"))
            cursor = self.db.execute("""
                INSERT INTO claims VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source_doc_id,claim_fingerprint) DO NOTHING
            """, (cid, fp, event_id, doc_id, quote, start, end, verdict.verdict, CLAIM_AUTHORITY[tier], medium))
            if cursor.rowcount:
                self.db.execute("INSERT INTO claims_fts(rowid,quote,title) VALUES(?,?,?)",
                                (cursor.lastrowid, quote, row["title"]))
        if self.db.execute("SELECT doc_id FROM events_current WHERE event_id=?", (event_id,)).fetchone()[0] == doc_id:
            self._concepts(event_id, row["title"], meta)

    def _concepts(self, event_id, title, meta):
        self.db.execute("DELETE FROM concept_hops")
        self.db.execute("DELETE FROM claim_edges WHERE src_id=? AND rel='MENTIONS'", (event_id,))
        terms = set(re.findall(r"[가-힣A-Za-z]{2,}", title.casefold()))
        if meta.get("desk"):
            terms.add(meta["desk"])
        self.db.executemany("""
            INSERT INTO claim_edges(edge_id,src_id,dst_id,rel) VALUES(?,?,?,'MENTIONS')
        """, [(f"MENTIONS:{event_id}:{term}", event_id, "concept:" + term) for term in sorted(terms)])

    def precompute_hops(self):
        self.db.execute("DELETE FROM concept_hops")
        self.db.execute("""
            INSERT INTO concept_hops
            SELECT a.src_id,b.src_id,1 FROM claim_edges a JOIN claim_edges b USING(dst_id)
            WHERE a.rel='MENTIONS' AND b.rel='MENTIONS' AND a.src_id<>b.src_id
            UNION
            SELECT src_id,dst_id,1 FROM claim_edges
            WHERE rel NOT IN ('MENTIONS','SUPERSEDED_BY') AND src_id<>dst_id
            UNION
            SELECT dst_id,src_id,1 FROM claim_edges
            WHERE rel NOT IN ('MENTIONS','SUPERSEDED_BY') AND src_id<>dst_id
        """)
        self.db.execute("""
            INSERT OR IGNORE INTO concept_hops
            SELECT a.origin,b.destination,2 FROM concept_hops a JOIN concept_hops b ON a.destination=b.origin
            WHERE a.hop=1 AND b.hop=1 AND a.origin<>b.destination
        """)

    def rebuild(self):
        with self.ledger.write_lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("DELETE FROM claims")
            self.db.execute("DELETE FROM claim_edges WHERE rel='MENTIONS'")
            for doc in self.db.execute("SELECT doc_id,event_id FROM canonical_docs ORDER BY doc_id"):
                self.index_document(doc, doc["event_id"])
            self.precompute_hops()

    def search(self, query: str, *, scope="all", frontier=()) -> list[dict]:
        conditions = ["e.status='active'"]
        params = []
        search = ""
        terms = re.findall(r"\w+", query)
        if query.strip():
            if not terms:
                return []
            search = "JOIN claims_fts ON claims_fts.rowid=c.rowid"
            conditions.append("claims_fts MATCH ?")
            params.append(" AND ".join(f'"{word}"*' for word in terms))
        if scope == "read_only":
            conditions.append("""EXISTS (SELECT 1 FROM read_boundary r WHERE r.event_id=c.event_id
                AND r.doc_id=c.source_doc_id AND (r.claim_id='' OR r.claim_id=c.claim_id)
                AND r.version=document_version(e.doc_id,e.title,e.body_text))""")
        elif scope == "frontier":
            conditions.append("c.event_id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(list(frontier)))
        rows = self.db.execute(f"""
            SELECT c.* FROM claims c JOIN events_current e ON e.event_id=c.event_id
            {search} WHERE {' AND '.join(conditions)}
            AND e.doc_id=c.source_doc_id
            ORDER BY c.authority_weight DESC, c.claim_id
        """, params)
        grouped = {}
        for row in rows:
            key = row["claim_fingerprint"]
            if key not in grouped:
                grouped[key] = {**row, "media": set(), "event_ids": set()}
            item = grouped[key]
            item["media"].add(row["medium"])
            item["event_ids"].add(row["event_id"])
            if row["verdict"] == "CONFLICT":
                item["verdict"] = "CONFLICT"
        for item in grouped.values():
            item["media_count"] = len(item.pop("media"))
            item["event_ids"] = sorted(item["event_ids"])
            item["verified"] = item["verdict"] == "VERIFIED"
        return list(grouped.values())
