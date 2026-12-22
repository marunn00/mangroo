"""Cache invalidation, prompt cap, workbench APIs, and the public snapshot."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
APP_ROOT = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService, create_stdlib_server, is_loopback_host  # noqa: E402
from mangroo.config import MAX_PROMPT_BODY_CHARS  # noqa: E402
from mangroo.engine.lens_runner import cap_prompt_body  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger  # noqa: E402


def _request(base: str, path: str, *, method: str = "GET", payload: dict | None = None) -> tuple[int, bytes]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read()
        finally:
            exc.close()


class TestWorkbenchSnapshot(unittest.TestCase):
    def test_cache_key_misses_when_content_sha256_changes(self) -> None:
        # Catches a cache hit that returns the old summary after the filing body changes.
        ledger = BiTemporalLedger(":memory:")
        try:
            old_hash = "a" * 64
            new_hash = "b" * 64
            ledger.put_llm_cache("evt-1", "20261222000001", "lens", old_hash, {"brief": "옛 요약"})
            self.assertEqual(
                ledger.get_llm_cache("evt-1", "20261222000001", "lens", old_hash)["brief"],
                "옛 요약",
            )
            self.assertIsNone(ledger.get_llm_cache("evt-1", "20261222000001", "lens", new_hash))
        finally:
            ledger.close()

    def test_prompt_body_keeps_head_and_tail_inside_4000_chars(self) -> None:
        # Catches an 80-page filing sent whole, or a cap that drops the closing figures.
        body = ("가" * 2500) + ("중" * 800) + ("나" * 1500)
        capped = cap_prompt_body(body)
        self.assertGreater(len(body), MAX_PROMPT_BODY_CHARS)
        self.assertEqual(len(capped), MAX_PROMPT_BODY_CHARS)
        self.assertTrue(capped.startswith("가" * 2500))
        self.assertTrue(capped.endswith("나" * 1500))
        self.assertNotIn("중", capped)

    def test_xray_trace_and_reverse_amendment_are_loopback_only(self) -> None:
        # Catches a public host inserting a correction, or a trace/xray route that ignores the ledger.
        self.assertFalse(is_loopback_host("203.0.113.8"))
        self.assertTrue(is_loopback_host("127.0.0.1"))
        self.assertTrue(is_loopback_host("::1"))
        with tempfile.TemporaryDirectory() as td:
            service = MangrooService(db_path=Path(td) / "workbench.sqlite3")
            server = create_stdlib_server(service, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with self.assertRaises(PermissionError):
                    service.simulate_amendment({"order": "reverse"}, client_host="203.0.113.8")
                base = f"http://127.0.0.1:{server.server_address[1]}"
                status, raw = _request(base, "/api/collect", method="POST", payload={"offline": True})
                self.assertEqual(status, 200)
                status, raw = _request(base, "/api/briefing?lens=semi_sales&limit=5")
                self.assertEqual(status, 200)
                event_id = json.loads(raw)["items"][0]["event_id"]
                quoted = urllib.parse.quote(event_id, safe="")

                status, raw = _request(base, "/api/trace/" + quoted)
                self.assertEqual(status, 200, raw)
                trace = json.loads(raw)
                for key in ("rrf_score", "fts_match", "vec_score", "fire_hops", "deeptrace_quote", "cache_hit", "elapsed_ms"):
                    self.assertIn(key, trace)

                status, raw = _request(
                    base,
                    "/api/xray",
                    method="POST",
                    payload={"text": "한빛반도체는 평택 후공정 패키지 라인 증설에 1,200억원을 투자한다."},
                )
                self.assertEqual(status, 200, raw)
                xray = json.loads(raw)
                self.assertIn(xray["verdict"], {"VERIFIED", "UNVERIFIABLE", "CONFLICT"})
                self.assertIsInstance(xray["duplicate_pct"], int)
                self.assertIsInstance(xray["new_sentences"], list)
                self.assertIsInstance(xray["warnings"], list)
                self.assertTrue(xray["fenced"])

                status, raw = _request(base, "/api/xray", method="POST", payload={"url": "http://127.0.0.1/secret"})
                self.assertEqual(status, 400, raw)

                status, raw = _request(
                    base,
                    "/api/simulate/amendment",
                    method="POST",
                    payload={"event_id": event_id, "order": "reverse"},
                )
                self.assertEqual(status, 200, raw)
                amended = json.loads(raw)
                self.assertEqual(amended["order"], "reverse")
                self.assertTrue(amended["diff"]["changed"])
                self.assertLessEqual(amended["diff"]["line_count"], 3)
                self.assertIsNotNone(amended["before"])
                self.assertIsNotNone(amended["after"])
                self.assertNotEqual(amended["before"]["event_seq"], amended["after"]["event_seq"])
                self.assertEqual(amended["after"]["facts"]["amount"], "1,280억원")
                self.assertLess(amended["after"]["valid_at"], amended["before"]["valid_at"])
            finally:
                server.shutdown()
                server.server_close()
                service.close()

    def test_export_snapshot_is_json_without_private_markers(self) -> None:
        # Catches a snapshot that is not JSON, or that copies a home path or key into the public file.
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "snap.sqlite3"
            out_path = Path(td) / "live_snapshot.json"
            service = MangrooService(db_path=db_path)
            try:
                loaded = service.collect(offline=True)
                self.assertGreater(loaded["ingested_docs"], 0)
            finally:
                service.close()
            proc = subprocess.run(
                [
                    sys.executable,
                    str(APP_ROOT / "scripts" / "export_snapshot.py"),
                    "--db",
                    str(db_path),
                    "--out",
                    str(out_path),
                ],
                cwd=APP_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = out_path.read_text(encoding="utf-8")
            payload = json.loads(text)
            self.assertGreater(payload["event_count"], 0)
            self.assertTrue(payload["briefing"]["items"])
            self.assertIn("traces", payload)
            self.assertNotIn("/" + "Users/", text)
            self.assertNotIn("sk-", text)
            self.assertLessEqual(len(payload["events"]), 30)
