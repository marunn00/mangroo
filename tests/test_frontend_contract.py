"""Frontend/API contract, same-origin static guard, LLM cache, and parallel collect timeout."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
APP_ROOT = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService, create_stdlib_server  # noqa: E402
from mangroo.config import DEFAULT_LENSES_DIR  # noqa: E402
from mangroo.engine import lens_runner  # noqa: E402
from mangroo.engine.lens_runner import ModelNeutralAdapter, load_lens  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger  # noqa: E402

_SERVER_SRC = (SRC_DIR / "mangroo" / "api" / "server.py").read_text(encoding="utf-8")
_INDEX = (APP_ROOT / "index.html").read_text(encoding="utf-8")


def _request(base: str, path: str, *, method: str = "GET", payload: dict | None = None) -> tuple[int, bytes]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class TestFrontendContract(unittest.TestCase):
    def test_index_api_paths_exist_and_response_keys_match(self) -> None:
        # Catches a page call to an /api route the server does not implement, or a renamed response field.
        paths = sorted(set(re.findall(r"/api/[A-Za-z_]+", _INDEX)))
        self.assertTrue(paths, "index.html does not call /api")
        for path in paths:
            self.assertIn(path, _SERVER_SRC, path)

        service = MangrooService(db_path=Path(tempfile.mkdtemp()) / "contract.sqlite3")
        server = create_stdlib_server(service, host="127.0.0.1", port=0)
        server_thread_started = False
        try:
            import threading

            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            server_thread_started = True
            base = f"http://127.0.0.1:{server.server_address[1]}"

            status, raw = _request(base, "/api/health")
            self.assertEqual(status, 200)
            health = json.loads(raw)
            for key in ("status", "event_count"):
                self.assertIn(key, _INDEX)
                self.assertIn(key, health)

            status, raw = _request(base, "/api/collect", method="POST", payload={"offline": True})
            self.assertEqual(status, 200)
            collected = json.loads(raw)
            for key in ("status", "receipts", "ingested_docs"):
                self.assertIn(key, collected)
            self.assertGreater(collected["ingested_docs"], 0)

            status, raw = _request(base, "/api/briefing?lens=semi_sales&limit=10")
            self.assertEqual(status, 200)
            briefing = json.loads(raw)
            self.assertIn("items", briefing)
            self.assertIn("items", _INDEX)
            self.assertTrue(briefing["items"])
            item = briefing["items"][0]
            for key in ("event_id", "source"):
                self.assertIn(key, _INDEX)
                self.assertIn(key, item)

            status, raw = _request(
                base,
                "/api/feedback",
                method="POST",
                payload={
                    "event_id": item["event_id"],
                    "lens_id": "semi_sales",
                    "action": "important",
                    "client_seq": "contract-1",
                },
            )
            self.assertEqual(status, 200)
            feedback = json.loads(raw)
            self.assertIn("previous_state", feedback)
            self.assertIn("weight_delta", feedback["previous_state"])
            self.assertIn("previous_state", _INDEX)
            self.assertIn("weight_delta", _INDEX)

            status, raw = _request(
                base,
                "/api/events/"
                + urllib.parse.quote(item["event_id"], safe="")
                + "?as_of=2099-01-01T00:00:00Z",
            )
            self.assertEqual(status, 200)
            detail = json.loads(raw)
            self.assertIn("snapshot", detail)
            snap = detail["snapshot"]
            for key in ("valid_at", "ingested_at", "event_seq"):
                self.assertIn(key, _INDEX)
                self.assertIn(key, snap)
        finally:
            if server_thread_started:
                server.shutdown()
            server.server_close()
            service.close()

    def test_root_serves_index_and_blocks_env_traversal(self) -> None:
        # Catches a same-origin server that fails to serve the page, or that follows ../.env out of the tree.
        service = MangrooService(db_path=Path(tempfile.mkdtemp()) / "static.sqlite3")
        server = create_stdlib_server(service, host="127.0.0.1", port=0)
        import threading

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            status, raw = _request(base, "/")
            self.assertEqual(status, 200)
            page = (APP_ROOT / "index.html").read_bytes()
            self.assertEqual(raw, page)

            for blocked in ("/.env", "/../.env", "/assets/../../.env", "/src/mangroo/config.py", "/runtime/mangroo.db"):
                code, _body = _request(base, blocked)
                self.assertIn(code, (403, 404), blocked)
        finally:
            server.shutdown()
            server.server_close()
            service.close()

    def test_llm_cache_calls_provider_once_for_the_same_key(self) -> None:
        # Catches a cache miss that spends a second provider call on the same event, filing, and lens.
        ledger = BiTemporalLedger(":memory:")
        try:
            adapter = ModelNeutralAdapter(ledger, api_key="test-key", api_base="https://example.invalid/v1")
            lens = load_lens("semi_sales", lenses_dir=DEFAULT_LENSES_DIR)
            event = {
                "event_id": "evt-cache",
                "rcept_no": "20261222000001",
                "doc_id": "doc-cache",
                "title": "캐시 확인",
                "summary": "같은 공시",
                "body_text": "본문",
                "source": "dart",
                "is_correction": False,
            }
            calls = {"n": 0}
            original = lens_runner.safe_fetch_bytes

            def fake_fetch(url: str, **kwargs: object) -> bytes:
                calls["n"] += 1
                body = {"choices": [{"message": {"content": "한 줄 요약"}}]}
                return json.dumps(body).encode("utf-8")

            lens_runner.safe_fetch_bytes = fake_fetch
            try:
                first = adapter.summarize_event(event, lens, day_key="2026-12-22")
                second = adapter.summarize_event(event, lens, day_key="2026-12-22")
            finally:
                lens_runner.safe_fetch_bytes = original
            self.assertEqual(calls["n"], 1)
            self.assertEqual(first["brief"], second["brief"])
            self.assertEqual(first["brief"], "한 줄 요약")
        finally:
            ledger.close()

    def test_llm_cache_misses_when_the_same_filing_body_changes(self) -> None:
        # Catches a cache hit that returns the old summary after the filing text changes but rcept_no stays.
        ledger = BiTemporalLedger(":memory:")
        try:
            adapter = ModelNeutralAdapter(ledger, api_key="test-key", api_base="https://example.invalid/v1")
            lens = load_lens("semi_sales", lenses_dir=DEFAULT_LENSES_DIR)
            first_event = {
                "event_id": "evt-body",
                "rcept_no": "20261222000001",
                "title": "본문 변경",
                "summary": "같은 접수번호",
                "body_text": "처음 본문",
                "source": "dart",
            }
            revised = dict(first_event)
            revised["body_text"] = "정정된 본문"
            calls = {"n": 0}
            original = lens_runner.safe_fetch_bytes

            def fake_fetch(url: str, **kwargs: object) -> bytes:
                calls["n"] += 1
                body = {"choices": [{"message": {"content": f"요약 {calls['n']}"}}]}
                return json.dumps(body).encode("utf-8")

            lens_runner.safe_fetch_bytes = fake_fetch
            try:
                first = adapter.summarize_event(first_event, lens, day_key="2026-12-22")
                second = adapter.summarize_event(revised, lens, day_key="2026-12-22")
            finally:
                lens_runner.safe_fetch_bytes = original
            self.assertEqual(calls["n"], 2)
            self.assertEqual(first["brief"], "요약 1")
            self.assertEqual(second["brief"], "요약 2")
        finally:
            ledger.close()

    def test_prompt_body_keeps_head_and_tail_inside_4000_chars(self) -> None:
        # Catches an 80-page filing sent whole to the model, or a cap that drops the closing figures.
        ledger = BiTemporalLedger(":memory:")
        try:
            adapter = ModelNeutralAdapter(ledger, api_key="test-key", api_base="https://example.invalid/v1")
            lens = load_lens("semi_sales", lenses_dir=DEFAULT_LENSES_DIR)
            head = "H" * 2500
            middle = "MIDDLE_SHOULD_DROP"
            tail = "T" * 1500
            event = {
                "event_id": "evt-cap",
                "rcept_no": "20261222000002",
                "title": "긴 공시",
                "summary": "앞뒤만",
                "body_text": head + middle + tail,
                "source": "dart",
            }
            captured: dict[str, bytes] = {}
            original = lens_runner.safe_fetch_bytes

            def fake_fetch(url: str, **kwargs: object) -> bytes:
                data = kwargs.get("data")
                self.assertIsInstance(data, bytes)
                captured["data"] = data  # type: ignore[assignment]
                body = {"choices": [{"message": {"content": "잘린 요약"}}]}
                return json.dumps(body).encode("utf-8")

            lens_runner.safe_fetch_bytes = fake_fetch
            try:
                brief = adapter.summarize_event(event, lens, day_key="2026-12-22")
            finally:
                lens_runner.safe_fetch_bytes = original
            payload = json.loads(captured["data"].decode("utf-8"))
            user = payload["messages"][1]["content"]
            inner = user.split("\n", 1)[1].rsplit("\n", 1)[0]
            self.assertEqual(brief["brief"], "잘린 요약")
            self.assertEqual(len(inner), 4000)
            self.assertTrue(inner.startswith(head))
            self.assertTrue(inner.endswith(tail))
            self.assertNotIn("MIDDLE_SHOULD_DROP", inner)
        finally:
            ledger.close()

    def test_parallel_collect_degrades_only_the_timed_out_source(self) -> None:
        # Catches one slow source stalling the other two, or a timeout that is reported as success.
        service = MangrooService(db_path=Path(tempfile.mkdtemp()) / "parallel.sqlite3")
        rss_bytes = (APP_ROOT / "fixtures" / "rss_rehash.xml").read_bytes()
        dart_bytes = (APP_ROOT / "fixtures" / "dart_out_of_order.json").read_bytes()
        saved_env = {
            "OPENDART_API_KEY": os.environ.get("OPENDART_API_KEY"),
            "KONEPS_SERVICE_KEY": os.environ.get("KONEPS_SERVICE_KEY"),
        }
        os.environ["OPENDART_API_KEY"] = "test-key"
        os.environ["KONEPS_SERVICE_KEY"] = "test-key"

        def slow_dart(url: str, **kwargs: object) -> bytes:
            time.sleep(1.2)
            return dart_bytes

        def fast_koneps(url: str, **kwargs: object) -> bytes:
            return b'{"response":{"body":{"items":[]}}}'

        def fast_rss(url: str, **kwargs: object) -> bytes:
            return rss_bytes

        try:
            started = time.perf_counter()
            result = service.collect(
                offline=False,
                timeout=0.25,
                feed_urls=["https://example.com/official.xml"],
                fetchers={"dart": slow_dart, "koneps": fast_koneps, "rss": fast_rss},
            )
            elapsed = time.perf_counter() - started
            by_source = {row["source"]: row for row in result["receipts"]}
            self.assertLess(elapsed, 1.0)
            self.assertEqual(by_source["dart"]["status"], "degraded")
            self.assertIn("TimeoutError", by_source["dart"]["error"])
            self.assertEqual(by_source["koneps"]["status"], "ok")
            self.assertEqual(by_source["rss"]["status"], "ok")
            self.assertGreater(by_source["rss"]["count"], 0)
            self.assertGreater(result["ingested_docs"], 0)
        finally:
            service.close()
            for key, value in saved_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
