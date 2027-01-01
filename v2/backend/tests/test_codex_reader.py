import asyncio
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from v2.backend import api, codex_reader, synthesize


class ReaderTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(synthesize, "RUNTIME", Path(directory)))
        origin = "http://127.0.0.1"
        self.client = self.enterContext(TestClient(api.app, base_url=origin, headers={"origin": origin},
                                                   client=("127.0.0.1", 1234)))
        self.body = dict(id="a"*64, claim="공원은 매일 연다.", source_index=1,
                         url="https://example.org", excerpt="월요일은 휴무입니다.", mode="brief")
        article = dict(id=self.body["id"], claims=[{"text": self.body["claim"]}],
                       sources=[{"url": self.body["url"], "text": "공지: " + self.body["excerpt"]}])
        with synthesize.db() as conn:
            conn.execute("INSERT INTO v2_1 VALUES(?,?,0)", (article["id"], json.dumps(article)))
        self.path = "/api/v2/codex/review"

    def test_only_local_and_saved_passages_reach_model(self):
        with patch.object(codex_reader, "generate") as generate:
            response = self.client.post(self.path, json=self.body, headers={"origin": "http://localhost:2"})
            self.assertEqual(response.status_code, 403)
            for changed in ({"claim": "다른 주장"}, {"excerpt": "다른 구절"}, {"source_index": 2},
                            {"url": "https://example.org/other"}, {"id": "b"*64}):
                self.assertEqual(self.client.post(self.path, json=self.body | changed).status_code, 409)
            generate.assert_not_called()

    def test_only_exact_quote_returns_and_never_changes_verdict(self):
        result = dict(observation="매일 열지 않습니다.", quote="없는 인용", question="공휴일에는 여나요?")

        @asynccontextmanager
        async def process(*args):
            proc = AsyncMock(returncode=0)
            proc.communicate.return_value = (json.dumps(result).encode(), None)
            yield proc

        with patch.object(codex_reader, "session_config", return_value=[]), patch.object(codex_reader, "process", process):
            self.assertEqual(self.client.post(self.path, json=self.body).status_code, 502)
            result["quote"] = self.body["excerpt"]
            for mode in ("brief", "challenge"):
                response = self.client.post(self.path, json=self.body | {"mode": mode})
                self.assertEqual(response.json(), {**result, "mode": mode})
                self.assertEqual(response.headers["cache-control"], "no-store")
        with synthesize.db() as conn:
            row = conn.execute("SELECT result,viewed FROM v2_1").fetchone()
            self.assertEqual(json.loads(row[0])["claims"], [{"text": self.body["claim"]}])
            self.assertEqual(row[1], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM usage").fetchone()[0], 0)

    def test_deadline_cancels_model(self):
        stopped = []

        async def blocked(_):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(True)

        with patch.object(codex_reader, "generate", blocked), patch.object(codex_reader, "REVIEW_SECONDS", 0.2):
            self.assertEqual(self.client.post(self.path, json=self.body).status_code, 504)
        self.assertEqual(stopped, [True])

    def test_status_returns_no_account_details_when_disconnected(self):
        with patch.object(codex_reader, "session_config", side_effect=FileNotFoundError()):
            self.assertEqual(self.client.get("/api/v2/codex/status").json(), {"ready": False, "sdk": False})
