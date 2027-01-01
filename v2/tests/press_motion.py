import os
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from .submission_visual import _restrict_network


def front(page):
    track = page.locator(".wire-track")
    toggle = page.get_by_role("button", name="움직임 일시정지")
    toggle.click()
    expect(track).to_have_css("animation-play-state", "paused")
    page.get_by_role("button", name="움직임 재생").press("Enter")
    expect(track).to_have_css("animation-play-state", "running")
    toggle.press("Shift+Tab")
    assert page.locator(".wire-window button:focus-visible").evaluate(
        "el=>{const r=el.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth}"
    )
    page.locator(".tone-switch").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    # Selected Briefing Desk: left summary + right mini preview + dissolve tab switch
    expect(page.locator(".sed-window")).to_be_visible()
    if page.locator(".sed-tab").count() > 1:
        first_head = page.locator(".sed-headline").inner_text()
        page.locator(".sed-tab").nth(1).click()
        expect(page.locator(".sed-headline")).not_to_have_text(first_head)
        page.locator(".sed-preview-tabs button", has_text="수치").click()
        expect(page.locator(".sed-preview-tabs button", has_text="수치")).to_have_attribute("aria-selected", "true")
        page.locator(".sed-tab").nth(0).click()
    expect(page.locator(".sketch-card")).to_have_count(3)
    page.get_by_role("button", name="본문에서 확인").click()
    active = page.locator(".press-clip[aria-current=true]")
    expect(active).to_contain_text("연합뉴스")
    arrow = page.get_by_role("button", name="다음 기사", exact=True)
    arrow.click()
    expect(active).to_contain_text("세계일보")
    arrow.press("ArrowLeft")
    arrow.press("ArrowRight")
    expect(active).to_contain_text("세계일보")
    expect(page.locator(".press-stack a:visible")).to_have_count(1)
    expect(active.locator("blockquote")).to_contain_text("대체로 맑음")
    page.get_by_role("button", name="두 기사 비교").click()
    pair = page.locator(".press-pair article")
    expect(pair).to_have_count(2)
    first = pair.first.locator("h2").inner_text()
    page.get_by_role("button", name="좌우 바꾸기").click()
    expect(pair.last.locator("h2")).to_have_text(first)


def reduced(page):
    expect(page.locator(".wire-track")).to_have_css("animation-name", "none")
    expect(page.locator(".wire-toggle")).to_have_count(0)
    page.get_by_role("button", name="다음 기사", exact=True).click()
    expect(page.locator(".press-clip[aria-current=true]")).to_contain_text("세계일보")
    assert not page.evaluate("document.getAnimations().some(a=>a.playState==='running')")
    page.locator(".entry-mode button").last.click()
    page.locator(".claim-examples button").first.click()
    expect(page.locator(".hearing")).to_be_visible()


def save(page):
    page.locator(".home-story").first.click()
    page.locator(".save-article summary").click()
    option = page.locator(".save-article button[aria-pressed]").first
    expect(option).to_have_attribute("aria-pressed", "false")
    option.evaluate("b=>{b.click();b.click()}")
    expect(option).to_have_attribute("aria-pressed", "true")
    expect(option).to_be_disabled()
    assert page.evaluate("writes") == 1
    page.evaluate("finish(false)")
    expect(option).to_have_attribute("aria-pressed", "false")
    expect(option).to_be_enabled()
    assert page.evaluate("reads") == 2
    option.click()
    expect(option).to_be_disabled()
    page.evaluate("finish(true)")
    expect(option).to_be_enabled()
    expect(option).to_have_attribute("aria-pressed", "true")
    option.click()
    expect(option).to_have_attribute("aria-pressed", "false")
    expect(option).to_be_enabled(timeout=15000)
    expect(option).to_have_attribute("aria-pressed", "true")
    assert page.evaluate("[reads,writes]") == [3, 3]


LIBRARY = """{
  const request = window.fetch;
  const folder = {id:1,name:'대조',news:[],articles:[],checked:[],failed:[]};
  const state = () => Response.json({folders:[folder],archive:[]});
  window.writes = window.reads = 0;
  window.fetch = (url, init) => {
    if (url === '/api/v2/library') { reads++; return Promise.resolve(state()) }
    if (url !== '/api/v2/library/1/save') return request(url,init);
    writes++;
    return new Promise((resolve,reject)=>{
      init.signal.addEventListener('abort',()=>reject(init.signal.reason),{once:true});
      window.finish = ok=>{
        if (!ok) return resolve(Response.json({detail:'저장 실패'},{status:409}));
        folder.articles = [{id:JSON.parse(init.body).article_id,title:'대조 기사',sample:true,published_at:''}];
        resolve(state());
      };
    });
  };
}"""


def stale(page):
    search = page.locator(".mast textarea")
    search.fill("첫 번째 요청")
    search.press("Enter")
    page.wait_for_function("window.pending !== undefined")
    page.get_by_role("button", name="분석 중지").click()
    assert page.evaluate("pending.signal.aborted")
    page.locator(".home-story").last.click()
    expect(page.locator(".hero h1")).to_be_visible()
    latest = page.locator(".hero h1").inner_text()
    page.evaluate("async()=>{pending.release(); await pending.complete}")
    expect(page.locator(".hero h1")).to_have_text(latest)
    expect(page.locator(".reader-error")).to_have_count(0)


STALE = """{
  const request = window.fetch;
  window.fetch = (url,init) => {
    if (url !== '/api/v2/analyze/stream') return request(url,init);
    const {promise,resolve}=Promise.withResolvers();
    window.pending={signal:init.signal,release:resolve,complete:promise.then(async()=>{
      const {analyses}=await (await request('/snapshot_v2.json')).json();
      return new Response('event: done\\\\n'.replace('\\\\n','\\n')+'data: '+JSON.stringify(analyses[0])+'\\n\\n',
        {headers:{'Content-Type':'text/event-stream'}});
    })};
    return pending.complete;
  };
}"""


def run(url):
    if urlsplit(url).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Expected a loopback preview")
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"))
        for check, width, mock in [(front, 1440, None), (reduced, 390, None), (stale, 900, STALE), (save, 900, LIBRARY)]:
            ctx = browser.new_context(viewport={"width": width, "height": 900}, service_workers="block",
                                      reduced_motion="reduce" if check == reduced else "no-preference")
            errors = []
            _restrict_network(ctx, url, errors)
            if mock:
                ctx.add_init_script(mock)
            page = ctx.new_page()
            page.set_default_timeout(8000)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            try:
                page.goto(url)
                check(page)
                assert not errors, errors
                print(check.__name__, "PASS", flush=True)
            finally:
                ctx.close()
        browser.close()
