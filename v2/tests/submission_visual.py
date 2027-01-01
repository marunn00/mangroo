"""G4 for an isolated loopback v2 server populated with public fixtures only."""

import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright


REMOVED = ("실행 점검", "각주 브리프 복사", "세 가지 시나리오", "가정 바꾸기")
SCENES = ("home", "analysis", "journal", "financial", "chart", "notebook")
AUDIT = r"""terms => {
  const all = selector => Array.from(document.querySelectorAll(selector))
  const nodes = all('body *')
  const id = el => `${el.localName}:${nodes.indexOf(el)}`
  const style = el => getComputedStyle(el)
  const shown = el => el.checkVisibility({opacityProperty:true, visibilityProperty:true})
    && el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0
  const controls = all('button,a[href],input,textarea,select,summary,[role=button]').filter(shown)
  const header = controls.filter(el => el.closest('[data-topbar]'))
  const collisions = []
  header.forEach((el,i) => {
    const a = el.getBoundingClientRect()
    for (const other of header.slice(i+1)) {
      if (el.contains(other) || other.contains(el)) continue
      const b = other.getBoundingClientRect()
      const x = Math.min(a.right,b.right)-Math.max(a.left,b.left)
      const y = Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)
      if (x > 0 && y > 0) collisions.push([id(el),id(other),x,y])
    }
  })
  const panels = all('main,section,article,[role=tabpanel],[data-canvas],.guide>div:last-child,.canvas-sticky,.beat-inline').filter(shown)
  const empty = panels.filter(el => !el.innerText.trim() &&
    !Array.from(el.querySelectorAll('input,textarea,canvas,img,svg:not(.lucide)')).some(shown))
  const dead = controls.filter(el => !el.matches(':disabled,[aria-disabled=true]') &&
    (style(el).pointerEvents==='none' || el.closest('[inert]') ||
      (el.matches('a') && ['', '#'].includes(el.getAttribute('href')))))
  const ctx = document.createElement('canvas').getContext('2d',{willReadFrequently:true})
  const colors = new Map()
  function rgba(css) {
    if (!colors.has(css)) {
      ctx.clearRect(0,0,1,1)
      ctx.fillStyle=css
      ctx.fillRect(0,0,1,1)
      colors.set(css, Array.from(ctx.getImageData(0,0,1,1).data,v=>v/255))
    }
    return colors.get(css)
  }
  function over(f,b,opacity) {
    const a=f[3]+b[3]*(1-f[3])
    return [...[0,1,2].map(i=>a ? (f[i]*f[3]+b[i]*b[3]*(1-f[3]))/a : 0),a*opacity]
  }
  const linear = x => x<=.04045 ? x/12.92 : ((x+.055)/1.055)**2.4
  const luminance = c => .2126*linear(c[0])+.7152*linear(c[1])+.0722*linear(c[2])
  const clear=[0,0,0,0], white=[1,1,1,1]
  const failures=[], complex=[], text=[]
  let checked=0, minimum=null
  function check(el,css,kind) {
    let fg=rgba(css), bg=clear
    for (let p=el;p;p=p.parentElement) {
      const s=style(p), back=rgba(s.backgroundColor)
      if (bg[3]<1 && s.backgroundImage!=='none') complex.push(id(el))
      fg=over(fg,back,+s.opacity)
      bg=over(bg,back,+s.opacity)
    }
    const a=luminance(over(fg,white,1))+.05, b=luminance(over(bg,white,1))+.05
    const ratio=Math.max(a,b)/Math.min(a,b)
    checked++
    minimum=minimum===null ? ratio : Math.min(minimum,ratio)
    if (ratio<4.5) {
      const describe = node => ({
        element:id(node), classes:[...node.classList],
        states:['hover','active','focus','focus-visible','focus-within','disabled','checked','placeholder-shown']
          .filter(state=>node.matches(':'+state)),
        pressed:node.getAttribute('aria-pressed'), current:node.getAttribute('aria-current'),
        opacity:style(node).opacity, background:style(node).backgroundColor
      })
      const ancestors=[]
      for (let p=el.parentElement;p && p!==document.body;p=p.parentElement)
        if (p.classList.length || p.matches('button,a,summary')) ancestors.push(describe(p))
      failures.push({...describe(el),kind,ratio,color:css,ancestors})
    }
  }
  for (const el of nodes) {
    if (!shown(el)) continue
    const s=style(el)
    if (el.matches('input,textarea,select')) {
      if (el.matches(':placeholder-shown') && el.placeholder) {
        const ph=getComputedStyle(el,'::placeholder')
        const c=rgba(ph.color)
        check(el,`rgba(${c.slice(0,3).map(v=>v*255).join(',')},${c[3]*ph.opacity})`,'placeholder')
        text.push(el.placeholder)
      } else if (el.value) {
        check(el,s.color,'value')
        text.push(el.matches('select') ? el.selectedOptions[0]?.text : el.value)
      }
      continue
    }
    const direct=Array.from(el.childNodes).filter(n=>n.nodeType===3 && n.textContent.trim())
    if (!direct.length || !parseFloat(s.fontSize)) continue
    text.push(...direct.map(n=>n.textContent))
    check(el,el instanceof SVGElement ? s.fill : s.color,'text')
  }
  const copy=[document.body.innerText,...text].join(' ').replace(/\s+/g,'')
  return {
    removed_terms:terms.filter(t=>copy.includes(t.replace(/\s+/g,''))),
    header_controls:header.length, header_collisions:collisions,
    overflow_px:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    panels:panels.length, empty_panels:empty.map(id),
    controls:controls.length, dead_controls:dead.map(id),
    contrast:{checked,minimum,failures,complex_backgrounds:complex},
    theme:document.documentElement.dataset.theme,
    reduced_motion:matchMedia('(prefers-reduced-motion: reduce)').matches
  }
}"""


