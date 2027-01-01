"""FTS5 (BM25) + lightweight cosine vector (sqlite-vec or stdlib BLOB) RRF index."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterator, NamedTuple

from mangroo.config import (
    FASTEMBED_DIM,
    FETCH_TIMEOUT_SEC,
    GEMINI_EMBEDDING_DIM,
    MAX_RESPONSE_BYTES,
    RRF_K,
    VECTOR_DIM,
)
from mangroo.storage.ledger import BiTemporalLedger

try:
    import sqlite_vec  # type: ignore[import-not-found]

    SQLITE_VEC_AVAILABLE = True
except (ImportError, OSError):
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


def _gemini(text: str) -> list[float]:
    if os.getenv("MANGROO_LIVE_EMBEDDINGS") != "1":
        raise ValueError("Live embeddings are disabled")
    model = "models/gemini-embedding-001"
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/{model}:embedContent",
        data=json.dumps({
            "model": model,
            "content": {"parts": [{"text": text}]},
            "outputDimensionality": GEMINI_EMBEDDING_DIM,
        }).encode(),
        headers={"Content-Type": "application/json"},
    )
    request.add_unredirected_header("x-goog-api-key", os.environ["GEMINI_API_KEY"].strip())
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SEC) as response:
        payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ValueError("Embedding response too large")
    return json.loads(payload)["embedding"]["values"]


class _EmbeddingError(Exception):
    pass


class _Provider(NamedTuple):
    name: str
    dim: int
    encode: Callable[[str], Any]

    def vector(self, text: str) -> list[float]:
        if self.name == "hash":
            return self.encode(text)
        try:
            values = [float(x) for x in self.encode(text)]
            norm = math.hypot(*values)
            if len(values) != self.dim or not math.isfinite(norm) or not norm:
                raise ValueError("Invalid embedding")
            return [value / norm for value in values]
        except Exception as exc:
            raise _EmbeddingError from exc


def _providers(dim: int) -> Iterator[_Provider]:
    if dim == VECTOR_DIM:
        if os.getenv("MANGROO_LIVE_EMBEDDINGS") == "1" and os.getenv("GEMINI_API_KEY", "").strip():
            yield _Provider("gemini-embedding-001", GEMINI_EMBEDDING_DIM, _gemini)
        try:
            from fastembed import TextEmbedding

            is_real = getattr(TextEmbedding, "__module__", "").startswith("fastembed")
            cache_dir = Path(os.environ.get("FASTEMBED_CACHE_PATH") or (Path(os.environ.get("TMPDIR", "/tmp")) / "fastembed_cache"))
            if is_real and not any(cache_dir.rglob("*.onnx")) if cache_dir.exists() else is_real:
                raise FileNotFoundError("fastembed model not cached locally")
            model = TextEmbedding(
                model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
                local_files_only=True,
            )
        except Exception:
            pass
        else:
            yield _Provider("fastembed", FASTEMBED_DIM, lambda text: next(iter(model.embed([text]))))
    yield _Provider("hash", dim, lambda text: embed_text(text, dim=dim))


def _load_sqlite_vec(conn: sqlite3.Connection) -> bool:
    if not SQLITE_VEC_AVAILABLE or not hasattr(conn, "enable_load_extension"):
        return False
    try:
        import sqlite_vec

        conn.enable_load_extension(True)
        try:
            sqlite_vec.load(conn)
        finally:
            conn.enable_load_extension(False)
        return True
    except Exception:
        return False


class VectorTable:
    """Keep one embedding space per table, including after provider failure."""

    def __init__(
        self, conn: sqlite3.Connection, *, table: str, key: str, blob: str, vec_table: str,
        dim: int = VECTOR_DIM,
    ) -> None:
        self.conn = conn
        self.table = table
        self.key = key
        self.blob = blob
        self.vec_table = vec_table
        self.uses_sqlite_vec = _load_sqlite_vec(conn)
        self.providers = _providers(dim)
        self.provider = next(self.providers)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS embedding_metadata (
                table_name TEXT PRIMARY KEY, provider TEXT NOT NULL,
                embedding_dim INTEGER NOT NULL, vec_ready INTEGER NOT NULL
            )"""
        )
        self.embed([])

    def embed(self, texts: list[str]) -> list[list[float]]:
        while True:
            try:
                vectors = [self.provider.vector(text) for text in texts]
                self._sync()
                return vectors
            except _EmbeddingError:
                self.provider = next(self.providers)

    def _sync(self) -> None:
        stored = self.conn.execute(
            "SELECT provider, embedding_dim, vec_ready FROM embedding_metadata WHERE table_name = ?",
            (self.table,),
        ).fetchone()
        target = (self.provider.name, self.provider.dim, self.uses_sqlite_vec)
        if stored and tuple(stored) == target:
            return
        # A savepoint also works inside the ledger's caller-owned ingestion transaction.
        self.conn.execute("SAVEPOINT embedding_reindex")
        try:
            if not stored or tuple(stored)[:2] != target[:2]:
                rows = self.conn.execute(f"SELECT {self.key}, search_text FROM {self.table}").fetchall()
                self.conn.executemany(
                    f"UPDATE {self.table} SET {self.blob} = ? WHERE {self.key} = ?",
                    ((pack_vector(self.provider.vector(text)), key) for key, text in rows),
                )
            if self.uses_sqlite_vec:
                self.conn.execute(f"DROP TABLE IF EXISTS {self.vec_table}")
                self.conn.execute(
                    f"CREATE VIRTUAL TABLE {self.vec_table} USING vec0("
                    f"{self.key} TEXT PRIMARY KEY, embedding float[{self.provider.dim}])"
                )
                self.conn.execute(
                    f"INSERT INTO {self.vec_table} ({self.key}, embedding) "
                    f"SELECT {self.key}, {self.blob} FROM {self.table}"
                )
            self.conn.execute(
                "INSERT OR REPLACE INTO embedding_metadata VALUES (?, ?, ?, ?)",
                (self.table, *target),
            )
        except Exception:
            self.conn.execute("ROLLBACK TO embedding_reindex")
            raise
        finally:
            self.conn.execute("RELEASE embedding_reindex")


