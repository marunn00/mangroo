"""UI contract for the four evidence visualizations on app.html."""

from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app.html"


class TestVizArchetypesUi(unittest.TestCase):
    def setUp(self) -> None:
        self.html = APP.read_text(encoding="utf-8")
        self.script = re.findall(r"<script>([\s\S]*?)</script>", self.html)[-1]

    def test_inline_script_parses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "viz.js"
            js.write_text(self.script, encoding="utf-8")
            proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_required_selectors_and_modes(self) -> None:
        for token in (
            'id="vizWarning"',
            'id="vizWaterfall"',
            'id="vizTimeline"',
            'id="vizSankey"',
            'id="vizMBA"',
            'id="vizKeywordDetail"',
            'id="vizAudit"',
            'data-viz-mode="pnl"',
            'data-viz-mode="briefing"',
            'data-viz-mode="flow"',
            'data-viz-mode="map"',
            'data-viz-mode="keywords"',
            'data-viz-mode="audit"',
            'data-viz-mode="xray"',
            'data-viz-domain',
            'data-viz-keyword',
            'data-mob-tab="company"',
            'data-mob-tab="today"',
            'data-mob-tab="map"',
            'data-mob-tab="xray"',
            "시간×분류 분해",
            "연관 흐름",
            "연관 키워드",
            "출처 감사",
        ):
            self.assertIn(token, self.html, token)
        self.assertNotIn("cdn.jsdelivr.net", self.html)
        self.assertNotIn("<iframe", self.html.lower())
        self.assertIn("repeat(4,minmax(0,1fr))", self.html)

    def test_live_paths_offline_guard_and_local_crossfilter(self) -> None:
        self.assertIn('"/api/viz/overview?"', self.script)
        self.assertIn('window: "30"', self.script)
        self.assertIn('"/api/viz/keyword?q="', self.script)
        health = self.script.find('"/api/health"')
        self.assertGreater(health, 0)
        self.assertIn("navigator.onLine", self.script[:health])
        self.assertIn("if (!navigator.onLine || mode.kind !== \"live\"", self.script)
        facet = re.search(r"function chooseFacet\(next\) \{([\s\S]*?)\n  \}", self.script)
        self.assertIsNotNone(facet)
        body = facet.group(1)
        self.assertLess(body.find("renderAll()"), body.find("loadData(false)"))
        self.assertIn("navigator.onLine", body)

    def test_fallback_resize_tokens_and_safe_text(self) -> None:
        for token in (
            "const VIZ_LOCAL_PAINT_MS = 0;",
            "const CHART_RESIZE_MS = 50;",
            "ResizeObserver",
            "paintSvgBars",
            "paintTimelineFallback",
            "paintSankeyFallback",
            "textContent",
            "function httpUrl",
            "normalizeVizPack",
            "mba_index",
            "prefers-reduced-motion",
            'data-mood="paper"',
            'data-theme="night"',
        ):
            self.assertIn(token, self.html, token)
        self.assertIn("read_only", self.script)
        detail = self.script[self.script.find("function paintKeywordDetail"):self.script.find("function renderKeywords")]
        self.assertIn("nodeEl", detail)
        self.assertIn("linkEl", detail)
        self.assertNotIn("innerHTML", detail)
        node_el = self.script[self.script.find("function nodeEl"):self.script.find("function clearNode")]
        link_el = self.script[self.script.find("function linkEl"):self.script.find("function jumpButton")]
        self.assertIn("textContent", node_el)
        self.assertIn("httpUrl", link_el)

    def test_live_repairs_keep_scope_labels_and_jumps(self) -> None:
        refresh = self.script[self.script.find("function maybeRefreshViz"):self.script.find("async function refreshVizOverview")]
        self.assertIn('state.tab === "today"', refresh)
        self.assertNotIn('state.vizToday === "pnl"', refresh)
        self.assertIn('state.scope !== "all"', refresh)
        self.assertIn("vizDataToken()", refresh)
        self.assertNotIn("state.tab", self.script[self.script.find("function vizDataToken"):self.script.find("function maybeRefreshViz")])
        keyword = self.script[self.script.find("async function refreshKeyword"):self.script.find("function renderAll")]
        self.assertIn("keywordMemory[term] = result", keyword)
        self.assertIn("renderMba(result)", keyword)
        self.assertIn('state.scope !== "all"', keyword)
        self.assertIn("pairFromParent", self.script)
        self.assertIn('data-viz-back', self.script)
        self.assertIn("hubs.find", self.script)
        for label in ("유입", "중복", "잡음", "1차 사실", "정정"):
            self.assertIn(label, self.script, label)
        self.assertIn("acc += row.value", self.script)
        self.assertIn("viz-proportions", self.html)
        self.assertIn("viz-zone-labels", self.html)
        self.assertNotIn("text-overflow:ellipsis", self.html[self.html.find(".viz-zone-labels"):self.html.find(".viz-meters")])
        audit = self.script[self.script.find("function renderAudit"):self.script.find("function renderAuditArticles")]
        self.assertIn("auditHaystack", audit)
        self.assertIn("ref.title", self.script)
        self.assertIn("기관", self.script)
        self.assertIn("기자", self.script)
        self.assertIn("row.tier", audit)
        self.assertIn("row.last_seen", audit)
        self.assertIn('id="vizLowSignal"', self.html)
        self.assertIn('id="vizDormant"', self.html)
        self.assertIn("이 출처", audit)
        self.assertIn("registeredFeedUrl(row)", audit)
        self.assertNotIn("row.inspect_url", audit)
        jump = self.script[self.script.find("function jumpButton"):self.script.find("function paintKeywordDetail")]
        self.assertIn("!readableId(id)", jump)
        self.assertNotIn('state.scope !== "all" && !readableId', jump)


if __name__ == "__main__":
    unittest.main()
