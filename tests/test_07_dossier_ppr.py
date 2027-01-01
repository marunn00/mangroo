"""Dossier golden rows, OpenDART shape mappers, and claim-graph PPR contracts."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors.dossier import (  # noqa: E402
    get_dossier,
    map_business_block,
    map_company_json,
    map_fnltt_singl_acnt,
)
from mangroo.storage.graph import ClaimGraph, calibrate_match, maxsim  # noqa: E402

_AXES = ("primary_source", "delta", "domain_match", "correction_risk")


class TestDossier(unittest.TestCase):
    def test_golden_lookup_shares_and_no_network(self) -> None:
        calls: list[str] = []

        def _refuse(*_args: object, **_kwargs: object) -> None:
            calls.append("urlopen")
            raise AssertionError("get_dossier must not touch the network")

        with mock.patch("urllib.request.urlopen", _refuse):
            by_code = get_dossier("00126380")
            by_name = get_dossier("  한빛반도체  ")
            other_code = get_dossier("00413046")
            other_name = get_dossier("청솔배터리소재")
            missing = get_dossier("없는회사")

        self.assertEqual(calls, [])
        assert by_code is not None and by_name is not None
        assert other_code is not None and other_name is not None
        self.assertEqual(by_code["corp_name"], "한빛반도체")
        self.assertEqual(by_name["stock_code"], "005939")
        self.assertEqual(other_code["corp_name"], "청솔배터리소재")
        self.assertEqual(other_name["corp_code"], "00413046")
        self.assertIsNone(missing)
        for row in (by_code, other_code):
            self.assertEqual(sum(seg["share_pct"] for seg in row["segments"]), 100)
            self.assertEqual(row["source"], "golden")

    def test_opendart_shapes_do_not_invent_amounts(self) -> None:
        company = map_company_json(
            {
                "corp_code": "00126380",
                "corp_name": "한빛반도체",
                "stock_code": "005939",
                "ceo_nm": "김한빛",
                "adres": "경기도 평택시",
                "hm_url": "https://example.test/hanbit",
            }
        )
        self.assertEqual(company["ceo_nm"], "김한빛")
        self.assertEqual(company["adres"], "경기도 평택시")
        self.assertIn("플립칩 패키지", company["products"])
        self.assertEqual(company["value_chain"]["suppliers"], ["기판·특수가스"])

        present = map_fnltt_singl_acnt(
            {
                "list": [
                    {
                        "account_nm": "매출액",
                        "thstrm_amount": "1450",
                        "bsns_year": "2026",
                        "reprt_code": "11011",
                    }
                ]
            }
        )
        self.assertEqual(
            present,
            [
                {
                    "account_nm": "매출액",
                    "thstrm_amount": "1450",
                    "bsns_year": "2026",
                    "reprt_code": "11011",
                }
            ],
        )
        absent = map_fnltt_singl_acnt(
            {"list": [{"account_nm": "영업이익", "bsns_year": "2026", "reprt_code": "11011"}]}
        )
        self.assertEqual(
            absent,
            [{"account_nm": "영업이익", "bsns_year": "2026", "reprt_code": "11011"}],
        )
        self.assertNotIn("thstrm_amount", absent[0])

        block = map_business_block(
            {
                "segments": [{"name": "전구체", "share_pct": 71}],
                "products": ["하이니켈 전구체"],
                "value_chain": {
                    "customers": ["양극재 업체"],
                    "competitors": ["국내 전구체 2사"],
                    "suppliers": ["니켈·리튬 원료"],
                },
                "backlog_note": "320억원 공급계약이며 품질 인증 통과가 전제다",
            }
        )
        self.assertEqual(block["products"], ["하이니켈 전구체"])
        self.assertEqual(block["backlog_note"], "320억원 공급계약이며 품질 인증 통과가 전제다")
        self.assertEqual(block["value_chain"]["customers"], ["양극재 업체"])


class TestClaimGraph(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "claims.sqlite3")
        self.graph = ClaimGraph(self.db_path)

    def tearDown(self) -> None:
        self.graph.close()
        self._tmp.cleanup()

    def test_supersession_direction_and_pagerank(self) -> None:
        self.graph.add_entity("topic", "topic", "평택 패키지 증설")
        self.graph.add_entity("old", "claim", "원공시")
        self.graph.add_entity("new", "claim", "기재정정")
        self.graph.add_edge("topic", "old", "ABOUT")
        self.graph.link_supersession("old", "new")

        row = self.graph.conn.execute(
            "SELECT src_id, dst_id, rel FROM claim_edges WHERE rel = 'SUPERSEDED_BY'"
        ).fetchone()
        self.assertEqual(row["src_id"], "old")
        self.assertEqual(row["dst_id"], "new")
        reverse = self.graph.conn.execute(
            "SELECT 1 FROM claim_edges WHERE src_id = 'new' AND dst_id = 'old'"
        ).fetchone()
        self.assertIsNone(reverse)

        other = sqlite3.connect(self.db_path)
        try:
            visible = other.execute("SELECT COUNT(*) FROM claim_edges").fetchone()
            self.assertEqual(visible[0], 2)
        finally:
            other.close()

        rank = self.graph.personalized_pagerank({"topic": 1.0})
        self.assertGreater(rank["new"], rank["old"])

    def test_maxsim_uses_best_member_not_mean(self) -> None:
        members = [["패키지", "증설"], ["무관", "단어", "셋"]]
        score = maxsim(["패키지", "증설"], members)
        cosines = []
        query = {"패키지", "증설"}
        for member in members:
            tokens = set(member)
            cosines.append(len(query & tokens) / (len(query) * len(tokens)) ** 0.5)
        self.assertEqual(score, max(cosines))
        self.assertGreater(score, sum(cosines) / len(cosines))
        self.assertAlmostEqual(score, 1.0)

    def test_blindspots_are_unread_distance_two(self) -> None:
        self.graph.add_edge("seed", "near", "CITES")
        self.graph.add_edge("near", "unread", "CITES")
        self.graph.add_edge("unread", "far", "CITES")
        found = self.graph.blindspots(["seed"], set())
        self.assertIn("unread", found)
        self.assertNotIn("seed", found)
        self.assertNotIn("near", found)
        self.assertNotIn("far", found)
        hidden = self.graph.blindspots(["seed"], {"unread"})
        self.assertNotIn("unread", hidden)
        self.assertNotIn("far", hidden)

    def test_calibrate_match_is_monotone(self) -> None:
        base = {name: 0.2 for name in _AXES}
        low = calibrate_match(base)
        self.assertEqual(set(low["axes"]), set(_AXES))
        self.assertEqual(low["calibrated_pct"], 20)
        for name in _AXES:
            bumped = dict(base)
            bumped[name] = 0.9
            high = calibrate_match(bumped)
            self.assertGreaterEqual(high["calibrated_pct"], low["calibrated_pct"])
        clamped = calibrate_match({name: 2.0 if name == "delta" else -1.0 for name in _AXES})
        self.assertEqual(clamped["axes"]["delta"], 1.0)
        self.assertEqual(clamped["axes"]["primary_source"], 0.0)


if __name__ == "__main__":
    unittest.main()