class HybridIndex:
    """RRF hybrid search combining SQLite FTS5 BM25 with cosine vector search."""

    def __init__(self, ledger: BiTemporalLedger, *, dim: int = VECTOR_DIM) -> None:
        self.ledger = ledger
        self._init_vector_store(dim)

    @property
    def dim(self) -> int:
        return self.vectors.provider.dim

    def _init_vector_store(self, dim: int) -> None:
        with self.ledger.write_lock:
            self.ledger.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS doc_vectors (
                    doc_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    vector_blob BLOB NOT NULL,
                    search_text TEXT NOT NULL
                )
                """
            )
            conn = self.ledger.conn
            if "search_text" not in {row["name"] for row in conn.execute("PRAGMA table_info(doc_vectors)")}:
                conn.execute("ALTER TABLE doc_vectors ADD COLUMN search_text TEXT")
                conn.execute(
                    """UPDATE doc_vectors SET search_text = COALESCE((
                        SELECT title || ' ' || summary || ' ' || raw_text FROM canonical_docs
                        WHERE canonical_docs.doc_id = doc_vectors.doc_id
                    ), title)"""
                )
            self.vectors = VectorTable(
                conn, table="doc_vectors", key="doc_id", blob="vector_blob", vec_table="doc_vec_ext", dim=dim,
            )
            self.uses_sqlite_vec = self.vectors.uses_sqlite_vec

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
        with self.ledger.write_lock:
            if not in_transaction:
                self.ledger.conn.execute("BEGIN IMMEDIATE")
            try:
                blob = pack_vector(self.vectors.embed([combined])[0])
                self.ledger.conn.execute(
                    """
                    INSERT OR REPLACE INTO doc_vectors (doc_id, event_id, title, vector_blob, search_text)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (doc_id, event_id, title, blob, combined),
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
        with self.ledger.write_lock:
            q_vec = self.vectors.embed([query])[0]
            if not any(q_vec):
                return []
            rows = self.ledger.conn.execute(
                "SELECT doc_id, event_id, title, vector_blob FROM doc_vectors"
            ).fetchall()
        scored: list[dict[str, Any]] = []
        for row in rows:
            d_vec = unpack_vector(row["vector_blob"], dim=len(q_vec))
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