def _visit(page, scene, url, theme, actions):
    def click(locator, name, target):
        actions.append({"control": name, "passed": False})
        locator.click()
        page.locator(target).first.wait_for()
        actions[-1]["passed"] = True

    if scene == "home":
        page.goto(url)
        page.locator(".home-story").first.wait_for()
        if theme == "dark":
            click(page.get_by_role("button", name="어두운 화면으로 전환"),
                  "dark", "html[data-theme=dark]")
    elif scene == "analysis":
        click(page.locator(".home-story").filter(has_text="반도체").first,
              "public_sample", ".guide #compare")
    elif scene == "journal":
        click(page.locator(".journal-link"), "timeline", "#journal-timeline:focus")
        roles = page.locator(".journal-claims").filter(has_text="역할별 비교 자료")
        click(roles.locator("summary").first, "role", ".journal-claims details[open] a")
        actions[-1]["candidates"] = roles.locator("summary").count()
        actions[-1]["passed"] = actions[-1]["candidates"] == 4
        years = page.locator(".journal-years button")
        if years.count() > 1:
            old = page.locator("#journal-milestone").inner_text()
            actions.append({"control": "year", "passed": False})
            page.locator(".journal-years button[aria-pressed=false]").first.click()
            page.wait_for_function("old => document.querySelector('#journal-milestone').innerText !== old", arg=old)
            actions[-1]["passed"] = True
    elif scene == "financial":
        click(page.locator(".guide").get_by_role("button", name="숫자", exact=True),
              "financial", ".guide .annual-results .annual-filings a")
        panel = page.locator(".guide .annual-results")
        panel.evaluate("el => el.scrollIntoView({block:'center'})")
        years = panel.locator(".annual-filings").evaluate_all(
            "rows => rows.map(row => Array.from(row.querySelectorAll('a'), a => a.innerText.slice(0,4)))")
        actions[-1].update(years=years, passed=bool(years) and all(sorted(y)==["2023","2024","2025"] for y in years))
    elif scene == "chart":
        click(page.locator(".guide").get_by_role("button", name="도표", exact=True),
              "chart", "#story [data-canvas]:not(:has([role=status]))")
        page.locator("#story").evaluate("el => el.scrollIntoView({block:'start'})")
        steps = page.locator("#story .mini nav button")
        if steps.count() > 1:
            other = page.locator("#story .mini nav button:not([aria-current])").first
            step = other.locator("span").inner_text()
            click(other, "chart_step", f'#story [data-beat="{step}"][data-active=true]')
            page.locator("#story :is(.canvas-sticky,[data-active=true]) [data-canvas]:not(:has([role=status]))").first.wait_for()
    else:
        click(page.locator(".editions").get_by_text("보관함", exact=True),
              "library", ".library-links")
        click(page.locator(".library-links").get_by_text("저널", exact=True),
              "notebook", ".pj #pj-note")
        click(page.locator(".pj-question summary"), "prompt", ".pj-question details[open] input")


def _restrict_network(context, url, errors):
    origin = urlsplit(url)
    counts = {"unverified_external_images": 0, "public_font_requests": 0}

    def local(route):
        request = route.request
        target = urlsplit(request.url)
        same_origin = (target.scheme, target.netloc) == (origin.scheme, origin.netloc)
        if (target.scheme == "https" and request.method == "GET"
                and request.resource_type in ("stylesheet", "font")
                and target.netloc in ("fonts.googleapis.com", "fonts.gstatic.com", "cdn.jsdelivr.net")):
            counts["public_font_requests"] += 1
            route.continue_(headers={k:v for k,v in request.headers.items() if k not in ("referer","cookie")})
        elif not same_origin and request.resource_type == "image" and request.method == "GET":
            counts["unverified_external_images"] += 1
            route.fulfill(status=204)
        elif same_origin and (request.method == "GET" or
                              (request.method == "POST" and target.path == "/api/v2/journal")):
            route.continue_()
        else:
            errors.append("blocked_request")
            route.abort()

    context.route("**/*", local)
    return counts


