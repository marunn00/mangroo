"""SQLite parent-child store: FTS5 BM25 plus cosine vectors, fused with RRF."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from mangroo.config import RRF_K
from mangroo.storage.chunker import (
    ChunkProvenanceError,
    chunk_document,
    parent_chunk_id,
    validate_provenance,
)
from mangroo.storage.hybrid_index import (
    VectorTable,
    cosine_similarity,
    pack_vector,
    unpack_vector,
)

_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]{2,}")
_CANDIDATES = 50


def prepare_document(doc_id: str, text: str, *, meta: dict, parsed=None) -> dict:
    if not isinstance(doc_id, str) or doc_id.strip() == "" or doc_id != doc_id.strip():
        raise ChunkProvenanceError("invalid doc_id")
    if parsed is None:
        parsed = chunk_document(text, meta=meta)
    _require_parsed_provenance(doc_id, parsed, text, meta)
    return parsed


class HybridChunkStore:
    """File-backed hybrid index over parent chunks and sentence embeddings."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        if str(db_path) != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self._create_schema()

    def close(self) -> None:
        self.conn.close()

    def index_document(self, doc_id: str, text: str, *, meta: dict, parsed=None) -> dict:
        parsed = prepare_document(doc_id, text, meta=meta, parsed=parsed)
        meta_json = json.dumps(meta or {}, ensure_ascii=False, sort_keys=True)
        canonical = parsed["canonical"]
        vectors = self.vectors.embed([sentence["search_text"] for sentence in parsed["sentences"]])
        with self.conn:
            self._delete_doc(doc_id)
            if parsed["parents"]:
                self.conn.execute(
                    "INSERT INTO chunk_canonical (doc_id, canonical) VALUES (?, ?)",
                    (doc_id, canonical),
                )
            for parent in parsed["parents"]:
                stored_parent_id = parent_chunk_id(doc_id, parent["parent_id"])
                self.conn.execute(
                    """
                    INSERT INTO parent_chunks
                        (parent_id, doc_id, text, char_start, char_end, meta_json, provenance_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        stored_parent_id,
                        doc_id,
                        parent["text"],
                        parent["char_start"],
                        parent["char_end"],
                        meta_json,
                        _dump_provenance(parent["provenance"]),
                    ),
                )
            for sentence, vector in zip(parsed["sentences"], vectors):
                sentence_id = f"{doc_id}:{sentence['sentence_id']}"
                stored_parent_id = parent_chunk_id(doc_id, sentence["parent_id"])
                blob = pack_vector(vector)
                self.conn.execute(
                    """
                    INSERT INTO sentence_chunks
                        (sentence_id, parent_id, text, search_text, char_start, char_end, embedding, provenance_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sentence_id,
                        stored_parent_id,
                        sentence["text"],
                        sentence["search_text"],
                        sentence["char_start"],
                        sentence["char_end"],
                        blob,
                        _dump_provenance(sentence["provenance"]),
                    ),
                )
                self.conn.execute(
                    "INSERT INTO sentence_fts (sentence_id, search_text) VALUES (?, ?)",
                    (sentence_id, sentence["search_text"]),
                )
                if self.uses_sqlite_vec:
                    self.conn.execute(
                        "INSERT INTO sentence_vec (sentence_id, embedding) VALUES (?, ?)",
                        (sentence_id, blob),
                    )
            self._write_chunk_facets(doc_id, meta or {})
        return {
            "doc_id": doc_id,
            "canonical": parsed["canonical"],
            "parent_count": len(parsed["parents"]),
            "sentence_count": len(parsed["sentences"]),
        }

    def search(self, query: str, *, top_k: int = 5) -> list[dict]:
        limit = max(top_k * 10, _CANDIDATES)
        scores = _rrf(self._bm25_ids(query, limit), self._vector_ids(query, limit))
        if not scores:
            return []
        best: dict[str, dict[str, Any]] = {}
        ranked_ids = sorted(scores, key=lambda sentence_id: (-scores[sentence_id], sentence_id))
        for sentence_id in ranked_ids:
            row = self.conn.execute(
                """
                SELECT s.sentence_id, s.parent_id, s.text, s.char_start, s.char_end, s.provenance_json,
                       p.text AS parent_text, p.char_start AS parent_char_start, p.char_end AS parent_char_end,
                       p.doc_id AS doc_id, p.meta_json, p.provenance_json AS parent_provenance_json,
                       d.canonical AS canonical
                FROM sentence_chunks AS s
                JOIN parent_chunks AS p ON p.parent_id = s.parent_id
                LEFT JOIN chunk_canonical AS d ON d.doc_id = p.doc_id
                WHERE s.sentence_id = ?
                """,
                (sentence_id,),
            ).fetchone()
            if row is None:
                continue
            citation = _citation_from_row(row)
            if row["parent_id"] in best:
                continue
            best[row["parent_id"]] = {
                "chunk_id": sentence_id,
                "parent_id": row["parent_id"],
                "parent_text": row["parent_text"],
                "sentence": row["text"],
                "char_start": row["char_start"],
                "char_end": row["char_end"],
                "score": scores[sentence_id],
                "cams": {"char_start": row["char_start"], "char_end": row["char_end"]},
                "provenance": citation["provenance"],
                "parent_provenance": citation["parent_provenance"],
            }
        hits = sorted(
            best.values(),
            key=lambda hit: (-hit["score"], hit["char_start"], hit["parent_id"]),
        )
        return hits[:top_k]

    def _create_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS parent_chunks (
                parent_id TEXT PRIMARY KEY,
                doc_id TEXT,
                text TEXT,
                char_start INT,
                char_end INT,
                meta_json TEXT,
                provenance_json TEXT
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sentence_chunks (
                sentence_id TEXT PRIMARY KEY,
                parent_id TEXT,
                text TEXT,
                search_text TEXT,
                char_start INT,
                char_end INT,
                embedding BLOB,
                provenance_json TEXT
            )
            """
        )
        self.conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS sentence_fts USING fts5(
                sentence_id UNINDEXED,
                search_text,
                tokenize = 'unicode61'
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chunk_canonical (
                doc_id TEXT PRIMARY KEY,
                canonical TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chunk_facets (
                chunk_id TEXT NOT NULL,
                facet_type TEXT NOT NULL,
                code TEXT NOT NULL,
                PRIMARY KEY (chunk_id, facet_type, code)
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_chunk_facets_type_code
                ON chunk_facets(facet_type, code, chunk_id)
            """
        )
        _ensure_text_column(self.conn, "parent_chunks", "provenance_json")
        _ensure_text_column(self.conn, "sentence_chunks", "provenance_json")
        self.vectors = VectorTable(
            self.conn, table="sentence_chunks", key="sentence_id", blob="embedding", vec_table="sentence_vec",
        )
        self.uses_sqlite_vec = self.vectors.uses_sqlite_vec
        self.conn.commit()

    def _delete_doc(self, doc_id: str) -> None:
        self.conn.execute("DELETE FROM chunk_canonical WHERE doc_id = ?", (doc_id,))
        parent_ids = [
            row["parent_id"]
            for row in self.conn.execute(
                "SELECT parent_id FROM parent_chunks WHERE doc_id = ?",
                (doc_id,),
            )
        ]
        if not parent_ids:
            return
        marks = ",".join("?" * len(parent_ids))
        sentence_ids = [
            row["sentence_id"]
            for row in self.conn.execute(
                f"SELECT sentence_id FROM sentence_chunks WHERE parent_id IN ({marks})",
                parent_ids,
            )
        ]
        for sentence_id in sentence_ids:
            self.conn.execute("DELETE FROM sentence_fts WHERE sentence_id = ?", (sentence_id,))
            if self.uses_sqlite_vec:
                self.conn.execute(
                    "DELETE FROM sentence_vec WHERE sentence_id = ?",
                    (sentence_id,),
                )
        self.conn.execute(
            f"DELETE FROM sentence_chunks WHERE parent_id IN ({marks})",
            parent_ids,
        )
        self.conn.execute("DELETE FROM parent_chunks WHERE doc_id = ?", (doc_id,))
        facet_ids = parent_ids + sentence_ids
        if facet_ids:
            marks = ",".join("?" * len(facet_ids))
            self.conn.execute(
                f"DELETE FROM chunk_facets WHERE chunk_id IN ({marks})",
                facet_ids,
            )

    def _write_chunk_facets(self, doc_id: str, meta: dict) -> None:
        facets = meta.get("facets") if isinstance(meta, dict) else None
        if not isinstance(facets, dict):
            return
        parent_ids = [
            row["parent_id"]
            for row in self.conn.execute(
                "SELECT parent_id FROM parent_chunks WHERE doc_id = ?",
                (doc_id,),
            )
        ]
        sentence_ids = []
        if parent_ids:
            marks = ",".join("?" * len(parent_ids))
            sentence_ids = [
                row["sentence_id"]
                for row in self.conn.execute(
                    f"SELECT sentence_id FROM sentence_chunks WHERE parent_id IN ({marks})",
                    parent_ids,
                )
            ]
        rows = []
        for chunk_id in parent_ids + sentence_ids:
            for facet_type in ("domain", "desk", "geo"):
                for code in facets.get(facet_type) or []:
                    if isinstance(code, str) and code:
                        rows.append((chunk_id, facet_type, code))
        if rows:
            self.conn.executemany(
                "INSERT OR REPLACE INTO chunk_facets (chunk_id, facet_type, code) VALUES (?, ?, ?)",
                rows,
            )

    def optimize_fts(self) -> None:
        self.conn.execute("INSERT INTO sentence_fts(sentence_fts) VALUES ('optimize')")

    def quick_check(self) -> str:
        row = self.conn.execute("PRAGMA quick_check").fetchone()
        return str(row[0]) if row else "ok"

    def _bm25_ids(self, query: str, limit: int) -> list[str]:
        terms = list(dict.fromkeys(_FTS_TOKEN_RE.findall((query or "").lower())))[:12]
        if not terms:
            return []
        match = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
        rows = self.conn.execute(
            """
            SELECT sentence_id, bm25(sentence_fts) AS rank_score
            FROM sentence_fts
            WHERE sentence_fts MATCH ?
            ORDER BY rank_score ASC
            LIMIT ?
            """,
            (match, limit),
        ).fetchall()
        return [row["sentence_id"] for row in rows]

    def _vector_ids(self, query: str, limit: int) -> list[str]:
        query_vec = self.vectors.embed([query])[0]
        if not any(query_vec):
            return []
        if self.uses_sqlite_vec:
            vec_ids = self._sqlite_vec_ids(query_vec, limit)
            if vec_ids:
                return self._order_by_cosine(query_vec, vec_ids)
        return self._cosine_ids(query_vec, limit)

    def _sqlite_vec_ids(self, query_vec: list[float], limit: int) -> list[str]:
        count = self.conn.execute("SELECT COUNT(*) AS n FROM sentence_chunks").fetchone()["n"]
        if not count:
            return []
        try:
            rows = self.conn.execute(
                """
                SELECT sentence_id, distance
                FROM sentence_vec
                WHERE embedding MATCH ?
                  AND k = ?
                ORDER BY distance
                """,
                (pack_vector(query_vec), min(limit, int(count))),
            ).fetchall()
        except Exception:
            return []
        return [row["sentence_id"] for row in rows]

    def _order_by_cosine(self, query_vec: list[float], sentence_ids: list[str]) -> list[str]:
        marks = ",".join("?" * len(sentence_ids))
        rows = self.conn.execute(
            f"SELECT sentence_id, embedding FROM sentence_chunks WHERE sentence_id IN ({marks})",
            sentence_ids,
        ).fetchall()
        scored: list[tuple[float, str]] = []
        for row in rows:
            cosine = cosine_similarity(query_vec, unpack_vector(row["embedding"], dim=len(query_vec)))
            if cosine > 0.0:
                scored.append((cosine, row["sentence_id"]))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [sentence_id for _cosine, sentence_id in scored]

    def _cosine_ids(self, query_vec: list[float], limit: int) -> list[str]:
        rows = self.conn.execute(
            "SELECT sentence_id, embedding FROM sentence_chunks"
        ).fetchall()
        scored: list[tuple[float, str]] = []
        for row in rows:
            cosine = cosine_similarity(query_vec, unpack_vector(row["embedding"], dim=len(query_vec)))
            if cosine > 0.0:
                scored.append((cosine, row["sentence_id"]))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [sentence_id for _cosine, sentence_id in scored[:limit]]


