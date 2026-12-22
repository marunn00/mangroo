"""FTS5 (BM25) + lightweight cosine vector (sqlite-vec or stdlib BLOB) RRF index."""

from __future__ import annotations

import hashlib
import math
import re
import struct
from typing import Any

from mangroo.config import RRF_K, VECTOR_DIM
from mangroo.storage.ledger import BiTemporalLedger

try:
    import sqlite_vec  # type: ignore[import-not-found]

    SQLITE_VEC_AVAILABLE = True
except ImportError:
    sqlite_vec = None
    SQLITE_VEC_AVAILABLE = False

_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]{2,}")


def tokenize_features(text: str) -> list[str]:
    """Extract word tokens plus Korean/alphanumeric 2- and 3-character n-grams."""
    tokens = _TOKEN_RE.findall((text or "").lower())
    feats: list[str] = []
    for tok in tokens:
        feats.append(f"w:{tok}")
        if len(tok) >= 2:
            for i in range(len(tok) - 1):
                feats.append(f"2:{tok[i:i + 2]}")
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                feats.append(f"3:{tok[i:i + 3]}")
    return feats


def embed_text(text: str, *, dim: int = VECTOR_DIM) -> list[float]:
    """Deterministic signed feature-hashing vector normalized to unit L2 norm."""
    vec = [0.0] * dim
    feats = tokenize_features(text)
    if not feats:
        return vec
    for feat in feats:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        idx = val % dim
        sign = 1.0 if ((val >> 8) & 1) else -1.0
        weight = 1.6 if feat.startswith("w:") else 1.0
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [v / norm for v in vec]
    return vec


def pack_vector(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack_vector(blob: bytes, *, dim: int = VECTOR_DIM) -> tuple[float, ...]:
    return struct.unpack(f"<{dim}f", blob)


def cosine_similarity(a: list[float] | tuple[float, ...], b: list[float] | tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b))


