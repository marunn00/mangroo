"""Tests for deterministic AIS persistence, drift detection, and zero-leak export."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = APP_ROOT / "scripts" / "export_ais_pack.py"


class TestAisPersistencePack(unittest.TestCase):
    def test_json_snapshot_matches_live_repo_facts(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--skip-eval", "--json"],
            cwd=str(APP_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        snap = json.loads(proc.stdout)
        self.assertEqual(snap["project"], "mangroo")
        self.assertEqual(snap["registry"]["enabled"], 11)
        self.assertIn("naver_search", snap["registry"]["banned"])
        self.assertGreaterEqual(len(snap["api_routes"]), 10)
        self.assertEqual(len(snap["schema"]["extract_fields"]), 12)
        self.assertTrue(snap["frontend"]["exists"])
        # Env keys are exposed only as SET/EMPTY status, never raw values.
        for status in snap["oss_env"]["env_status"].values():
            self.assertIn(status, ("SET", "EMPTY"))

    def test_rendered_pack_contains_both_blocks_and_zero_leaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "AIS_PACK.md"
            subprocess.run(
                [sys.executable, str(SCRIPT), "--skip-eval", "--out", str(out)],
                cwd=str(APP_ROOT),
                capture_output=True,
                text=True,
                check=True,
            )
            text = out.read_text(encoding="utf-8")
            self.assertIn("[복붙 ①] AIS System Instructions", text)
            self.assertIn("[복붙 ②] 새 AIS 세션 첫 턴 부트스트랩", text)
            self.assertIn("Anti-Handroll Law", text)
            self.assertIn("프론티어 오픈소스·상용 서비스 즉시 부착 청사진", text)
            self.assertNotIn("/" + "Users/", text)

    def test_master_ssot_exists_and_has_no_personal_paths(self):
        ssot = APP_ROOT / "docs" / "MANGROO_MASTER_SSOT.md"
        self.assertTrue(ssot.is_file())
        content = ssot.read_text(encoding="utf-8")
        self.assertIn("11항목 AI Agent 정의서", content)
        self.assertIn("Tier 1 — Frontier Opt-In Layer", content)
        self.assertNotIn("/" + "Users/", content)


if __name__ == "__main__":
    unittest.main()
