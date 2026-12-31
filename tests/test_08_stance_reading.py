"""Stance balance, offline reading cards, and the two new HTTP routes."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from unittest import mock

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService, create_stdlib_server  # noqa: E402
from mangroo.engine.more_reading import frontier_rank_score, recommend  # noqa: E402
from mangroo.engine.stance_balancer import balance  # noqa: E402

KNOWN_EVENT = "dart:00126380:신규시설투자등"


def _ids_for_epsilon() -> tuple[str, str]:
    picked: str | None = None
    skipped: str | None = None
    for index in range(500):
        event_id = f"probe-{index}"
        flag = zlib.crc32(event_id.encode()) % 100 < 15
        if flag and picked is None:
            picked = event_id
        if not flag and skipped is None:
            skipped = event_id
        if picked and skipped:
            break
    if picked is None or skipped is None:
        raise AssertionError("epsilon probes not found")
    return picked, skipped


def _get(base: str, path: str) -> tuple[int, dict]:
    req = urllib.request.Request(base + path, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestStanceReading(unittest.TestCase):
    def test_balance_three_stances_without_model_import(self) -> None:
        source = Path(balance.__code__.co_filename).read_text(encoding="utf-8")
        self.assertNotIn("lens_runner", source)
        self.assertNotIn("ModelNeutralAdapter", source)
        self.assertNotIn("openai", source)

        result = balance(
            [
                {"text": "수주 호재로 물량이 늘었다"},
                {"text": "공급계약은 체결했으나 단, 품질 인증 전에는 납품하지 않는다"},
                {"text": "금일 공시에 기재정정 내용을 올렸다", "source": "dart"},
            ]
        )
        self.assertEqual([row["stance"] for row in result["items"]], ["positive", "concern", "neutral"])
        self.assertEqual(result["items"][0]["label_ko"], "긍정·호재")
        self.assertEqual(result["items"][1]["label_ko"], "우려·반대")
        self.assertEqual(result["items"][2]["label_ko"], "중립·공시")
        self.assertIn("품질 인증", result["items"][1]["premise"])
        self.assertEqual(result["counts"], {"positive": 1, "concern": 1, "neutral": 1})
        self.assertAlmostEqual(sum(result["ratios"].values()), 1.0)
        self.assertIsNone(result["items"][0]["premise"])

    def test_frontier_rank_score_prefers_filing_over_seo(self) -> None:
        seo = frontier_rank_score("최고의 TOP 총정리", "클릭하면 대박")
        filing = frontier_rank_score("공시 실무 가이드", "수치와 사례")
        self.assertLess(seo, filing)

    def test_recommend_cards_weights_and_no_socket(self) -> None:
        picked, skipped = _ids_for_epsilon()

        def _boom(*_args: object, **_kwargs: object) -> bytes:
            raise AssertionError("network opened")

        with mock.patch("urllib.request.urlopen", _boom):
            intro_on = recommend({"event_id": picked, "title": "증설"}, lens="semi_sales", depth="입문")
            intro_off = recommend({"event_id": skipped, "title": "증설"}, lens="semi_sales", depth="입문")
            work = recommend({"event_id": skipped, "title": "증설"}, lens="semi_sales", depth="실무")

        for card_set in (intro_on, intro_off, work):
            self.assertEqual(set(card_set), {"wiki", "youtube", "blog", "highlight", "epsilon_pick", "weights"})
            self.assertTrue(card_set["wiki"]["offline"])
            self.assertIn("search_query=", card_set["youtube"]["url"])
            self.assertNotIn("watch?v=", card_set["youtube"]["url"])
            for key in ("wiki", "youtube", "blog"):
                reason = card_set[key]["reason_ko"]
                for banned in ("δ_format", "MaxSim", "CAMS", "SUPERSEDED_BY"):
                    self.assertNotIn(banned, reason)

        self.assertEqual(intro_on["weights"], {"wiki": 0.50, "youtube": 0.35, "blog": 0.15})
        self.assertGreater(intro_on["weights"]["wiki"], intro_on["weights"]["youtube"])
        self.assertGreater(intro_on["weights"]["youtube"], intro_on["weights"]["blog"])
        self.assertTrue(intro_on["epsilon_pick"])
        self.assertEqual(intro_on["highlight"], "youtube")
        self.assertFalse(intro_off["epsilon_pick"])
        self.assertEqual(intro_off["highlight"], "wiki")
        self.assertIn("개념 설명", intro_off["youtube"]["query"])
        self.assertEqual(work["weights"]["blog"], 0.50)
        self.assertIn("공시 읽는 법", work["youtube"]["query"])
        self.assertEqual(work["blog"]["url"], "https://opendart.fss.or.kr/guide/main.do")

    def test_stdlib_dossier_and_reading_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            service = MangrooService(db_path=Path(tmp) / "stance.sqlite3")
            server = create_stdlib_server(service, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                service.collect(offline=True)

                def _raise_llm(*_args: object, **_kwargs: object) -> dict:
                    raise AssertionError("llm called")

                service.llm.summarize_event = _raise_llm  # type: ignore[method-assign]

                code, health = _get(base, "/api/health")
                self.assertEqual(code, 200)
                self.assertEqual(health["status"], "ok")

                code, dossier = _get(base, "/api/dossier/00126380")
                self.assertEqual(code, 200)
                self.assertEqual(dossier["status"], "ok")
                self.assertIsInstance(dossier["dossier"], dict)

                encoded = urllib.parse.quote("한빛반도체")
                code, by_name = _get(base, "/api/dossier/" + encoded)
                self.assertEqual(code, 200)
                self.assertEqual(by_name["status"], "ok")

                code, missing = _get(base, "/api/dossier/00000000")
                self.assertEqual(code, 404)
                self.assertEqual(missing, {"error": "dossier not found"})

                event_path = "/api/reading/" + urllib.parse.quote(KNOWN_EVENT, safe="")
                code, reading = _get(base, event_path + "?lens=semi_sales&depth=" + urllib.parse.quote("입문"))
                self.assertEqual(code, 200)
                self.assertEqual(reading["status"], "ok")
                self.assertEqual(reading["event_id"], KNOWN_EVENT)
                self.assertEqual(reading["lens"], "semi_sales")
                self.assertEqual(reading["depth"], "입문")
                self.assertIn("stance", reading)
                self.assertIn("reading", reading)
                self.assertEqual(reading["reading"]["weights"]["wiki"], 0.50)

                code, absent = _get(base, "/api/reading/missing-event")
                self.assertEqual(code, 404)
                self.assertEqual(absent, {"error": "event not found"})
            finally:
                server.shutdown()
                server.server_close()
                service.close()


if __name__ == "__main__":
    unittest.main()
