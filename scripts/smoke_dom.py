"""Exercise the real PWA on an isolated loopback ledger and browser profile."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def exercise_views(page, attr: str) -> dict:
    def mode(name):
        page.locator(f'[data-viz-mode="{name}"]:visible').click()

    def tab(name):
        page.locator(f'[{attr}="{name}"]').click()

    sizes = {}

    def chart(name):
        canvas = page.locator(f"#viz{name} canvas").first
        canvas.wait_for()
        sizes[name] = canvas.evaluate("c => [c.width,c.height,c.clientWidth,c.clientHeight]")
        assert min(sizes[name]) > 0, (name, sizes[name])
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name

    page.locator("#vizWarning [data-viz-domain]").first.wait_for()
    mode("pnl")
    chart("Waterfall")
    mode("briefing")
    tab("company")
    chart("Timeline")
    tab("map")
    mode("flow")
    chart("Sankey")
    mode("keywords")
    chart("MBA")
    page.locator("#vizHubs [data-viz-keyword]").first.click()
    link = page.locator("#vizKeywordDetail [data-viz-keyword]:visible").first
    link.wait_for()
    keyword = link.get_attribute("data-viz-keyword")
    assert keyword
    link.click()
    page.wait_for_function("""term => {
        const panel = document.querySelector('#vizKeywordDetail');
        return panel?.getClientRects().length && panel.querySelector('h3')?.textContent === term &&
            panel.querySelector('a[href^="https://"],a[href^="http://"]');
    }""", arg=keyword)
    tab("xray")
    mode("audit")
    page.locator("#vizAudit").wait_for()
    mode("xray")
    tab("today")
    return {"canvas": sizes, "keyword": keyword, "audit": True, "warning": True}


def exercise(browser, base: str, width: int, height: int) -> dict:
    mobile = width < 960
    context = browser.new_context(viewport={"width": width, "height": height},
                                  is_mobile=mobile, has_touch=mobile)
    errors = []
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.set_default_timeout(7000)
    try:
        page.goto(base + "/app.html")
        page.locator('#statusPill[data-mode="live"]').wait_for(state="attached")
        page.locator('#eventRows [data-ev]').first.wait_for()
        page.keyboard.press("Meta+k")
        page.locator("#cmdDialog[open] #cmdInput").fill("지도")
        page.locator("#cmdList li").first.wait_for()
        page.keyboard.press("Escape")
        page.locator('[data-scope="read_only"]').click()
        page.locator('#eventRows [data-ev]').first.wait_for(state="detached")
        assert not page.locator("#inspectorBody h2").count()
        with page.expect_response("**/api/claims?scope=frontier*") as response:
            page.locator('[data-scope="frontier"]').click()
        assert response.value.json()["unknown_frontier"] == []
        assert page.locator("#eventRows [data-ev]").count() == 0, "Empty frontier exposed unread events"
        for key, level in (("Home", 0), ("ArrowRight", 1), ("End", 2)):
            with page.expect_response(f"**/api/claims?scope=frontier&unfamiliarity={level}") as response:
                page.locator("#unfamiliarity").press(key)
            assert response.value.ok and page.locator("#hopLabel").inner_text() == f"{level}단계"
        claim = context.request.get(base + "/api/claims").json()["claims"][0]
        assert context.request.post(base + "/api/read", data={
            "event_id": claim["event_id"], "claim_id": claim["claim_id"]
        }).ok
        page.locator('[data-scope="read_only"]').click()
        partial = page.locator('#partialClaims [data-claim]')
        page.wait_for_function("""quote => {
            const cards = document.querySelectorAll('#partialClaims [data-claim]');
            return cards.length === 1 && cards[0].innerText.includes(quote);
        }""", arg=claim["quote"])
        assert not page.locator("#eventRows [data-ev]").count()
        page.locator("[data-memory]:visible").first.click()
        with page.expect_response(lambda r: r.url.endswith("/api/memory") and r.request.method == "POST") as response:
            page.locator('#memoryEntries [data-file="read_log.md"]').click()
        assert response.value.json()["files"]["read_log.md"] == []
        partial.first.wait_for(state="detached")
        page.locator("#ephemeral").check()
        page.keyboard.press("Escape")
        page.locator('[data-scope="all"]').click()
        row = page.locator("#eventRows [data-ev]").first
        event_id = row.get_attribute("data-ev")
        row.click()
        page.locator("[data-memory]:visible").first.click()
        assert context.request.get(base + "/api/memory").json()["files"]["read_log.md"] == []
        page.locator("#ephemeral").uncheck()
        page.keyboard.press("Escape")
        with page.expect_response("**/api/read") as response:
            row.click()
        assert response.value.json()["recorded"]
        page.locator("#claimCards [data-claim]").first.wait_for()
        page.locator('[data-scope="read_only"]').click()
        page.wait_for_function("id => document.querySelector('#eventRows [data-ev]')?.dataset.ev === id", arg=event_id)
        page.locator("#summaryPreset").select_option("audit")
        page.reload()
        page.locator('[data-scope="read_only"][aria-pressed="true"]').wait_for()
        assert page.locator("#summaryPreset").input_value() == "audit"
        assert row.get_attribute("data-ev") == event_id and page.locator("#eventRows [data-ev]").count() == 1
        important = page.locator('[data-fb="important"]')
        for _ in range(2):
            with page.expect_response("**/api/feedback") as response:
                important.click()
            assert response.value.ok
        previous = response.value.json()["previous_state"]
        with page.expect_response("**/api/feedback") as response:
            page.locator("#toastUndo").click()
        assert response.value.json()["new_state"] == previous
        assert important.get_attribute("aria-pressed") == "true"
        page.locator('[data-scope="all"]').click()
        attr = "data-mob-tab" if mobile else "data-tab"
        page.locator(f'[{attr}="map"]').click()
        page.locator('[data-viz-mode="map"]').click()
        page.locator("#echartsStage canvas").first.wait_for()
        for button, kind in (("mapModeGraph", "graph"), ("mapModeScatter", "scatter")):
            page.locator("#" + button).click()
            page.wait_for_function("type => echarts.getInstanceByDom(document.querySelector('#echartsStage')).getOption().series[0].type === type", arg=kind)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator(f'[{attr}="today"]').click()
        page.wait_for_function("!!navigator.serviceWorker.controller")
        page.wait_for_function("async () => !!(await caches.match('./assets/live_snapshot.json'))")
        context.set_offline(True)
        navigation = page.reload()
        assert navigation.from_service_worker
        page.locator('#statusPill[data-mode="snapshot"]').wait_for(state="attached")
        page.locator("#eventRows [data-ev]").first.wait_for()
        views = exercise_views(page, attr)
        assert not errors, errors
        return {"size": f"{width}×{height}", "cmdk": True, "read_boundary": True, "localStorage": True,
                "frontier": True, "partial_read": True, "memory_delete": True, "ephemeral": True,
                "undo": True, "echarts": ["graph", "scatter"], "offline_sw": True, "views": views, "errors": errors}
    finally:
        context.close()


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError as error:
        if error.name != "playwright":
            raise
        print("미확인(playwright 미설치)")
        return 0
    from mangroo.api.server import MangrooService, create_stdlib_server

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            for w, h in ((1440, 900), (390, 844)):
                service = MangrooService(db_path=Path(tmp) / str(w) / "ledger.sqlite3")
                try:
                    service.collect(offline=True)
                    with create_stdlib_server(service) as server:
                        worker = threading.Thread(target=server.serve_forever)
                        worker.start()
                        try:
                            print(json.dumps(exercise(browser, f"http://127.0.0.1:{server.server_port}", w, h),
                                             ensure_ascii=False))
                        finally:
                            server.shutdown()
                            worker.join()
                finally:
                    service.close()
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
