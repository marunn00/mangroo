from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
LOCAL_TIMEOUT = 8
worker = ThreadPoolExecutor(1)


@lru_cache(maxsize=1)
def encoder(cache):
    from fastembed import TextEmbedding
    return TextEmbedding(MODEL,cache_dir=str(cache),threads=2,local_files_only=True)


def knn(conn,key,vector):
    import sqlite_vec
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
    finally:
        conn.enable_load_extension(False)
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS article_vec USING vec0(id TEXT PRIMARY KEY,embedding float[384] distance_metric=cosine)")
    blob = sqlite_vec.serialize_float32(vector)
    conn.execute("DELETE FROM article_vec WHERE id=?",(key,))
    conn.execute("INSERT INTO article_vec(id,embedding) VALUES (?,?)",(key,blob))
    hits = conn.execute("SELECT id,distance FROM article_vec WHERE embedding MATCH ? AND k=4 ORDER BY distance",(blob,)).fetchall()
    related = []
    for other,distance in hits:
        if other==key:
            continue
        row = conn.execute("SELECT json_extract(result,'$.article.title'),json_extract(result,'$.input') FROM v2_1 WHERE id=?",(other,)).fetchone()
        if row:
            related.append(dict(id=other,title=row[0],input=row[1],distance=distance))
    return related[:3]


def related_articles(key,article,runtime,db):
    cache = runtime/"fastembed"
    unavailable = dict(status="unavailable",model=MODEL,related=[])
    if not cache.exists():
        return unavailable
    def compute():
        vector = next(encoder(cache).embed([article["title"]+"\n"+article["text"][:1600]]))
        with db() as conn:
            return knn(conn,key,vector.tolist())
    job = worker.submit(compute)
    try:
        return dict(status="ready",model=MODEL,related=job.result(timeout=LOCAL_TIMEOUT))
    except Exception:
        job.cancel()
        return unavailable
