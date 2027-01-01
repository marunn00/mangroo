"""UI contract for the article 3-pack analyzer on app.html."""

from __future__ import annotations

import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app.html"


class TestArticleAnalyzerUi(unittest.TestCase):
    def setUp(self) -> None:
        self.html = APP.read_text(encoding="utf-8")
        self.script = re.findall(r"<script>([\s\S]*?)</script>", self.html)[-1]

    def test_inline_script_parses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "app.js"
            js.write_text(self.script, encoding="utf-8")
            proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_tab_keeps_xray_and_adds_analyzer(self) -> None:
        for token in (
            'data-tab="analyze"',
            'id="tab-analyze"',
            'id="panel-analyze"',
            '<span class="num">4</span>기사 3박자 분석',
            "연혁 · 연관 · 팩트 뉘앙스",
            'id="analyzeForm"',
            'id="analyzeInput"',
            'id="analyzeSubmit"',
            'data-analyze-sample="correction"',
            'data-analyze-sample="policy"',
            'data-analyze-sample="ai_hype"',
            'id="analyzeTimeline"',
            'id="analyzeTimelineFallback"',
            'id="analyzeSummary"',
            'id="analyzeClaims"',
            'id="analyzeGroups"',
            'data-mob-tab="analyze"',
            'id="panel-xray"',
            'id="xrayForm"',
            'id="lensCompareCard"',
            "즉석 X-Ray · 렌즈 비교",
            'data-mob-tab="xray"',
            "3박자 분석",
        ):
            self.assertIn(token, self.html, token)
        self.assertNotIn("cdn.jsdelivr.net", self.html)
        self.assertNotIn("<iframe", self.html.lower())

    def test_event_cards_have_one_analyze_button(self) -> None:
        today = self.script[self.script.find("function renderToday"):self.script.find("function getDossier")]
        company = self.script[self.script.find("function renderCompany"):self.script.find("async function chooseNode")]
        self.assertEqual(today.count("data-analyze-event"), 1)
        self.assertEqual(company.count("data-analyze-event"), 1)
        self.assertIn("3박자 분석", today)
        self.assertIn("3박자 분석", company)

    def test_render_uses_text_and_contract_labels(self) -> None:
        pack = self.script[self.script.find("function renderAnalyzePack"):self.script.find("async function runAnalyze")]
        claims = self.script[self.script.find("function renderClaimChecks"):self.script.find("function renderRelated")]
        related = self.script[self.script.find("function renderRelated"):self.script.find("function renderAnalyzePack")]
        self.assertIn("textContent", pack)
        self.assertNotIn("innerHTML", pack)
        self.assertNotIn("innerHTML", claims)
        self.assertNotIn("innerHTML", related)
        for label in ("확인됨", "상충·정정 필요", "근거 부족·보류", "원장 연관 글", "반대 관점", "위키 배경", "연관 키워드"):
            self.assertIn(label, self.script, label)
        self.assertIn('verdict === "VERIFIED"', claims)
        self.assertIn("storm_available === true", related)
        self.assertIn("검색 예시 · 근거 아님", related)
        self.assertIn("mba_keywords", self.script)
        self.assertIn("sample_analyses", self.script)
        self.assertIn('op: "save"', self.script)
        self.assertIn('op: "undo"', self.script)
        self.assertIn("const DISPUTE_UNDO_MS = UNDO_GRACE_MS;", self.script)
        self.assertIn("const ANALYZE_CHART_MS = 0;", self.script)
        self.assertIn("paintAnalyzeFallback", self.script)
        self.assertIn("paintAnalyzeTimeline", self.script)
        self.assertIn('type: "scatter"', self.script)
        link = self.script[self.script.find("function linkEl"):self.script.find("function jumpButton")]
        self.assertIn('target: "_blank"', link)
        self.assertIn('rel: "noopener noreferrer"', link)
        self.assertIn("httpUrl", link)
        self.assertIn("return publicHttpUrl(url);", self.script[self.script.find("function httpUrl"):self.script.find("function taxonomyTable")])
        self.assertIn("return esc(publicHttpUrl(url));", self.script[self.script.find("function safeHref"):self.script.find("function citeButton")])

    def test_public_urls_reject_banned_and_private_targets(self) -> None:
        start = self.script.find("function publicHttpUrl")
        end = self.script.find("function httpUrl")
        self.assertGreater(start, 0)
        self.assertGreater(end, start)
        source = self.script[start:end] + "\nmodule.exports = { publicHttpUrl };\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "urls.js"
            path.write_text(source, encoding="utf-8")
            probe = Path(tmp) / "probe.js"
            probe.write_text(
                textwrap.dedent(
                    """
                    const { publicHttpUrl } = require("./urls.js");
                    const cases = [
                      ["https://news.naver.com/article/1", ""],
                      ["https://blog.naver.com/", ""],
                      ["https://namu.wiki/w/test", ""],
                      ["https://sub.namu.wiki/w/test", ""],
                      ["https://user:pass@example.com/a", ""],
                      ["javascript:alert(1)", ""],
                      ["data:text/html,hi", ""],
                      ["http://127.0.0.1/", ""],
                      ["http://10.1.2.3/", ""],
                      ["http://192.168.0.8/", ""],
                      ["http://169.254.1.1/", ""],
                      ["http://172.16.0.1/", ""],
                      ["http://localhost/secret", ""],
                      ["http://[::1]/", ""],
                      ["/relative", ""],
                      ["https://ko.wikipedia.org/wiki/A", "https://ko.wikipedia.org/wiki/A"],
                      ["https://www.google.com/search?q=1", "https://www.google.com/search?q=1"],
                      ["https://opendart.fss.or.kr/", "https://opendart.fss.or.kr/"],
                    ];
                    for (const [raw, expected] of cases) {
                      const got = publicHttpUrl(raw);
                      if (got !== expected) {
                        console.error(JSON.stringify({ raw, expected, got }));
                        process.exit(1);
                      }
                    }
                    """
                ).strip()
                + "\n",
                encoding="utf-8",
            )
            proc = subprocess.run(["node", str(probe)], capture_output=True, text=True, check=False, cwd=tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)


if __name__ == "__main__":
    unittest.main()