def _case(browser, url, output, width, theme):
    context = browser.new_context(viewport={"width": width, "height": 900},
                                  color_scheme=theme, reduced_motion="reduce",
                                  service_workers="block")
    scenes = []
    errors = []
    try:
        counts = _restrict_network(context, url, errors)
        page = context.new_page()
        page.on("console", lambda msg: errors.append("console") if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append("pageerror"))
        for scene in SCENES:
            before = counts["unverified_external_images"]
            result = {"scene": scene, "actions": [], "passed": False}
            scenes.append(result)
            try:
                _visit(page, scene, url, theme, result["actions"])
            except Error as exc:
                result["interaction_error"] = type(exc).__name__
            try:
                page.evaluate("document.fonts.ready.then(() => true)")
                shot = output / f"g4-{width}x900-{theme}-{scene}.png"
                page.screenshot(path=shot, animations="disabled")
                result["screenshot"] = shot.name
                metrics = page.evaluate(AUDIT, REMOVED)
                result["metrics"] = metrics
                result["passed"] = (
                    "interaction_error" not in result and not errors and all(a["passed"] for a in result["actions"])
                    and metrics["theme"] == theme and metrics["reduced_motion"]
                    and metrics["header_controls"] > 0 and metrics["panels"] > 0
                    and metrics["contrast"]["checked"] > 0
                    and not metrics["contrast"]["failures"]
                    and not any(metrics[key] for key in (
                        "removed_terms", "header_collisions", "overflow_px",
                        "empty_panels", "dead_controls"))
                )
            except Error as exc:
                result["capture_error"] = type(exc).__name__
            result["errors"] = errors.copy()
            result["unverified_external_images"] = counts["unverified_external_images"] - before
            errors.clear()
    finally:
        context.close()
    return {"width": width, "height": 900, "theme": theme, "scenes": scenes, **counts,
            "passed": all(scene["passed"] for scene in scenes)}


def _offline(browser, url, output):
    context = browser.new_context(service_workers="allow", reduced_motion="reduce")
    result = {"passed": False, "actions": [], "errors": []}
    try:
        counts = _restrict_network(context, url, result["errors"])
        page = context.new_page()
        page.on("pageerror", lambda exc: result["errors"].append("pageerror"))
        result["stage"] = "install"
        page.goto(url)
        page.wait_for_function("""() => navigator.serviceWorker?.controller?.state === 'activated'
            && navigator.serviceWorker.controller.scriptURL === location.origin+'/sw.js'""")
        context.set_offline(True)
        result["stage"] = "reload"
        response = page.reload()
        result["worker_reload"] = bool(response and response.ok and response.from_service_worker
                                       and page.evaluate("!navigator.onLine"))
        result["stage"] = "excerpt"
        _visit(page, "analysis", url, "light", result["actions"])
        excerpt = page.locator("#compare .ed-passage")
        excerpt.wait_for()
        result["excerpt"] = bool(excerpt.inner_text().strip())
        result["stage"] = "chart"
        _visit(page, "chart", url, "light", result["actions"])
        chart = page.locator("#story [data-canvas]:visible").first
        result["chart"] = bool(chart.inner_text().strip() or chart.locator("svg:visible").count())
        shot = output / "g4-offline-chart.png"
        page.screenshot(path=shot, animations="disabled")
        result["screenshot"] = shot.name
        result["passed"] = (result["worker_reload"] and result["excerpt"]
                            and result["chart"] and not result["errors"])
    except Error as exc:
        result["error"] = type(exc).__name__
    finally:
        context.close()
    return {**result, **counts}


def run(base_url, output_dir, *, offline=False):
    """Run against an isolated local app; return JSON-safe results, not raw logs."""
    url = urlsplit(base_url)
    if (url.scheme not in ("http", "https") or url.hostname not in ("localhost", "127.0.0.1", "::1")
            or url.username is not None or url.query or url.fragment):
        raise ValueError("Expected an isolated loopback URL")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    cases = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or None)
        try:
            version = browser.version
            for width in (1440, 900):
                for theme in ("light", "dark"):
                    cases.append(_case(browser, base_url, output, width, theme))
            sw = _offline(browser, base_url, output) if offline else None
        finally:
            browser.close()
    return {
        "passed": all(case["passed"] for case in cases) and (sw is None or sw["passed"]),
        "browser_version": version,
        "offline": sw,
        "unverified_external_images": sum(case["unverified_external_images"] for case in cases)
                                      + (sw["unverified_external_images"] if sw else 0),
        "viewports": cases,
        "coverage_gaps": [
            "외부 이미지는 요청을 전송하지 않고 204로 처리합니다. 표시 여부는 미검증입니다.",
            "오프라인 검사는 발췌와 도표 복원을 확인하며 연결 끊김에 따른 콘솔 오류는 판정하지 않습니다." if offline else "오프라인 새로고침은 실행하지 않았습니다.",
            "반도체 공개 예시 한 건과 기록된 조작만 실행합니다. 그 외 버튼은 정적 검사만 합니다.",
            "대비는 DOM 색상과 조상 배경·불투명도 기준입니다. 이미지·그라데이션·겹침·가상 요소·캔버스 내부 문구는 보장하지 않습니다.",
            "화면 캡처는 현재 뷰포트만 담습니다. 콘솔·페이지 오류 원문은 노출하지 않습니다.",
        ],
    }
