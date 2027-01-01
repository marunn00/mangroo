"""Test 4: FIRE 2-hop cap, DeepTRACE quote enforcement, Lens <=300 tokens & quota, and 5-endpoint API E2E."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService, create_stdlib_server  # noqa: E402
from mangroo.config import (  # noqa: E402
    CONFIDENCE_CAP_PCT,
    DAILY_LLM_CALL_CAP,
    DEFAULT_FIXTURES_DIR,
    DEFAULT_LENSES_DIR,
    FETCH_TIMEOUT_SEC,
    MAX_FIRE_HOPS,
)
from mangroo.engine.lens_runner import (  # noqa: E402
    LensTokenLimitError,
    ModelNeutralAdapter,
    load_lens,
)
from mangroo.engine.verifier import FIREVerifier  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger  # noqa: E402


class TestVerifierLensApiE2E(unittest.TestCase):
    def test_fire_2hop_cap_and_deeptrace_forced_unverifiable(self) -> None:
        verifier = FIREVerifier()
        hop_calls: list[int] = []

        def _always_empty_followup(hop: int, claim: str) -> list[str]:
            hop_calls.append(hop)
            return ["관련 없는 배경 문장만 반환됨"]

        # Unmatched quote must NEVER become VERIFIED and must stop at MAX_FIRE_HOPS (2)
        res_unver = verifier.verify(
            claim="한빛반도체 9,999억원 투자",
            quotes=["투자금액은 9,999억원으로 확정"],
            source_texts=["한빛반도체는 평택 후공정 투자금액을 1,450억원으로 정정한다."],
            fetch_evidence=_always_empty_followup,
            initial_confidence_pct=99,
        )
        self.assertEqual(res_unver.verdict, "UNVERIFIABLE")
        self.assertEqual(res_unver.hops_used, MAX_FIRE_HOPS)
        self.assertEqual(hop_calls, [1, 2])
        self.assertLessEqual(res_unver.confidence_pct, CONFIDENCE_CAP_PCT)

        # Matching quote gets VERIFIED with confidence capped at CONFIDENCE_CAP_PCT (95)
        self.assertEqual(verifier.verify(claim="정정", quotes=["정정"], source_texts=["정정"]).verdict,
                         "UNVERIFIABLE")
        res_ok = verifier.verify(
            claim="1,450억원 정정",
            evidence_ids=["filing:correction"],
            quotes=["투자금액을 1,450억원으로 정정한다"],
            source_texts=["한빛반도체는 평택 후공정 투자금액을 1,450억원으로 정정한다."],
            initial_confidence_pct=100,
        )
        self.assertEqual(res_ok.verdict, "VERIFIED")
        self.assertEqual(res_ok.confidence_pct, CONFIDENCE_CAP_PCT)
        self.assertEqual(res_ok.hops_used, 0)

        # Conflicting amounts across two primary texts produce CONFLICT
        res_conflict = verifier.verify(
            claim="투자금액 확인",
            evidence_ids=["filing:original", "filing:correction"],
            quotes=["1,200억원"],
            source_texts=[
                "보도자료는 투자금액을 1,200억원으로 기재했다.",
                "정정공시는 투자금액을 1,450억원으로 기재했다.",
            ],
        )
        self.assertEqual(res_conflict.verdict, "CONFLICT")

    def test_lenses_token_limit_and_daily_llm_call_cap(self) -> None:
        for lens_id in ("semi_sales", "battery_job", "risk_auditor", "bio_research"):
            lens = load_lens(lens_id, lenses_dir=DEFAULT_LENSES_DIR)
            self.assertLessEqual(lens.token_count, 300, f"{lens_id} exceeded 300 tokens")
            self.assertGreaterEqual(len(lens.keywords), 1)

        with tempfile.TemporaryDirectory() as td:
            oversized = Path(td) / "too_big.md"
            oversized.write_text("---\nlens_id: too_big\nname: 초과\n---\n" + ("반도체 공시 " * 200), encoding="utf-8")
            with self.assertRaises(LensTokenLimitError):
                load_lens("too_big", lenses_dir=Path(td))

            ledger = BiTemporalLedger(Path(td) / "quota.sqlite3")
            try:
                day = "2026-12-22"
                for _ in range(DAILY_LLM_CALL_CAP):
                    allowed, _ = ledger.consume_llm_quota(day, cap=DAILY_LLM_CALL_CAP)
                    self.assertTrue(allowed)
                adapter = ModelNeutralAdapter(ledger, api_key="fake-key-for-cap-test")
                lens = load_lens("semi_sales", lenses_dir=DEFAULT_LENSES_DIR)
                brief = adapter.summarize_event(
                    {"title": "테스트", "summary": "요약", "body_text": "본문", "source": "dart"},
                    lens,
                    day_key=day,
                )
                self.assertEqual(brief["mode"], "quota_degraded")
                self.assertTrue(brief["degraded"])
            finally:
                ledger.close()

    def test_api_5_endpoints_e2e_and_feedback_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            service = MangrooService(
                db_path=Path(td) / "api.sqlite3",
                lenses_dir=DEFAULT_LENSES_DIR,
                fixtures_dir=DEFAULT_FIXTURES_DIR,
            )
            server = create_stdlib_server(service, host="127.0.0.1", port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"

            def _req(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
                data = json.dumps(body).encode("utf-8") if body is not None else None
                headers = {"Content-Type": "application/json"} if data is not None else {}
                req = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=headers)
                with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_SEC) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            try:
                # 1. GET /api/health
                code, health = _req("GET", "/api/health")
                self.assertEqual(code, 200)
                self.assertEqual(health["status"], "ok")
                self.assertEqual(health["journal_mode"], "wal")

                # 2. POST /api/collect (offline)
                code, col = _req("POST", "/api/collect", {"offline": True})
                self.assertEqual(code, 200)
                self.assertEqual(col["status"], "ok")
                self.assertEqual(len(col["receipts"]), 3)
                self.assertEqual(col["active_events"], 6)  # 2 DART + 1 KONEPS + 3 RSS (5->1 + 2)

                # 3. GET /api/briefing
                code, brief = _req("GET", "/api/briefing?lens=semi_sales&limit=10")
                self.assertEqual(code, 200)
                self.assertEqual(brief["lens"]["lens_id"], "semi_sales")
                self.assertEqual(brief["count"], 6)
                self.assertIn(brief["items"][0]["verification"]["verdict"], ("VERIFIED", "CONFLICT", "UNVERIFIABLE"))

                # 4. GET /api/events/{id}?as_of=...&valid_as_of=...
                dart_event_id = "dart:00126380:신규시설투자등"
                encoded_id = urllib.parse.quote(dart_event_id, safe="")
                code, cur_detail = _req("GET", f"/api/events/{encoded_id}")
                self.assertEqual(code, 200)
                self.assertEqual(cur_detail["event"]["latest_seq"], "20261220000412")
                self.assertGreaterEqual(cur_detail["diff"]["line_count"], 1)

                # Valid-time query on offline fixture
                code, past_valid = _req("GET", f"/api/events/{encoded_id}?valid_as_of=2026-12-19T00:00:00Z")
                self.assertEqual(code, 200)
                self.assertEqual(past_valid["mode"], "as_of")
                self.assertEqual(past_valid["snapshot"]["event_seq"], "20261218000105")
                self.assertEqual(past_valid["snapshot"]["facts"]["amount"], "1,200억원")

                # Bi-temporal HTTP test: retroactive valid_at (12/18) + future ingested_at (12/20)
                retro_ev = "dart:99999999:소급정정테스트"
                service.ledger.ingest_document(
                    {
                        "doc_id": "dart:20261218900001",
                        "source": "dart",
                        "external_id": "20261218900001",
                        "rcept_no": "20261218900001",
                        "event_id": retro_ev,
                        "event_seq": "20261218900001",
                        "title": "원공시",
                        "summary": "금액 500억원",
                        "raw_text": "금액 500억원",
                        "url": "https://dart.fss.or.kr/dsaf001/main.do?rcept_no=20261218900001",
                        "is_correction": False,
                        "published_at": "2026-12-18T08:15:00Z",
                        "facts": {"amount": "500억원"},
                    },
                    ingested_at="2026-12-18T08:20:00Z",
                )
                service.ledger.ingest_document(
                    {
                        "doc_id": "dart:20261220900002",
                        "source": "dart",
                        "external_id": "20261220900002",
                        "rcept_no": "20261220900002",
                        "event_id": retro_ev,
                        "event_seq": "20261220900002",
                        "title": "[기재정정]원공시",
                        "summary": "금액 700억원",
                        "raw_text": "금액 700억원",
                        "url": "https://dart.fss.or.kr/dsaf001/main.do?rcept_no=20261220900002",
                        "is_correction": True,
                        "published_at": "2026-12-18T09:00:00Z",
                        "facts": {"amount": "700억원"},
                    },
                    ingested_at="2026-12-20T09:35:00Z",
                )
                enc_retro = urllib.parse.quote(retro_ev, safe="")
                code, tx_1219 = _req("GET", f"/api/events/{enc_retro}?as_of=2026-12-19T00:00:00Z")
                self.assertEqual(code, 200)
                self.assertEqual(tx_1219["snapshot"]["facts"]["amount"], "500억원")
                code, tx_1221 = _req("GET", f"/api/events/{enc_retro}?as_of=2026-12-21T00:00:00Z")
                self.assertEqual(code, 200)
                self.assertEqual(tx_1221["snapshot"]["facts"]["amount"], "700억원")
                code, tx_combo = _req("GET", f"/api/events/{enc_retro}?as_of=2026-12-21T00:00:00Z&valid_as_of=2026-12-18T08:30:00Z")
                self.assertEqual(code, 200)
                self.assertEqual(tx_combo["snapshot"]["facts"]["amount"], "500억원")

                # 5. POST /api/feedback (previous_state for rollback + idempotent client_seq)
                fb_body = {
                    "event_id": dart_event_id,
                    "lens_id": "semi_sales",
                    "action": "important",
                    "client_seq": "seq-001",
                }
                code, fb1 = _req("POST", "/api/feedback", fb_body)
                self.assertEqual(code, 200)
                self.assertFalse(fb1["idempotent_replay"])
                self.assertEqual(fb1["previous_state"]["weight_delta"], 0.0)
                self.assertEqual(fb1["new_state"]["weight_delta"], 0.15)
                self.assertTrue(fb1["rollback_supported"])

                # Exact same client_seq must replay idempotently without double-incrementing
                code, fb2 = _req("POST", "/api/feedback", fb_body)
                self.assertEqual(code, 200)
                self.assertTrue(fb2["idempotent_replay"])
                self.assertEqual(fb2["new_state"]["weight_delta"], 0.15)

                # Pin adds +0.20 (-> 0.35), then revert restores previous_state (0.15)
                code, fb3 = _req("POST", "/api/feedback", {
                    "event_id": dart_event_id,
                    "lens_id": "semi_sales",
                    "action": "pin",
                    "client_seq": "seq-002",
                })
                self.assertEqual(code, 200)
                self.assertEqual(fb3["new_state"]["weight_delta"], 0.35)
                code, fb4 = _req("POST", "/api/feedback", {
                    "event_id": dart_event_id,
                    "lens_id": "semi_sales",
                    "action": "revert",
                    "client_seq": "seq-003",
                })
                self.assertEqual(code, 200)
                self.assertEqual(fb4["new_state"]["weight_delta"], 0.15)

                # Invalid limit must return 400 Bad Request, not 500
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    _req("GET", "/api/briefing?lens=semi_sales&limit=notanint")
                self.assertEqual(ctx.exception.code, 400)
            finally:
                server.shutdown()
                server.server_close()
                service.close()


if __name__ == "__main__":
    unittest.main()
