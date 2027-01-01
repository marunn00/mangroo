import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from v2.backend import api, library, synthesize


class LibraryTest(unittest.TestCase):
    def setUp(self):
        runtime = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(synthesize, "RUNTIME", runtime))
        origin = "http://127.0.0.1"
        self.collect = self.enterContext(patch.object(library.dispatch, "collect"))
        self.client = self.enterContext(TestClient(api.app, base_url=origin, headers={"origin":origin},
                                                   client=("127.0.0.1", 8000)))
        self.key = json.loads(library.SNAPSHOT.read_text())["analyses"][0]["id"]
        self.path = "/api/v2/library"
        self.body = dict(article_id=self.key, sample=True, saved=True)

    def change(self, path, **fields):
        response = self.client.post(self.path + path, json=fields)
        self.assertEqual(response.status_code, 200, response.text[:160])
        return response.json()["folders"]

    def test_same_device_and_existing_article_only(self):
        other = self.client.post(self.path+"/folders", json=dict(name="예시"), headers={"origin":"https://example.org"})
        self.assertEqual(other.status_code, 403)
        self.change("/folders", name="예시")
        self.assertEqual(self.client.post(self.path+"/1/save", json=self.body | {"sample":False}).status_code, 404)
        self.assertEqual(self.client.post(self.path+"/1/refresh", json={}).status_code, 422)
        self.collect.assert_not_called()

    def test_morning_only_enabled_folders_and_one_run_per_day(self):
        self.change("/folders", name=" 예시 ")
        self.change("/folders", name="예시")
        self.change("/folders", name="나중에")
        self.change("/1/save", **self.body)
        self.change("/1/save", **self.body)
        self.change("/2/save", **self.body)
        self.change("/1/daily", enabled=True)
        item = dict(article_id=self.key, title="후속 발표", url="https://example.org/story",
                    published_at="2026-12-30", reason="후속 후보", outlet="예시")
        self.collect.return_value = dict(items=[item], checked=["예시"], failed=["연결 실패"])
        morning = datetime(2026,12,31,7,tzinfo=library.SEOUL)
        library.refresh(now=morning-timedelta(seconds=1))
        self.collect.assert_not_called()
        library.refresh(now=morning)
        library.refresh(now=morning+timedelta(hours=1))
        self.collect.assert_called_once()
        library.refresh(now=morning+timedelta(days=1))
        self.assertEqual(self.collect.call_count,2)
        first, second = self.client.get(self.path).json()["folders"]
        self.assertEqual(len(first["articles"]),1)
        self.assertEqual(len(first["news"]),1)
        news = first["news"][0]
        self.assertEqual(news["url_key"],json.dumps(library.dispatch.url_key(item["url"]+"?utm_source=rss")))
        self.assertEqual(news["url"],item["url"])
        self.assertEqual(first["failed"],["연결 실패"])
        self.assertFalse(second["news"])
        first, second = self.change("/1/save", **(self.body | {"saved":False}))
        self.assertFalse(first["articles"] or first["news"])
        self.assertEqual(len(second["articles"]),1)
