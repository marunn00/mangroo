import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mangroo import config
from mangroo.api.server import MangrooService
from mangroo.collectors.dart import collect_dart, dart_health
from mangroo.collectors.registry import _CREATE_HEALTH


class LiveKeys(unittest.TestCase):
    def test_project_file_comments_quotes_and_environment_precedence(self):
        lines = """
            # ignored
            export   LLM_MODEL  =  "test # model" # note
            LLM_API_BASE = 'https://api.groq.com/openai/v1'
            OPENDART_API_KEY = ignored
            EXA_API_KEY = value # comment
            GROQ_API_KEY = 'unterminated
            LLM_API_KEY = ""
            PATH = ignored
        """
        env = {"OPENDART_API_KEY": "existing"}
        with patch.object(os, "environ", env), patch.object(Path, "is_file", return_value=True), \
             patch.object(Path, "is_symlink", return_value=False), \
             patch.object(Path, "read_text", autospec=True, return_value=lines) as read:
            config.load_live_keys()
            self.assertEqual(read.call_args.args[0], config.APP_ROOT / ".env")
        self.assertEqual(env, {
            "LLM_MODEL": "test # model", "LLM_API_BASE": "https://api.groq.com/openai/v1",
            "OPENDART_API_KEY": "existing", "EXA_API_KEY": "value",
        })

    def test_readiness_is_boolean_and_provider_specific(self):
        env = {"LLM_API_KEY": "gsk_" + "a" * 52, "OPENDART_API_KEY": "short", "EXA_API_KEY": " "}
        with patch.object(os, "environ", env):
            self.assertEqual(config.live_readiness(), {"llm_ready": False, "dart_ready": False, "exa_ready": False})
            env.update(LLM_API_BASE="https://api.groq.com/openai/v1",
                       OPENDART_API_KEY="b" * 40, EXA_API_KEY="c" * 32)
            self.assertEqual(config.live_readiness(), {"llm_ready": True, "dart_ready": True, "exa_ready": True})
            self.assertTrue(all(type(flag) is bool for flag in config.live_readiness().values()))


class DartDiagnostics(unittest.TestCase):
    @staticmethod
    def collect(payload):
        with patch("mangroo.collectors.http_gate.time.sleep"):
            return collect_dart(offline=False, api_key="d" * 40,
                                fetcher=lambda url, **kw: json.dumps(payload).encode())

    def test_api_errors_including_gate_blocked_020_are_safe_and_distinct(self):
        messages = set()
        for code in ("010", "011", "020", "100"):
            with self.subTest(code=code):
                receipt = self.collect({"status": code, "message": "crtfc_key=" + "d" * 40})
                self.assertEqual((receipt.status, receipt.dart_status), ("degraded", code))
                self.assertIn(code, receipt.error)
                self.assertNotIn("d" * 40, repr(receipt.to_dict()))
                self.assertTrue(receipt.dart_message)
                messages.add(receipt.dart_message)
        self.assertEqual(len(messages), 4)

    def test_invalid_response_and_transport_do_not_echo_parameters(self):
        for payload in ({"status": "d" * 40}, {"status": "000", "list": [{"rcept_no": "d" * 40}]}):
            receipt = self.collect(payload)
            self.assertEqual(receipt.status, "degraded")
            self.assertIsNone(receipt.dart_status)
            self.assertNotIn("d" * 40, repr(receipt))

        def timeout(url, **kw):
            raise TimeoutError("d" * 40)

        receipt = collect_dart(offline=False, api_key="d" * 40, fetcher=timeout)
        self.assertIn("TimeoutError", receipt.error)
        self.assertNotIn("d" * 40, repr(receipt))

    def test_live_receipts_update_legacy_ledger_but_fixtures_do_not(self):
        with patch.object(os, "environ", {}):
            service = MangrooService(db_path=":memory:")
            self.addCleanup(service.close)
            conn = service.ledger.conn
            self.assertEqual(dart_health(conn), {"dart_status": None, "dart_message": None})
            conn.execute(_CREATE_HEALTH)
            self.assertIsNone(dart_health(conn)["dart_status"])
            for code, status in (("000", "ok"), ("011", "degraded"), ("013", "ok")):
                payload = {"status": code, "list": []}
                if code == "013":
                    payload.update(message="조회된 공시가 없습니다.", list=[{}])
                receipt = self.collect(payload)
                with patch("mangroo.api.server.collect_sources", return_value=[receipt]):
                    result = service.collect(offline=False)["receipts"][0]
                self.assertEqual((result["dart_status"], result["status"], result["count"]), (code, status, 0))
                self.assertEqual(dart_health(conn), {"dart_status": code, "dart_message": result["dart_message"]})
            with patch("mangroo.api.server.collect_sources", return_value=[self.collect({"status": "010"})]):
                service.collect(offline=True)
            self.assertEqual(dart_health(conn), {"dart_status": "013", "dart_message": "조회된 공시가 없습니다."})
            self.assertEqual(tuple(conn.execute(
                "SELECT n_ok,n_fail,consecutive_failures FROM source_health WHERE source_id='dart'"
            ).fetchone()), (2, 1, 0))
