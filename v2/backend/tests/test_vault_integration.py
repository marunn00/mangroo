import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from v2.backend import financial, journal_index as index, journal_search as journal, lean_vault, vectors


class PublicVault(unittest.TestCase):
    title = "해솔조선 화물선 운항 확대"
    original = "https://example.org/source"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(self.home/index.DB)))
        self.enterContext(patch.object(journal, "counter_matches", return_value=[]))
        encoder = self.enterContext(patch.object(vectors, "encoder")).return_value
        encoder.embed.side_effect = lambda texts, **_: (np.ones(384, dtype="<f4") for _ in texts)
        self.rows = [
            ("공개 사례", "2024-02-01", self.title+" 발표", "화물선 운항이 시작됐다.", self.original),
            ("기관 RSS", "2017-03-03", "해솔조선 화물선 운항", "화물선이 입항했다.", "https://example.org/a"),
            ("검색 발췌", "2022-05-05", "물류", "화물선이 늘면서 항만 수요가 늘었다.", "https://example.org/b"),
            ("기관 RSS", "2023-06-06", "시범 사업", "화물선은 시험 운항 중 접안에 실패했다.", "https://example.org/c"),
        ]
        accounts = []
        for year in range(2019, 2023):
            url = financial.FILING + f"{year+1}0301000001"
            self.rows.append(index.annual(accounts, "해솔조선", year, url, year*10**9, year*10**7))
        index.index(self.db, self.rows, self.home, accounts)

    def search(self):
        return journal.search(self.title, self.home, source_url="https://www.example.org/source/?utm_source=x")

    def test_roles_are_separate_from_evidence_and_existing_results(self):
        before = self.search()
        self.assertIsNone(before["roles"])
        index.publish_vault(self.home)
        result = self.search()
        for field in ("related", "timeline", "counter", "financial_statements"):
            self.assertEqual(result[field], before[field])
        self.assertEqual(result["period"], {"start":"2017-03-03", "end":"2024-02-01"})
        self.assertEqual(result["total"], len(self.rows))
        self.assertEqual([r["year"] for r in result["financial_statements"][0]["years"]], [2022, 2021, 2020])
        candidates = result["roles"]["candidates"]
        self.assertEqual([r["role"] for r in candidates], ["PINPOINT", "ANCHOR", "BRIDGE", "COUNTERWEIGHT"])
        self.assertEqual(result["roles"]["missing"], [])
        for row in candidates:
            self.assertTrue(row["reason"])
            self.assertNotIn("verdict", row)
            self.assertIn(tuple(row[k] for k in ("provider","day","title","excerpt","url")), self.rows)
            self.assertEqual(row["excerpt_sha256"], hashlib.sha256(row["excerpt"].encode()).hexdigest())
        for row in candidates + result["related"] + result["timeline"]:
            self.assertNotEqual(row["url"], self.original)
        self.assertEqual(journal.evidence(dict(title="화물선 운항", url=self.original), self.home), [])

    def test_public_records_only_and_idempotent_publication(self):
        with closing(sqlite3.connect(self.home/"v2.sqlite3")) as private:
            private.execute("CREATE TABLE records AS SELECT '사용자 자료' AS title")
        self.db.execute("CREATE TABLE notes AS SELECT '비공개 메모' AS title")
        with patch.object(vectors, "encoder", side_effect=AssertionError("재임베딩 불필요")):
            path = index.publish_vault(self.home)
            self.assertEqual(index.publish_vault(self.home), path)
        ids, _ = lean_vault.load(path)
        published = [lean_vault.get(path, i) for i in ids]
        self.assertCountEqual([tuple(r[k] for k in ("provider","day","title","excerpt","url"))
                               for r in published], self.rows)
        self.assertNotIn("사용자 자료", str(published))
        self.assertNotIn("비공개 메모", str(published))

    def test_new_generation_ignores_stale_roles_and_reports_gaps(self):
        old = index.publish_vault(self.home)
        self.assertEqual(self.search()["roles"]["missing"], [])
        provider, day, title, _, url = self.rows[3]
        index.index(self.db, [(provider, day, title, "화물선 시험 운항을 공지했다.", url)], self.home)
        interim = self.search()
        self.assertIsNone(interim["roles"])
        self.assertTrue(interim["timeline"])
        self.assertNotEqual(index.publish_vault(self.home), old)
        fresh = self.search()
        self.assertEqual(fresh["roles"]["missing"], ["COUNTERWEIGHT"])
        self.assertNotIn("접안에 실패", str(fresh))

    def test_mismatched_or_corrupt_copy_never_replaces_public_results(self):
        generation = self.db.execute("SELECT generation FROM revision").fetchone()[0]
        rows, target = index.public_snapshot(self.db, self.home, generation)
        lean_vault.build(target, [dict(id=i,provider=p,day=d,title=t,excerpt="다른 세대",url=u,vector=v)
                                  for i,p,d,t,e,u,v in rows])
        result = self.search()
        self.assertIsNone(result["roles"])
        self.assertNotIn("다른 세대", str(result))
        bad = self.home/"invalid.sqlite3"
        bad.write_bytes(b"invalid")
        bad.replace(target)
        self.assertIsNone(self.search()["roles"])
        self.assertEqual(self.search()["related"], result["related"])
