import logging
import sqlite3
from concurrent.futures import TimeoutError
from threading import Lock

from .dispatch import _press_db, _terms, search_press
from .research import ALIASES
from . import synthesize
from .vectors import LOCAL_TIMEOUT, MODEL, encoder, worker


_lock = Lock()
_batch = 32
_aliases = {**ALIASES, "이자율": "금리"}


def concepts(text):
    terms = _terms(text)
    for alias, name in _aliases.items():
        if alias.casefold() in terms or name.casefold() in terms:
            terms.update((alias.casefold(), name.casefold()))
    return terms


def index_press():
    cache = synthesize.RUNTIME / "fastembed"
    if not cache.exists() or not _lock.acquire(blocking=False):
        return
    try:
        with _press_db() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS press_vectors(
                url_key TEXT PRIMARY KEY, model TEXT NOT NULL, vector BLOB NOT NULL)""")
            rows = conn.execute("""SELECT p.url_key,p.title,p.excerpt FROM press p
                LEFT JOIN press_vectors v ON p.url_key=v.url_key AND v.model=?
                WHERE v.url_key IS NULL ORDER BY p.date DESC""", (MODEL,)).fetchall()
        for offset in range(0, len(rows), _batch):
            chunk = rows[offset:offset + _batch]
            texts = [f"{title}\n{excerpt}" for _, title, excerpt in chunk]
            embeddings = encoder(cache).embed(texts, batch_size=_batch)
            records = [(row[0], MODEL, vector.astype("<f4").tobytes())
                       for row, vector in zip(chunk, embeddings, strict=True)]
            with _press_db() as conn:
                conn.executemany("INSERT OR REPLACE INTO press_vectors VALUES (?,?,?)", records)
    except Exception:
        logging.getLogger(__name__).exception("의미 색인 갱신 실패. 단어 검색은 계속 사용할 수 있습니다.")
    finally:
        _lock.release()


def nearest(query, limit, through=None):
    import numpy as np
    cache = synthesize.RUNTIME / "fastembed"
    if not cache.exists():
        return [], 0
    with _press_db() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='press_vectors'").fetchone():
            return [], 0
        rows = conn.execute("""SELECT p.rowid,v.vector,p.title,p.excerpt FROM press_vectors v JOIN press p USING(url_key)
            WHERE v.model=? AND (? IS NULL OR p.date_day<=?) ORDER BY p.rowid""",
                            (MODEL, through, through)).fetchall()
        if not rows:
            return [], 0
        indexed = len(rows)
        anchors = concepts(query)
        rows = [r for r in rows if any(word in (r[2]+" "+r[3]).casefold() for word in anchors)]
        if not rows:
            return [], indexed
        vector = next(encoder(cache).embed([query]))
        matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(len(rows), -1)
        scores = (matrix @ vector) / (np.linalg.norm(matrix, axis=1) * np.linalg.norm(vector))
        ids = [rows[i][0] for i in np.argsort(-scores, kind="stable")[:limit]]
        records = {r["rowid"]: dict(r) for r in conn.execute(
            f"SELECT rowid,title,url,publisher,date_day AS date,excerpt,reason FROM press WHERE rowid IN ({','.join('?' * len(ids))})", ids)}
        return [{k: v for k, v in records[i].items() if k != "rowid"} for i in ids], indexed


def related_press(query, limit, through=None):
    exact = search_press(query, limit, through=through)
    if not query.strip():
        return exact
    job = worker.submit(nearest, query, limit, through)
    try:
        similar, indexed = job.result(timeout=LOCAL_TIMEOUT)
    except (TimeoutError, ImportError, OSError, ValueError, RuntimeError, sqlite3.Error):
        job.cancel()
        similar, indexed = [], 0
    if not indexed:
        return dict(exact, indexed=0)
    # Reciprocal rank fusion combines ranks, not incomparable BM25 and cosine scores.
    by_url = {}
    scores = {}
    for hits in (exact["items"], similar):
        for rank, item in enumerate(hits, 1):
            url = item["url"]
            by_url[url] = item
            scores[url] = scores.get(url, 0) + 1 / (60 + rank)
    exact_urls = {row["url"] for row in exact["items"]}
    ordered = sorted(by_url, key=lambda url: (url in exact_urls, scores[url]), reverse=True)[:limit]
    return dict(exact, indexed=indexed, items=[by_url[url] for url in ordered])


if __name__ == "__main__":
    index_press()
    with _press_db() as db:
        print(db.execute("SELECT count(*) FROM press_vectors JOIN press USING(url_key) WHERE model=?", (MODEL,)).fetchone()[0])