def _dump_provenance(provenance: dict) -> str:
    return json.dumps(provenance, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _parse_provenance(raw: object) -> dict:
    if not isinstance(raw, str) or raw.strip() == "":
        raise ChunkProvenanceError("missing provenance")
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ChunkProvenanceError("invalid provenance") from exc
    if not isinstance(loaded, dict):
        raise ChunkProvenanceError("invalid provenance")
    return loaded


def _check_inheritance(parent, child, meta):
    for key in ("doc_id", "source_id", "source_name", "source_url", "event_id", "authority_tier",
                "published_at", "ingested_at", "issue_tracker_id", "topic_axis"):
        if child.get(key) != parent.get(key) or parent.get(key) != meta.get(key):
            raise ChunkProvenanceError(f"source mismatch: {key}")
    facets = meta.get("facets") if isinstance(meta, dict) else None
    domain = facets.get("domain") if isinstance(facets, dict) else None
    if not isinstance(domain, list) or not domain or any(not isinstance(code, str) or not code for code in domain):
        raise ChunkProvenanceError("missing domain facet")
    if parent.get("facets") != facets or child.get("facets") != facets:
        raise ChunkProvenanceError("source mismatch: facets")
    if not parent["char_start"] <= child["char_start"] < child["char_end"] <= parent["char_end"]:
        raise ChunkProvenanceError("child outside parent")


def _require_parsed_provenance(doc_id: str, parsed: dict, text: str, meta: dict) -> None:
    canonical = parsed.get("canonical") if isinstance(parsed, dict) else None
    if not isinstance(canonical, str) or canonical != text:
        raise ChunkProvenanceError("missing canonical text")
    parents = parsed.get("parents")
    sentences = parsed.get("sentences")
    if not isinstance(parents, list) or not isinstance(sentences, list) or not parents or not sentences:
        raise ChunkProvenanceError("invalid chunk payload")
    seen = {}
    for parent in parents:
        if not isinstance(parent, dict):
            raise ChunkProvenanceError("invalid parent chunk")
        local_parent_id = parent.get("parent_id")
        if not isinstance(local_parent_id, str) or local_parent_id.strip() == "":
            raise ChunkProvenanceError("invalid parent chunk")
        stored_parent_id = parent_chunk_id(doc_id, local_parent_id)
        proof = validate_provenance(parent.get("provenance"), canonical)
        if proof["doc_id"] != doc_id or proof["parent_chunk_id"] != stored_parent_id:
            raise ChunkProvenanceError("parent provenance does not match the row")
        if proof["char_start"] != parent.get("char_start") or proof["char_end"] != parent.get("char_end"):
            raise ChunkProvenanceError("parent span does not match the row")
        if proof["evidence_quote"] != parent.get("text"):
            raise ChunkProvenanceError("parent text does not match the quote")
        if parent.get("text") != canonical[proof["char_start"] : proof["char_end"]]:
            raise ChunkProvenanceError("parent text is not an unmodified slice")
        _check_inheritance(proof, proof, meta)
        seen[local_parent_id] = proof
    for sentence in sentences:
        if not isinstance(sentence, dict):
            raise ChunkProvenanceError("invalid child chunk")
        local_parent_id = sentence.get("parent_id")
        if local_parent_id not in seen:
            raise ChunkProvenanceError("child parent is missing")
        stored_parent_id = parent_chunk_id(doc_id, local_parent_id)
        proof = validate_provenance(sentence.get("provenance"), canonical)
        _check_inheritance(seen[local_parent_id], proof, meta)
        if proof["doc_id"] != doc_id or proof["parent_chunk_id"] != stored_parent_id:
            raise ChunkProvenanceError("child provenance does not match the parent")
        if proof["char_start"] != sentence.get("char_start") or proof["char_end"] != sentence.get("char_end"):
            raise ChunkProvenanceError("child span does not match the row")
        if proof["evidence_quote"] != sentence.get("text"):
            raise ChunkProvenanceError("child text does not match the quote")
        if sentence.get("text") != canonical[proof["char_start"] : proof["char_end"]]:
            raise ChunkProvenanceError("child text is not an unmodified slice")


def _citation_from_row(row: sqlite3.Row) -> dict[str, dict]:
    canonical = row["canonical"]
    if not isinstance(canonical, str):
        raise ChunkProvenanceError("missing source text")
    parent_proof = validate_provenance(_parse_provenance(row["parent_provenance_json"]), canonical)
    child_proof = validate_provenance(_parse_provenance(row["provenance_json"]), canonical)
    _check_inheritance(parent_proof, child_proof, _parse_provenance(row["meta_json"]))
    if parent_proof["doc_id"] != row["doc_id"] or child_proof["doc_id"] != row["doc_id"]:
        raise ChunkProvenanceError("provenance doc_id does not match the row")
    if parent_proof["parent_chunk_id"] != row["parent_id"] or child_proof["parent_chunk_id"] != row["parent_id"]:
        raise ChunkProvenanceError("parent_chunk_id does not match the row")
    if parent_proof["evidence_quote"] != row["parent_text"] or child_proof["evidence_quote"] != row["text"]:
        raise ChunkProvenanceError("stored text does not match the quote")
    if parent_proof["char_start"] != row["parent_char_start"] or parent_proof["char_end"] != row["parent_char_end"]:
        raise ChunkProvenanceError("parent span does not match the row")
    if child_proof["char_start"] != row["char_start"] or child_proof["char_end"] != row["char_end"]:
        raise ChunkProvenanceError("child span does not match the row")
    if row["parent_text"] != canonical[parent_proof["char_start"] : parent_proof["char_end"]]:
        raise ChunkProvenanceError("parent text is not an unmodified slice")
    if row["text"] != canonical[child_proof["char_start"] : child_proof["char_end"]]:
        raise ChunkProvenanceError("child text is not an unmodified slice")
    return {"provenance": child_proof, "parent_provenance": parent_proof}


def _ensure_text_column(conn: sqlite3.Connection, table: str, column: str) -> None:
    found = {info["name"] for info in conn.execute(f"PRAGMA table_info({table})")}
    if column not in found:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")


def _rrf(bm25_ids: list[str], vector_ids: list[str]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for rank, sentence_id in enumerate(bm25_ids, start=1):
        scores[sentence_id] = scores.get(sentence_id, 0.0) + 1.0 / (RRF_K + rank)
    for rank, sentence_id in enumerate(vector_ids, start=1):
        scores[sentence_id] = scores.get(sentence_id, 0.0) + 1.0 / (RRF_K + rank)
    return scores
