"""Facets, profile roundtrip, atomic AIS counts, and headless v1/v2 offline replay."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
for entry in (APP_ROOT, SRC_DIR):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from mangroo.api.server import MangrooService, create_stdlib_server  # noqa: E402
from mangroo.config import DEFAULT_LENSES_DIR  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("export_ais_pack", APP_ROOT / "scripts" / "export_ais_pack.py")
_PACK = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(_PACK)


def _doc() -> dict:
    return {
        "doc_id": "doc-26",
        "source": "dart",
        "event_id": "evt-26",
        "event_seq": "1",
        "title": "반도체 수출통제",
        "summary": "한국 반도체",
        "raw_text": "반도체 수출통제 공시",
        "url": "https://example.com/filing",
        "published_at": "2026-12-20T00:00:00Z",
        "meta": {"source_facets": {"domain": "CORP", "default_desk": "CORP.SEMI", "geo": "KR"}},
    }


def _reproject(markdown: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in markdown.splitlines():
        if line.startswith("## "):
            current = {"title": line.split(". ", 1)[-1], "event_id": "", "source": ""}
            items.append(current)
        elif current is not None and line.startswith("- 사건: "):
            current["event_id"] = line.removeprefix("- 사건: ")
        elif current is not None and line.startswith("- 출처: "):
            current["source"] = line.removeprefix("- 출처: ")
    return items


class TestFacetsProfileRoundtrip(unittest.TestCase):
    def test_profile_survives_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = MangrooService(
                db_path=root / "ledger.sqlite3",
                lenses_dir=DEFAULT_LENSES_DIR,
                memory_dir=root / "memory",
            )
            try:
                original = (root / "memory" / "reader_profile.md").read_text(encoding="utf-8")
                service.profile_update({"op_id": "restart-1", "mood": "linen", "watch_entities": ["삼성전자"]})
            finally:
                service.close()
            again = MangrooService(
                db_path=root / "ledger.sqlite3",
                lenses_dir=DEFAULT_LENSES_DIR,
                memory_dir=root / "memory",
            )
            try:
                profile = again.profile_view()["profile"]
                self.assertEqual(profile["mood"], "linen")
                self.assertEqual(profile["watch_entities"], ["삼성전자"])
                self.assertEqual((root / "memory" / "reader_profile.md").read_text(encoding="utf-8"), original)
            finally:
                again.close()

    def test_measured_counts_markdown_and_atomic_write(self) -> None:
        snapshot = {
            "domain_counts": {"IGNORED": 99},
            "briefing": {
                "items": [
                    {"event_id": "a", "facets": {"domain": ["CORP"], "desk": ["CORP.SEMI"], "geo": ["KR"]}},
                    {"event_id": "b", "facets": {"domain": ["POL"], "desk": ["POL.EXEC"], "geo": ["US"]}},
                    {"facets": {"domain": "CORP"}},
                ]
            },
        }
        self.assertEqual(_PACK.measure_domain_counts(snapshot), {"CORP": 1, "POL": 1})
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "assets").mkdir()
            (project / "assets" / "live_snapshot.json").write_text(
                json.dumps(snapshot, ensure_ascii=False), encoding="utf-8"
            )
            measured = _PACK._domain_counts(project)
            self.assertTrue(measured["measured"])
            self.assertEqual(measured["counts"], {"CORP": 1, "POL": 1})
            self.assertEqual(measured["source"], "assets/live_snapshot.json")
            dest = project / "pack.md"
            dest.write_text("KEEP", encoding="utf-8")
            with self.assertRaises(ValueError):
                _PACK.atomic_write_text(dest, "home /" + "Users/example")
            self.assertEqual(dest.read_text(encoding="utf-8"), "KEEP")
            _PACK.atomic_write_text(dest, "바꾼 뒤에도 한 덩어리\n")
            self.assertEqual(dest.read_text(encoding="utf-8"), "바꾼 뒤에도 한 덩어리\n")

        snap = _PACK.collect_snapshot(APP_ROOT, run_eval=False)
        self.assertEqual(snap["taxonomy"]["version"], "v1")
        self.assertIn("CORP", snap["taxonomy"]["domains"])
        self.assertEqual(
            snap["domain_counts"]["counts"],
            _PACK.measure_domain_counts(json.loads((APP_ROOT / "assets" / "live_snapshot.json").read_text(encoding="utf-8"))),
        )
        rendered = _PACK.render_pack(snap, mode="prompt", project=APP_ROOT)
        self.assertIn("분류 체계", rendered)
        self.assertIn("스냅샷 분야 건수", rendered)
        self.assertNotIn("/" + "Users/", rendered)

    def test_playwright_migrates_v1_and_replays_offline_ops_in_order(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError:
            self.skipTest("playwright not installed in active interpreter")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = MangrooService(
                db_path=root / "ledger.sqlite3",
                lenses_dir=DEFAULT_LENSES_DIR,
                memory_dir=root / "memory",
            )
            service.ledger.ingest_document(_doc(), ingested_at="2026-12-20T00:00:00Z")
            service.profile_update({"op_id": "initial", "mood": "linen"})
            server = create_stdlib_server(service, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.goto(base + "/app.html", wait_until="domcontentloaded")
                    page.wait_for_selector("#articleImportant", timeout=15000)
                    page.wait_for_function("document.querySelector('#statusPill').dataset.mode === 'live'")
                    self.assertEqual(page.locator("html").get_attribute("data-mood"), "warm-paper")
                    self.assertEqual(service.profile_view()["profile"]["mood"], "linen")
                    visible = page.evaluate("window.__MANGROO__.visibleEvents().map((ev) => ({event_id: ev.event_id, title: ev.title, source: ev.source, url: ev.url}))")
                    self.assertTrue(visible)
                    markdown = page.evaluate("window.__MANGROO__.briefingMarkdown(window.__MANGROO__.visibleEvents())")
                    projected = _reproject(markdown)
                    self.assertEqual([item["event_id"] for item in projected], [item["event_id"] for item in visible])
                    self.assertTrue(all(item["source"] for item in projected))
                    with page.expect_download() as download_info:
                        page.click("#exportBriefing")
                    saved = Path(download_info.value.path())
                    self.assertEqual(_reproject(saved.read_text(encoding="utf-8")), projected)
                    badges = page.evaluate("window.smoke_dom().badges")
                    self.assertTrue(badges)
                    self.assertTrue(all(count == 2 for count in badges))

                    page.evaluate(
                        """() => {
                          localStorage.removeItem("mangroo:v2:state");
                          localStorage.setItem("mangroo:v1:state", JSON.stringify({
                            theme: "night",
                            feedback: {"evt-keep": "important"},
                            muted: ["evt-keep"],
                            extra_marker: "keep-me"
                          }));
                        }"""
                    )
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_selector("[data-fb='important']", timeout=15000)
                    migrated = page.evaluate("JSON.parse(localStorage.getItem('mangroo:v2:state'))")
                    kept = page.evaluate("JSON.parse(localStorage.getItem('mangroo:v1:state'))")
                    self.assertEqual(migrated["extra_marker"], "keep-me")
                    self.assertEqual(migrated["theme"], "night")
                    self.assertEqual(migrated["feedback"]["evt-keep"], "important")
                    self.assertEqual(migrated["muted"], ["evt-keep"])
                    self.assertEqual(kept["extra_marker"], "keep-me")
                    page.wait_for_function("() => !JSON.parse(localStorage.getItem('mangroo:v2:state')).pending_ops.length")
                    self.assertEqual(service.profile_view()["profile"]["mood"], "noir")

                    def abort_mutable(route) -> None:
                        if route.request.method in {"POST", "DELETE"}:
                            route.abort()
                        else:
                            route.continue_()

                    page.route("**/api/profile*", abort_mutable)
                    page.route("**/api/feedback", abort_mutable)
                    page.context.set_offline(True)
                    page.click("#articleImportant")
                    page.click("#toastUndo")
                    page.click("#settingsOpen")
                    page.click("#settingsDrawer button[data-mood='cool']")
                    queued = page.evaluate("JSON.parse(localStorage.getItem('mangroo:v2:state')).pending_ops.map((op) => op.op_id)")
                    self.assertEqual(len(queued), 3)
                    self.assertEqual(len(set(queued)), 3)
                    page.context.set_offline(False)
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_selector("[data-fb='important']", timeout=15000)
                    reloaded = page.evaluate("JSON.parse(localStorage.getItem('mangroo:v2:state')).pending_ops.map((op) => op.op_id)")
                    self.assertEqual(reloaded, queued)
                    page.unroute("**/api/profile*")
                    page.unroute("**/api/feedback")
                    page.evaluate("window.__MANGROO__.flushOps()")
                    page.wait_for_function(
                        "() => !JSON.parse(localStorage.getItem('mangroo:v2:state')).pending_ops.length",
                        timeout=15000,
                    )
                    flushed = page.evaluate("window.__MANGROO__.flushLog")
                    self.assertEqual(flushed, queued)
                    profile = page.evaluate("async () => (await (await fetch('/api/profile')).json()).profile.mood")
                    self.assertEqual(profile, "cool")
                    page.route("**/api/health", lambda route: route.abort())
                    page.route("**/api/profile*", abort_mutable)
                    page.route("**/api/feedback", abort_mutable)
                    page.route("**/assets/live_snapshot.json", lambda route: route.fulfill(
                        json={"briefing": {"items": visible}}))
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_function("() => document.querySelector('#statusText').textContent.startsWith('스냅샷')")
                    page.click("#settingsOpen")
                    page.click("#settingsDrawer button[data-mood='paper']")
                    page.keyboard.press("Escape")
                    page.click("#articleImportant")
                    page.keyboard.press("r")
                    self.assertEqual(page.evaluate("JSON.parse(localStorage.getItem('mangroo:v2:state')).pending_ops.map(op => op.kind)"),
                                     ["profile", "feedback"])
                    browser.close()
                with sqlite3.connect(root / "ledger.sqlite3") as conn:
                    actions = [row[0] for row in conn.execute("SELECT action FROM feedback_log ORDER BY rowid")]
                self.assertEqual(actions[0], "important")
                self.assertTrue(actions[1].startswith("restore:"), actions)
            finally:
                server.shutdown()
                server.server_close()
                service.close()


if __name__ == "__main__":
    unittest.main()