class HybridIndex:
    """RRF hybrid search combining SQLite FTS5 BM25 with cosine vector search."""

    def __init__(self, ledger: BiTemporalLedger, *, dim: int = VECTOR_DIM) -> None:
        self.ledger = ledger
        self.dim = dim
        self.uses_sqlite_vec = False
        self._init_vector_store()

    def _init_vector_store(self) -> None:
        with self.ledger.write_lock:
            self.ledger.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS doc_vectors (
                    doc_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    vector_blob BLOB NOT NULL
                )
                """
            )
            if SQLITE_VEC_AVAILABLE and sqlite_vec is not None:
                try:
                    self.ledger.conn.enable_load_extension(True)
                    sqlite_vec.load(self.ledger.conn)
                    self.ledger.conn.enable_load_extension(False)
                    self.ledger.conn.execute(
                        f"CREATE VIRTUAL TABLE IF NOT EXISTS doc_vec_ext USING vec0(doc_id TEXT PRIMARY KEY, embedding float[{self.dim}])"
                    )
                    self.uses_sqlite_vec = True
                except Exception:
                    self.uses_sqlite_vec = False

    def index_document(
        self,
        *,
        doc_id: str,
        event_id: str,
        title: str,
        summary: str,
        body_text: str,
        in_transaction: bool = False,
    ) -> None:
        combined = f"{title} {summary} {body_text}"
        vec = embed_text(combined, dim=self.dim)
        blob = pack_vector(vec)
        with self.ledger.write_lock:
            if not in_transaction:
                self.ledger.conn.execute("BEGIN IMMEDIATE")
            try:
                self.ledger.conn.execute(
                    """
                    INSERT OR REPLACE INTO doc_vectors (doc_id, event_id, title, vector_blob)
                    VALUES (?, ?, ?, ?)
                    """,
                    (doc_id, event_id, title, blob),
                )
                if self.uses_sqlite_vec:
                    self.ledger.conn.execute("DELETE FROM doc_vec_ext WHERE doc_id = ?", (doc_id,))
                    self.ledger.conn.execute(
                        "INSERT INTO doc_vec_ext (doc_id, embedding) VALUES (?, ?)",
                        (doc_id, blob),
                    )
                if not in_transaction:
                    self.ledger.conn.execute("COMMIT")
            except Exception:
                if not in_transaction:
                    self.ledger.conn.execute("ROLLBACK")
                raise

    def search_bm25(self, query: str, *, limit: int = 20) -> list[dict[str, Any]]:
        terms = list(dict.fromkeys(_TOKEN_RE.findall((query or "").lower())))[:12]
        if not terms:
            return []
        fts_query = " OR ".join(f'"{t}"' for t in terms)
        with self.ledger.write_lock:
            rows = self.ledger.conn.execute(
                """
                SELECT doc_id, event_id, title, bm25(docs_fts) AS rank_score
                FROM docs_fts
                WHERE docs_fts MATCH ?
                ORDER BY rank_score ASC
                LIMIT ?
                """,
                (fts_query, limit),
            ).fetchall()
        return [
            {
                "doc_id": r["doc_id"],
                "event_id": r["event_id"],
                "title": r["title"],
                "bm25": float(r["rank_score"]),
            }
            for r in rows
        ]

    def search_vector(self, query: str, *, limit: int = 20) -> list[dict[str, Any]]:
        q_vec = embed_text(query, dim=self.dim)
        if not any(q_vec):
            return []
        with self.ledger.write_lock:
            rows = self.ledger.conn.execute(
                "SELECT doc_id, event_id, title, vector_blob FROM doc_vectors"
            ).fetchall()
        scored: list[dict[str, Any]] = []
        for row in rows:
            d_vec = unpack_vector(row["vector_blob"], dim=self.dim)
            cos = cosine_similarity(q_vec, d_vec)
            if cos > 0.0:
                scored.append(
                    {
                        "doc_id": row["doc_id"],
                        "event_id": row["event_id"],
                        "title": row["title"],
                        "cosine": round(cos, 6),
                    }
                )
        scored.sort(key=lambda item: item["cosine"], reverse=True)
        return scored[:limit]

    def search_rrf(self, query: str, *, limit: int = 10, k: int = RRF_K) -> list[dict[str, Any]]:
        """Combine FTS5 BM25 ranks and vector cosine ranks via Reciprocal Rank Fusion."""
        bm25_hits = self.search_bm25(query, limit=max(limit * 3, 20))
        vec_hits = self.search_vector(query, limit=max(limit * 3, 20))

        by_event: dict[str, dict[str, Any]] = {}
        for rank, hit in enumerate(bm25_hits, start=1):
            ev = hit["event_id"]
            entry = by_event.setdefault(
                ev,
                {
                    "event_id": ev,
                    "doc_id": hit["doc_id"],
                    "title": hit["title"],
                    "bm25_rank": None,
                    "vec_rank": None,
                    "cosine": 0.0,
                    "rrf_score": 0.0,
                },
            )
            if entry["bm25_rank"] is None:
                entry["bm25_rank"] = rank
                entry["rrf_score"] += 1.0 / (k + rank)

        for rank, hit in enumerate(vec_hits, start=1):
            ev = hit["event_id"]
            entry = by_event.setdefault(
                ev,
                {
                    "event_id": ev,
                    "doc_id": hit["doc_id"],
                    "title": hit["title"],
                    "bm25_rank": None,
                    "vec_rank": None,
                    "cosine": hit["cosine"],
                    "rrf_score": 0.0,
                },
            )
            if entry["vec_rank"] is None:
                entry["vec_rank"] = rank
                entry["cosine"] = max(entry["cosine"], hit["cosine"])
                entry["rrf_score"] += 1.0 / (k + rank)
            else:
                entry["cosine"] = max(entry["cosine"], hit["cosine"])

        results = sorted(
            by_event.values(),
            key=lambda x: (x["rrf_score"], x["cosine"]),
            reverse=True,
        )
        for item in results:
            item["rrf_score"] = round(item["rrf_score"], 6)
        return results[:limit]
