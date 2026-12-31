"""SQLite parent-child store: FTS5 BM25 plus cosine vectors, fused with RRF."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from mangroo.config import RRF_K, VECTOR_DIM
from mangroo.storage.chunker import chunk_document
from mangroo.storage.hybrid_index import (
    SQLITE_VEC_AVAILABLE,
    cosine_similarity,
    embed_text,
    pack_vector,
    unpack_vector,
)

_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]{2,}")
_CANDIDATES = 50


class HybridChunkStore:
    """File-backed hybrid index over parent chunks and sentence embeddings."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.uses_sqlite_vec = False
        if str(db_path) != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self._create_schema()

    def close(self) -> None:
        self.conn.close()

    def index_document(self, doc_id: str, text: str, *, meta: dict) -> dict:
        parsed = chunk_document(text, meta=meta)
        meta_json = json.dumps(meta or {}, ensure_ascii=False, sort_keys=True)
        with self.conn:
            self._delete_doc(doc_id)
            for parent in parsed["parents"]:
                parent_id = f"{doc_id}:{parent['parent_id']}"
                self.conn.execute(
                    """
                    INSERT INTO parent_chunks
                        (parent_id, doc_id, text, char_start, char_end, meta_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        parent_id,
                        doc_id,
                        parent["text"],
                        parent["char_start"],
                        parent["char_end"],
                        meta_json,
                    ),
                )
            for sentence in parsed["sentences"]:
                sentence_id = f"{doc_id}:{sentence['sentence_id']}"
                parent_id = f"{doc_id}:{sentence['parent_id']}"
                blob = pack_vector(embed_text(sentence["search_text"]))
                self.conn.execute(
                    """
                    INSERT INTO sentence_chunks
                        (sentence_id, parent_id, text, search_text, char_start, char_end, embedding)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sentence_id,
                        parent_id,
                        sentence["text"],
                        sentence["search_text"],
                        sentence["char_start"],
                        sentence["char_end"],
                        blob,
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
                SELECT s.sentence_id, s.parent_id, s.text, s.char_start, s.char_end,
                       p.text AS parent_text
                FROM sentence_chunks AS s
                JOIN parent_chunks AS p ON p.parent_id = s.parent_id
                WHERE s.sentence_id = ?
                """,
                (sentence_id,),
            ).fetchone()
            if row is None or row["parent_id"] in best:
                continue
            best[row["parent_id"]] = {
                "parent_id": row["parent_id"],
                "parent_text": row["parent_text"],
                "sentence": row["text"],
                "char_start": row["char_start"],
                "char_end": row["char_end"],
                "score": scores[sentence_id],
                "cams": {"char_start": row["char_start"], "char_end": row["char_end"]},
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
                meta_json TEXT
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
                embedding BLOB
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
        if SQLITE_VEC_AVAILABLE:
            self._try_sqlite_vec()
        self.conn.commit()

    def _try_sqlite_vec(self) -> None:
        try:
            import sqlite_vec  # type: ignore[import-not-found]

            self.conn.enable_load_extension(True)
            sqlite_vec.load(self.conn)
            self.conn.enable_load_extension(False)
            self.conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS sentence_vec USING vec0("
                f"sentence_id TEXT PRIMARY KEY, embedding float[{VECTOR_DIM}])"
            )
            self.uses_sqlite_vec = True
        except Exception:
            self.uses_sqlite_vec = False

    def _delete_doc(self, doc_id: str) -> None:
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
        query_vec = embed_text(query)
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
            cosine = cosine_similarity(query_vec, unpack_vector(row["embedding"], dim=VECTOR_DIM))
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
            cosine = cosine_similarity(query_vec, unpack_vector(row["embedding"], dim=VECTOR_DIM))
            if cosine > 0.0:
                scored.append((cosine, row["sentence_id"]))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [sentence_id for _cosine, sentence_id in scored[:limit]]


def _rrf(bm25_ids: list[str], vector_ids: list[str]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for rank, sentence_id in enumerate(bm25_ids, start=1):
        scores[sentence_id] = scores.get(sentence_id, 0.0) + 1.0 / (RRF_K + rank)
    for rank, sentence_id in enumerate(vector_ids, start=1):
        scores[sentence_id] = scores.get(sentence_id, 0.0) + 1.0 / (RRF_K + rank)
    return scores
