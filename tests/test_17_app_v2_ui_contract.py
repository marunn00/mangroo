"""Contract tests for app.html Mac 3-Zone x 4-Tab v2 UI, vendored OSS, and sw.js precache."""

from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]


class TestAppV2UiContract(unittest.TestCase):
    def setUp(self) -> None:
        self.html = (APP_ROOT / "app.html").read_text(encoding="utf-8")
        self.sw = (APP_ROOT / "sw.js").read_text(encoding="utf-8")

    def test_inline_js_and_sw_syntax_valid_with_node(self) -> None:
        scripts = re.findall(r"<script>([\s\S]*?)</script>", self.html)
        self.assertTrue(scripts, "app.html must contain an inline <script> block")
        with tempfile.TemporaryDirectory() as tmp:
            js_file = Path(tmp) / "app-inline.js"
            js_file.write_text(scripts[-1], encoding="utf-8")
            proc_app = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True, check=False)
            self.assertEqual(proc_app.returncode, 0, proc_app.stderr)
        proc_sw = subprocess.run(["node", "--check", str(APP_ROOT / "sw.js")], capture_output=True, text=True, check=False)
        self.assertEqual(proc_sw.returncode, 0, proc_sw.stderr)

    def test_four_tabs_three_zone_cmdk_and_local_vendors(self) -> None:
        for token in (
            "오늘의 망루",
            "기업 · 산업 A-Z",
            "관계 · 사각지대 지도",
            "즉석 X-Ray · 렌즈 비교",
            "--rail-w:220px",
            "--insp-w:340px",
            '<dialog id="cmdDialog"',
            "./assets/vendor/echarts.min.js",
            "./assets/vendor/fuse.min.js",
            "./assets/vendor/lucide.min.js",
            "renderSvgMapFallback",
            "UNDO_GRACE_MS = 4500",
            "SETTLE_MS = 65",
            "AMENDMENT_IMPACT_FRAMES = 2",
            "INSTANT_FEEDBACK_MS = 100",
            "SW_SNAPSHOT_TIMEOUT_MS = 2800",
        ):
            self.assertIn(token, self.html, token)
        # Never use external CDN scripts or root body { filter }
        self.assertNotIn("https://cdn.jsdelivr.net", self.html)
        self.assertNotRegex(self.html, r"body\s*\{[^}]*filter\s*:")

    def test_all_12_unified_extract_fields_wired(self) -> None:
        for field in (
            "provenance_hops",
            "stance_gate",
            "stance_polarity",
            "neutral_bucket",
            "framing_axis",
            "hidden_premise",
            "stakeholders",
            "omissions",
            "half_life",
            "polarity_x",
            "intensity_y",
            "pragmatic_warning",
        ):
            self.assertIn(field, self.html, f"missing extract field {field}")

    def test_internal_debug_keys_hidden_inside_details_only(self) -> None:
        # Inspect static body markup excluding <script>, <style>, and <details>...</details>
        body = re.search(r"<body[\s\S]*?</body>", self.html)
        self.assertIsNotNone(body)
        visible_markup = re.sub(r"<script[\s\S]*?</script>", "", body.group(0))
        visible_markup = re.sub(r"<details[\s\S]*?</details>", "", visible_markup)
        for forbidden in ("SUPERSEDED_BY", "CAMS", "MaxSim", "2-Hop", "valid_at", "ingested_at", "provenance_hops", "stance_gate"):
            self.assertNotIn(forbidden, visible_markup, f"{forbidden} leaked outside <details>")

    def test_sw_precaches_vendors_and_keeps_network_first_snapshot(self) -> None:
        for asset in (
            "./assets/vendor/echarts.min.js",
            "./assets/vendor/fuse.min.js",
            "./assets/vendor/lucide.min.js",
            "SW_SNAPSHOT_TIMEOUT_MS = 2800",
            "live_snapshot.json",
            "AbortController",
        ):
            self.assertIn(asset, self.sw, asset)

    def test_index_html_remains_untouched(self) -> None:
        proc = subprocess.run(
            ["git", "diff", "--", "index.html"],
            cwd=str(APP_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
