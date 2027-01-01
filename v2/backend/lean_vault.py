"""한 번만 발행하는 공개 색인. user_version=1: 384차원 행별 대칭 int8."""
import os
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from . import hydrate, research, vectors


def _quantize(blob):
    vector = np.frombuffer(blob, dtype="<f4")
    if vector.size != 384 or not np.isfinite(vector).all() or not vector.any():
        raise ValueError("384차원의 유한한 영벡터 아닌 입력이 필요합니다.")
    # 행별 최대 절댓값으로 나누면 사전 L2 정규화의 배율도 소거된다.
    return np.rint((vector / np.abs(vector).max()) * 127).astype(np.int8).tobytes()


def _write(db, rows):
    db.executescript("""
        PRAGMA user_version=1;
        CREATE TABLE metadata(model TEXT NOT NULL);
        CREATE TABLE texts(id INTEGER PRIMARY KEY, compressed INTEGER, payload BLOB);
        CREATE TABLE records(id INTEGER PRIMARY KEY, provider TEXT, day TEXT,
                             title INTEGER, excerpt INTEGER, url TEXT, vector BLOB);
        CREATE VIRTUAL TABLE terms USING fts5(title, excerpt, content='', tokenize='unicode61');
    """)
    db.execute("INSERT INTO metadata VALUES (?)", (vectors.MODEL,))
    shared = {}

    def intern(text):
        if text not in shared:
            raw = text.encode("utf-8")
            packed = zlib.compress(raw)
            smaller = len(packed) < len(raw)
            shared[text] = db.execute("INSERT INTO texts(compressed,payload) VALUES (?,?)",
                                      (smaller, packed if smaller else raw)).lastrowid
        return shared[text]

    for row in rows:
        rid, url = row["id"], row["url"]
        if type(rid) is not int:
            raise ValueError("정수 ID가 필요합니다.")
        hydrate.validate(url)
        if research.mirror(url):
            raise hydrate.Rejected()
        title, excerpt = row["title"], row["excerpt"]
        db.execute("INSERT INTO records VALUES (?,?,?,?,?,?,?)",
                   (rid, row["provider"], row["day"], intern(title), intern(excerpt),
                    url, _quantize(row["vector"])))
        db.execute("INSERT INTO terms(rowid,title,excerpt) VALUES (?,?,?)", (rid, title, excerpt))


def build(path, rows):
    target = Path(path)
    if os.path.lexists(target):
        raise FileExistsError(target)
    with TemporaryDirectory(dir=target.parent) as stage:
        tmp = Path(stage) / "vault.sqlite"
        with closing(sqlite3.connect(tmp)) as db, db:
            _write(db, rows)
        tmp.chmod(0o444)
        os.link(tmp, target)


def _open(path):
    return closing(sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro&immutable=1", uri=True))


_RECORDS = """
    SELECT r.id,r.provider,r.day,t.compressed,t.payload,e.compressed,e.payload,r.url
    FROM records r JOIN texts t ON r.title=t.id JOIN texts e ON r.excerpt=e.id
"""


def _record(row):
    def decode(compressed, payload):
        return (zlib.decompress(payload) if compressed else payload).decode("utf-8")

    return dict(id=row[0], provider=row[1], day=row[2], title=decode(*row[3:5]),
                excerpt=decode(*row[5:7]), url=row[7])


def get(path, id):
    with _open(path) as db:
        row = db.execute(_RECORDS + " WHERE r.id=?", (int(id),)).fetchone()
    if row is None:
        raise KeyError(id)
    return _record(row)


def lexical(path, match, k):
    if k <= 0:
        return []
    with _open(path) as db:
        return [r[0] for r in db.execute(
            "SELECT rowid FROM terms WHERE terms MATCH ? ORDER BY rank,rowid LIMIT ?", (match, int(k)))]


def _load(db):
    if db.execute("PRAGMA user_version").fetchone() != (1,) or \
            db.execute("SELECT model FROM metadata").fetchall() != [(vectors.MODEL,)]:
        raise ValueError("색인 형식 또는 벡터 모델 불일치")
    count = db.execute("SELECT count(*) FROM records").fetchone()[0]
    ids = np.empty(count, dtype=np.int64)
    matrix = np.empty((count, 384), dtype=np.int8)
    for i, (rid, vector) in enumerate(db.execute("SELECT id,vector FROM records ORDER BY id")):
        if not isinstance(vector, bytes) or len(vector) != 384:
            raise ValueError("벡터 길이 불일치")
        ids[i] = rid
        matrix[i] = np.frombuffer(vector, dtype=np.int8)
    return ids, matrix


def load(path):
    with _open(path) as db:
        return _load(db)


def prepare_scores(ids, matrix):
    """원본 배열을 참조한다. 행당 4바이트의 역노름만 추가 보관하며 FP32 행렬은 복제하지 않는다."""
    if matrix.shape != (len(ids), 384) or matrix.dtype != np.int8:
        raise ValueError("ID별 384차원 int8 행렬이 필요합니다.")
    squared = np.einsum("ij,ij->i", matrix, matrix, dtype=np.float32)
    if not squared.all():
        raise ValueError("영벡터는 비교할 수 없습니다.")
    inverse = 1 / np.sqrt(squared)

    def score(query):
        query = np.asarray(query, dtype=np.float32)
        if query.shape != (384,) or not np.isfinite(query).all() or not query.any():
            raise ValueError("384차원의 유한한 영벡터 아닌 질의가 필요합니다.")
        unit = (query / np.linalg.norm(query.astype(np.float64))).astype(np.float32)
        scores = np.einsum("ij,j->i", matrix, unit, dtype=np.float32, casting="same_kind")
        scores *= inverse
        return scores

    return score


def prepare(ids, matrix):
    score = prepare_scores(ids, matrix)

    def lookup(query, k):
        if k <= 0 or not len(ids):
            return []
        return ids[np.argsort(-score(query), kind="stable")[:k]].tolist()

    return lookup


def search(ids, matrix, query, k):
    return prepare(ids, matrix)(query, k)


def prepare_roles(path, *, expected=None):
    from .role_vault import select

    with _open(path) as db:
        ids, matrix = _load(db)
        score = prepare_scores(ids, matrix)
        rows = [dict(_record(row), vector=vec) for row, vec in
                zip(db.execute(_RECORDS + " ORDER BY r.id"), matrix, strict=True)]
    if expected is not None:
        for row, original in zip(rows, expected, strict=True):
            if (tuple(row[k] for k in ("id","provider","day","title","excerpt","url")) != original[:-1]
                    or row["vector"].tobytes() != _quantize(original[-1])):
                raise ValueError("공개 색인과 역할 사본의 기록 불일치")

    def retrieve(title, query, exclude_url=None, *, exclude_ids=()):
        scores = dict(zip(ids.tolist(), score(query).tolist(), strict=True))
        choices = select(title, [r for r in rows if r["url"] != exclude_url and r["id"] not in exclude_ids], scores)
        return {key: item for key, item in choices.items() if item["selected"]}

    return retrieve
