"""Materialized issue and speaker views over the ledger's canonical text."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import re
from urllib.parse import urlsplit

from mangroo.collectors.registry import load_registry
from mangroo.engine.diff_xray import build_revision_diff
from mangroo.models import extract_unified
from mangroo.storage.chunker import ChunkProvenanceError, chunk_document, validate_provenance
from mangroo.storage.graph import cluster_by_maxsim
from mangroo.storage.ledger import document_facets


def _statements(text):
    for match in re.finditer(
        r'([가-힣A-Za-z0-9·]+)(?:\s+([가-힣]*(?:장|관|사|인|원|수|자|대표)))?'
        r'(?:은|는|이|가|:)\s*[“"]([^”"\n]+)[”"]', text
    ):
        speaker, role, quote = match.groups()
        polarity = extract_unified(quote, source="rss")["stance_polarity"]
        positive = re.search(r"(?:찬성|지지)(?!하지 않)", quote)
        negative = re.search(r"반대(?!하지 않)|철회", quote)
        if "반대하지 않" in quote or "찬성하지 않" in quote or "지지하지 않" in quote:
            polarity = "none"
        elif positive or negative:
            polarity = "mixed" if positive and negative else "support" if positive else "oppose"
        yield speaker, role or "", quote, polarity


class IntelligenceViews:
    def __init__(self, ledger):
        self.ledger = ledger
        self.db = ledger.conn
        self.sources = {s["id"]: s for s in load_registry()["sources"]}
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS issue_trackers(
                issue_tracker_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS evidence_chunks(
                chunk_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, issue_tracker_id TEXT NOT NULL,
                provenance TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS evidence_doc ON evidence_chunks(doc_id);
            CREATE INDEX IF NOT EXISTS evidence_issue ON evidence_chunks(issue_tracker_id);
            CREATE TABLE IF NOT EXISTS pending_chunk_index(doc_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS speaker_statements(
                speaker TEXT, org_role TEXT, statement_quote TEXT, stance_polarity TEXT,
                spoken_at TEXT, chunk_id TEXT, source_url TEXT, authority_tier TEXT, change TEXT);
        """)
        if (not self.db.execute("SELECT 1 FROM issue_trackers LIMIT 1").fetchone()
                or self.db.execute("SELECT 1 FROM evidence_chunks WHERE json_type(provenance,'$.facets') IS NULL LIMIT 1").fetchone()):
            with ledger.write_lock, self.db:
                self.db.execute("BEGIN IMMEDIATE")
                indexed = self.rebuild()
                self.db.executemany("INSERT OR IGNORE INTO pending_chunk_index VALUES (?)",
                                    ((key,) for key in indexed))

    def metadata(self, row, issue_id):
        meta = json.loads(row["meta_json"])
        source = row["source"]
        key = meta.get("source_id") or {
            "dart": "dart_filings", "guardian": "guardian_world", "gdelt": "gdelt_doc",
            "wiki": "wiki_rest", "koneps": "koneps_" + meta.get("stage", "bid_notice").replace("bid_notice", "bid"),
        }.get(source, source)
        ref = self.sources.get(key, {})
        return {**meta, "doc_id": row["doc_id"], "event_id": row["event_id"],
                "facets": meta["facets"] if "facets" in meta else document_facets(
                    {"source": source, "title": row["title"], "raw_text": row["raw_text"], "meta": meta}),
                "source_id": key, "source_name": meta.get("source_name") or ref.get("name") or urlsplit(row["url"]).hostname,
                "source_url": row["url"], "authority_tier": meta.get("authority_tier", ref.get("authority_tier")),
                "published_at": row["published_at"], "ingested_at": row["ingested_at"],
                "issue_tracker_id": issue_id}

    def rebuild(self):
        """Called inside the caller's ledger transaction, never during retrieval."""
        events = defaultdict(list)
        explicit = {}
        tokens = defaultdict(set)
        for row in self.db.execute("SELECT *,julianday(published_at) AS stamp FROM canonical_docs ORDER BY stamp,doc_id"):
            meta = json.loads(row["meta_json"])
            if meta.get("simulated"):
                continue
            if "collection_mode" not in meta and self.metadata(row, "")["authority_tier"] is None:
                continue  # Legacy records with no registered or recorded tier cannot supply citations.
            event = row["event_id"]
            events[event].append(row)
            if meta.get("issue_tracker_id"):
                explicit[event] = meta["issue_tracker_id"]
            elif meta.get("corp_code"):
                explicit.setdefault(event, "corp:" + str(meta["corp_code"]))
            tokens[event].update(re.findall(r"\w+", row["title"].casefold()))
            for key in ("corp_code", "corp_name", "topic_axis"):
                if meta.get(key):
                    tokens[event].add(str(meta[key]))
        unassigned = [e for e in events if e not in explicit]
        for group in cluster_by_maxsim([sorted(tokens[e]) for e in unassigned]):
            for i in group:
                explicit[unassigned[i]] = "issue:" + unassigned[group[0]]
        groups = defaultdict(list)
        for event, docs in events.items():
            groups[explicit[event]].extend(docs)
        self.db.execute("DELETE FROM speaker_statements")
        self.db.execute("DELETE FROM evidence_chunks")
        self.db.execute("DELETE FROM issue_trackers")
        indexed = {}
        for issue, docs in groups.items():
            timeline, ids, summary = [], [], []
            tiers, previous = Counter(), {}
            previous_body = ""
            for row in sorted(docs, key=lambda d: (d["stamp"], d["event_seq"], d["doc_id"])):
                info = self.metadata(row, issue)
                document = chunk_document(row["raw_text"], meta=info)
                indexed[row["doc_id"]] = (row["raw_text"], info)
                chunks = []
                for sentence in document["sentences"]:
                    cid = f"{row['doc_id']}:{sentence['sentence_id']}"
                    p = sentence["provenance"]
                    validate_provenance(p, row["raw_text"])
                    self.db.execute("INSERT INTO evidence_chunks VALUES(?,?,?,?)",
                                    (cid, row["doc_id"], issue, json.dumps(p, ensure_ascii=False)))
                    chunks.append(cid)
                    for name, role, quote, polarity in _statements(p["evidence_quote"]):
                        key = name
                        change = "CONSISTENT"
                        if polarity in ("support", "oppose"):
                            if previous.get(key, polarity) != polarity:
                                change = "SHIFT"
                            previous[key] = polarity
                        self.db.execute("INSERT INTO speaker_statements VALUES(?,?,?,?,?,?,?,?,?)",
                                        (name, role, quote, polarity, info.get("spoken_at") or row["published_at"],
                                         cid, row["url"], p["authority_tier"], change))
                if not chunks:
                    continue
                tiers[info["authority_tier"]] += 1
                ids.extend(chunks)
                current = [s["text"] for s in document["sentences"]]
                diff = build_revision_diff(previous_body, row["raw_text"], max_lines=1)
                delta = current[0] if not previous_body else (
                    diff["lines"][0]["summary"] if diff["changed"] else "변화 없음")
                previous_body = row["raw_text"]
                timeline.append(dict(event_id=row["event_id"], title=row["title"],
                                     published_at=row["published_at"], delta=delta, chunk_ids=chunks))
                summary = current
            if timeline:
                payload = dict(issue_tracker_id=issue, title=timeline[-1]["title"], summary=summary[:3],
                               timeline=timeline, authority_distribution=tiers, chunk_ids=ids)
                self.db.execute("INSERT INTO issue_trackers VALUES(?,?)", (issue, json.dumps(payload, ensure_ascii=False)))
        return indexed

    def _chunks(self, field, value):
        result = []
        for row in self.db.execute(f"""SELECT c.chunk_id,c.provenance,c.issue_tracker_id,d.*
            FROM evidence_chunks c JOIN canonical_docs d ON d.doc_id=c.doc_id
            WHERE c.{field}=? ORDER BY c.rowid""", (value,)):
            p = json.loads(row["provenance"])
            validate_provenance(p, row["raw_text"])
            info = self.metadata(row, row["issue_tracker_id"])
            if any(p.get(k) != info[k] for k in ("doc_id", "source_id", "source_name", "source_url", "authority_tier",
                                                  "event_id", "published_at", "ingested_at", "issue_tracker_id", "facets")):
                raise ChunkProvenanceError("Citation differs from ledger")
            result.append({"chunk_id": row["chunk_id"], "provenance": p})
        return result

    def chunks(self, doc_id):
        with self.ledger.write_lock:
            return self._chunks("doc_id", doc_id)

    def issues(self, issue_tracker_id=""):
        with self.ledger.write_lock:
            rows = self.db.execute("SELECT payload FROM issue_trackers WHERE ?='' OR issue_tracker_id=?",
                                   (issue_tracker_id, issue_tracker_id))
            items = [json.loads(row[0]) for row in rows]
            for item in items:
                item["chunks"] = self._chunks("issue_tracker_id", item["issue_tracker_id"])
            return sorted(items, key=lambda item: item["timeline"][-1]["published_at"], reverse=True)

    def statements(self, speaker=""):
        with self.ledger.write_lock:
            rows = self.db.execute("""SELECT s.*,c.doc_id FROM speaker_statements s
                JOIN evidence_chunks c USING(chunk_id) WHERE ?='' OR s.speaker=? ORDER BY julianday(spoken_at),s.rowid""",
                                   (speaker, speaker))
            result = []
            for row in rows:
                p = next(c["provenance"] for c in self.chunks(row["doc_id"]) if c["chunk_id"] == row["chunk_id"])
                if (row["statement_quote"] not in p["evidence_quote"] or row["source_url"] != p["source_url"]
                        or row["authority_tier"] != p["authority_tier"]):
                    raise ChunkProvenanceError("Statement differs from citation")
                result.append({**row, "provenance": p})
            return result
