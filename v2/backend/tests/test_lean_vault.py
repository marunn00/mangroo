import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from v2.backend import lean_vault as vault


def vector(*values):
    result = np.zeros(384, dtype="<f4")
    result[:len(values)] = values
    return result


def record(rid, *values):
    return dict(id=rid, provider="출처", day="2026", title="공시", excerpt="시장 전망 " * 60,
                url="https://example.org/events", vector=vector(*values).tobytes())


class LeanVaultTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "자료?#.sqlite"

    def test_exact_sharing_without_losing_events_or_sources(self):
        rows = [record(17, 2), dict(record(40, 3), provider="다른 출처", day="2026-02-03"),
                dict(record(91, -2), excerpt="시장 전망 " * 60 + "\n")]
        vault.build(self.path, rows)
        for row in rows:
            self.assertEqual(vault.get(self.path, row["id"]),
                             {key: val for key, val in row.items() if key != "vector"})
        with self.assertRaises(KeyError):
            vault.get(self.path, 1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT count(*),sum(compressed) FROM texts").fetchone(), (3, 2))
            self.assertEqual(db.execute("SELECT title,excerpt FROM terms LIMIT 1").fetchone(), (None, None))
        self.assertEqual(vault.lexical(self.path, 'title:공시 AND "시장 전망"', 2), [17, 40])
        self.assertEqual(vault.lexical(self.path, "미공개", 10), [])
        self.assertEqual(vault.lexical(self.path, "공시", -1), [])

    def test_failure_does_not_publish_or_replace(self):
        good = record(5, 2)
        for url in ("file:///tmp/x", "https://news.naver.com/", "https://namu.wiki./a",
                    "https://mirror.example.org/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                vault.build(self.path, [good, dict(record(9, 1), url=url)])
            self.assertFalse(self.path.exists())
        with self.assertRaises(sqlite3.IntegrityError):
            vault.build(self.path, [good, good])
        vault.build(self.path, [good])
        with self.assertRaises(FileExistsError):
            vault.build(self.path, [])
        self.assertEqual(vault.load(self.path)[0].tolist(), [5])

    def test_role_query_uses_published_vectors_and_excludes_source(self):
        docs = [dict(record(i, 1), title="화물선 입항", excerpt=f"화물선 {i}호가 입항했다.",
                     url=f"https://example.org/{i}") for i in (1, 2)]
        vault.build(self.path, docs)
        retrieve = vault.prepare_roles(self.path)
        result = retrieve("화물선 입항", vector(1), docs[0]["url"])
        self.assertEqual({i: r["selected"] for i, r in result.items()}, {2: "ANCHOR"})

    def test_cosine_not_dot_and_signed_quantization(self):
        vault.build(self.path, [record(74, 4, 4), record(9, -3), record(35, 2), record(37, 5)])
        ids, matrix = vault.load(self.path)
        self.assertEqual(ids.tolist(), [9, 35, 37, 74])
        self.assertEqual(matrix.dtype, np.int8)
        self.assertEqual(matrix[:, :2].tolist(), [[-127, 0], [127, 0], [127, 0], [127, 127]])
        lookup = vault.prepare(ids, matrix)
        query = vector(2, 0.2)
        self.assertEqual(lookup(query, 9), [35, 37, 74, 9])
        self.assertEqual(vault.search(ids, matrix, query, 1), [35])
        self.assertEqual(lookup(-query, 2), [9, 74])
        self.assertEqual(lookup(query, 0), [])
        self.assertIs(type(lookup(query, 1)[0]), int)
        for bad in (vector(), vector(np.nan), query[:, None], query[:-1]):
            with self.assertRaises(ValueError):
                lookup(bad, 1)

    def test_bad_vectors_and_empty_corpus(self):
        for bad in (b"", vector().tobytes(), vector(np.inf).tobytes(), vector(np.nan).tobytes()):
            with self.assertRaises(ValueError):
                vault.build(self.path, [dict(record(1, 2), vector=bad)])
        vault.build(self.path, [])
        ids, matrix = vault.load(self.path)
        self.assertEqual(matrix.shape, (0, 384))
        self.assertEqual(vault.search(ids, matrix, vector(1), 10), [])
