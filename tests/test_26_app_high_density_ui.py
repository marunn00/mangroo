"""High-density Korean desk: live briefing, facts, storm, and profile switches."""

from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app.html"


class TestHighDensityDesk(unittest.TestCase):
    def setUp(self) -> None:
        self.html = APP.read_text(encoding="utf-8")
        self.script = re.findall(r"<script>([\s\S]*?)</script>", self.html)[-1]

    def test_inline_script_parses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "desk.js"
            js.write_text(self.script, encoding="utf-8")
            proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_live_briefing_asks_for_fifty_real_rows_first(self) -> None:
        self.assertIn("const BRIEFING_LIMIT = 50;", self.script)
        live = self.script.find('liveParams.set("live_only", "1")')
        fallback = self.script.find("if (!liveRows.length && (liveFailed || !keepEmpty))")
        self.assertGreater(live, 0)
        self.assertGreater(fallback, live)
        self.assertIn("String(BRIEFING_LIMIT)", self.script)

    def test_facts_are_bullets_and_source_doc_is_a_link(self) -> None:
        bullets = self.script[self.script.find("function factBullets"):self.script.find("function sourceDocText")]
        self.assertIn("facts.bullets", bullets)
        self.assertNotIn("source_doc", bullets)
        self.assertIn("publicHttpUrl(sourceDocText(raw))", self.script)
        today = self.script[self.script.find("function renderToday"):self.script.find("function getDossier")]
        self.assertEqual(today.count("data-analyze-event"), 1)
        self.assertIn("linkEl(ev.url", today)
        self.assertIn("ev-facts", today)
        self.assertIn("matchMeasured", today)
        self.assertNotIn("_displayPct", today)

    def test_desk_selectors_storm_and_meter(self) -> None:
        for token in (
            'id="vizWarning"',
            'id="vizDomainStack"',
            'id="deskSwitches"',
            'aria-label="호흡"',
            'aria-label="건조함"',
            'aria-label="신호"',
            'aria-label="낯섦"',
            'id="llmMeterCount">모름',
            'id="stormDesk"',
            'id="stormPersonas"',
            'id="stormInterview"',
            'id="stormToc"',
            'id="stormArticle"',
            'id="stormCams"',
            'id="stormRefresh"',
            'id="stormDownload"',
            'id: "mbaWiki"',
            'data-mob-tab="today"',
            'data-mob-tab="analyze"',
            'data-mob-tab="xray"',
            "function smoke_dom",
            '"/api/storm"',
            '"/api/storm/"',
            "postJson(\"/api/storm\"",
            "스냅샷에 있는 예시 분석입니다.",
            "표시할 심층 보고서가 없습니다.",
            "storm_dossiers",
            "data-theme=\"night\"",
            "data-mood=\"paper\"",
            "const DESK_SWITCH_MS = CHIP_PRESS_MS;",
            "const STORM_REFRESH_MS = 0;",
            "overflow-x:clip",
            "minmax(0,1fr)",
        ):
            self.assertIn(token, self.html, token)
        self.assertNotIn("STORM_SEED", self.script)
        self.assertNotIn("stormFromSamples", self.script)
        self.assertNotIn("cams_match_rate: 1", self.script)
        adopt = self.script[self.script.find("function adoptStorm"):self.script.find("async function loadStorm")]
        self.assertNotIn("sample_analyses", adopt)
        self.assertNotIn("merged", adopt)
        live = self.script[self.script.find("async function loadStorm"):self.script.find("function stormBySlug")]
        self.assertLess(live.find('"/api/storm"'), live.find("storm_dossiers"))


if __name__ == "__main__":
    unittest.main()
