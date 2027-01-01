import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from export_ais_pack import collect_snapshot, render_pack, _render_playground_bundle
from export_snapshot import build_snapshot, write_snapshot
from hydrate_vault import hydrate
from mangroo.api.server import MangrooService, create_stdlib_server


class VaultPersistence(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / "ledger.sqlite3"

    def test_restart_and_atomic_snapshot(self):
        service = MangrooService(db_path=self.db)
        dest = self.root / "snapshot.json"
        try:
            counts = hydrate(service, dest, offline=True)
            self.assertGreater(counts["fingerprints"], 0)
            self.assertGreater(counts["doc_vectors"], 0)
            item = service.claims()["claims"][0]
            event_id = item["event_id"]
            service.post_read({"event_id": event_id})
            files = service.memory_view()
            read = service.claims(scope="read_only")
            self.assertTrue(read["claims"])
            self.assertEqual({c["event_id"] for c in read["claims"]}, {event_id})
            original = dest.read_bytes()
            with patch("export_snapshot.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    write_snapshot(json.loads(original), dest)
            self.assertEqual(dest.read_bytes(), original)
            self.assertNotIn("read_boundary", json.loads(original))
            history = service.ledger.get_event_history(event_id)
        finally:
            service.close()
        reopened = MangrooService(db_path=self.db)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.ledger.get_event_history(event_id), history)
        self.assertEqual(reopened.claims(scope="read_only"), read)
        self.assertEqual(reopened.memory_view(), files)
        self.assertEqual(dest.read_bytes(), original)

    def test_local_api_and_ephemeral_read(self):
        service = MangrooService(db_path=self.db)
        self.addCleanup(service.close)
        service.collect(offline=True)
        server = create_stdlib_server(service)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:%s/api/" % server.server_port

        def call(path, payload=None, **headers):
            req = Request(base + path, data=json.dumps(payload).encode() if payload is not None else None,
                          headers={"Content-Type": "application/json", **headers})
            with urlopen(req, timeout=5) as result:
                self.assertEqual(result.headers["Cache-Control"], "no-store")
                return json.load(result)

        before = call("memory")
        item = call("claims?scope=all&unfamiliarity=2")["claims"][0]
        payload = {"event_id": item["event_id"]}
        self.assertFalse(call("read", {**payload, "ephemeral": True})["recorded"])
        self.assertEqual(call("memory"), before)
        self.assertEqual(call("claims?scope=read_only")["claims"], [])
        self.assertTrue(call("read", payload)["recorded"])
        self.assertTrue(call("claims?scope=read_only")["claims"])
        for path, data, headers, status in (
            ("memory", {"filename": "../redlines.md", "entry_id": "1"}, {}, 400),
            ("read", payload, {"Origin": "https://example.org"}, 403),
            ("profile", None, {"Origin": "https://example.org"}, 403),
            ("profile", {"op_id": "foreign", "mood": "noir"}, {"Origin": "https://example.org"}, 403),
            ("briefing?profile=true", None, {"Origin": "https://example.org"}, 403),
            ("issues?scope=frontier", None, {"Origin": "https://example.org"}, 403),
            ("statements?scope=frontier", None, {"Origin": "https://example.org"}, 403),
            ("claims?scope=bad", None, {}, 400),
            ("claims?unfamiliarity=3", None, {}, 400),
        ):
            with self.assertRaises(HTTPError) as error:
                call(path, data, **headers)
            error.exception.close()
            self.assertEqual(error.exception.code, status)

    def test_live_export_excludes_offline_fixtures_without_removing_history(self):
        service = MangrooService(db_path=self.db)
        self.addCleanup(service.close)
        service.collect(offline=True)
        demo = service.claims()["claims"]
        self.assertTrue(demo)
        self.assertFalse(any(card["verified"] for card in demo))
        from mangroo.engine.pipeline import SourceReceipt
        doc = {"source": "rss", "event_id": "official", "event_seq": "1", "doc_id": "official:1",
               "url": "https://www.bok.or.kr/portal/news.rss", "title": "경제통계 공표 일정",
               "published_at": "2026-01-01T00:00:00Z", "authority_tier": "T1",
               "raw_text": "국민계정 통계의 분기별 공표 일정과 관련된 세부 사항을 안내합니다."}
        with patch("mangroo.api.server.collect_sources", return_value=[SourceReceipt("rss", "ok", [doc])]):
            service.collect(offline=False)
        snapshot = build_snapshot(service, live_only=True)
        for items in (snapshot["events"], snapshot["briefing"]["items"]):
            self.assertEqual([r["event_id"] for r in items], ["official"])
        self.assertTrue(service.ledger.get_event_history(demo[0]["event_id"]))
        self.assertTrue(service.claims("국민계정")["claims"][0]["verified"])

    def test_toggle_undo_restores_exact_state_once(self):
        service = MangrooService(db_path=self.db)
        self.addCleanup(service.close)
        post = service.post_feedback
        base = {"event_id": "a", "lens_id": "semi_sales"}
        post(dict(base, action="pin", client_seq="1"))
        prior = post(dict(base, action="important", client_seq="2"))["new_state"]
        cleared = post(dict(base, action="revert", client_seq="3"))
        self.assertEqual(cleared["previous_state"], prior)
        undo = dict(base, action="restore", restore_seq="3", client_seq="4")
        self.assertEqual(post(undo)["new_state"], prior)
        self.assertTrue(post(undo)["idempotent_replay"])
        with self.assertRaises(ValueError):
            post(dict(undo, client_seq="5"))
        self.assertEqual(service.ledger.get_feedback_delta("a", "semi_sales"), prior["weight_delta"])

    def test_verbatim_in_both_exports(self):
        original = (ROOT / "docs" / "DECISION_LOG_VERBATIM.md").read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(),
                         "de576c42aff11a1b6608e71358b9464071fef329e9d931cc4ca468bd9aca95cb")
        snap = collect_snapshot(ROOT, run_eval=False)
        for pack in (render_pack(snap), _render_playground_bundle(ROOT, snap)):
            self.assertEqual(pack.encode().count(original), 1)
