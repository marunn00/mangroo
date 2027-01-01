import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from v2.backend import api, journal_index as index, journal_search as journal, synthesize, vectors


class Journal(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(synthesize,"RUNTIME",self.home))
        self.conn = self.enterContext(closing(sqlite3.connect(self.home/index.DB)))
        encoder = self.enterContext(patch.object(vectors,"encoder")).return_value
        encoder.embed.side_effect = lambda texts,**_: (np.ones(384,dtype="f")/np.sqrt(384) for _ in texts)
        self.rows = [("공개 사례", "2020-03-01", "가상장비 매출", "매출은 10% 늘었다.", "https://example.org/old"),
                     ("공개 사례", "2021-01-01", "[정정] 가상장비 매출", "매출은 2% 늘었다.", "https://example.org/new")]
        self.write(self.rows)

    def write(self,rows):
        index.index(self.conn,rows,self.home)

    def test_correction_first_and_origin_boundary(self):
        client = TestClient(api.app,base_url="http://127.0.0.1",client=("127.0.0.1",1234))
        body = {"input":"가상장비","mode":"claim"}
        self.assertEqual(client.post("/api/v2/journal",json=body).status_code,403)
        data = client.post("/api/v2/journal",json=body,headers={"origin":"http://127.0.0.1"}).json()
        self.assertTrue(data["related"][0]["correction"])
        self.assertEqual([r["day"] for r in data["timeline"]],["2020-03-01","2021-01-01"])
        self.assertFalse(data["counter"])
        self.assertIsNone(journal.search("가상기차",self.home))

    def test_incremental_reindex_and_isolation(self):
        before = journal.search("가상장비",self.home)
        self.write(self.rows + [(*self.rows[0][:2],host,"",f"https://{host}/x")
                                for host in ("news.naver.com","namu.wiki","mirror.test","collector.com.tr")])
        self.assertEqual(self.conn.execute("SELECT generation FROM revision").fetchone()[0],1)
        self.conn.execute("BEGIN IMMEDIATE")
        self.assertEqual(journal.search("가상장비",self.home)["related"],before["related"])
        self.conn.rollback()
        self.write([(*self.rows[1][:2],"다른이슈","교체한 자료",self.rows[1][-1])])
        self.assertEqual(journal.search("다른이슈 교체",self.home)["related"][0]["title"],"다른이슈")
        self.assertEqual(len(journal.search("가상장비",self.home)["related"]),1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM terms").fetchone()[0],2)
        self.assertFalse((self.home/"v2.sqlite3").exists())
