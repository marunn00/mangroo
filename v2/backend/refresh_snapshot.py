import argparse
import hashlib
import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

from .media import extract, link_icons, photos_from, safe_https, safe_icon
from .hydrate import source, validate
from .research import wiki_summary
from .alternatives import ROLES, on_topic
from .synthesize import attach_story, db, decision_pack, story_adaptive, upgrade_snapshot, with_article_context, with_conversation
from .viz import VIZ_VERSION, visualize

SNAP = Path(__file__).resolve().parents[1] / "web/public/snapshot_v2.json"
SECRET = {"api_key", "authorization", "password", "secret", "token"}


def publish(data):
    from .unified_bridge import attach
    payload = clean(data)
    for group in ("analyses", "claim_examples"):
        for item in payload.get(group, []):
            attach(item)
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
    if len(raw) >= 600_000:
        raise ValueError("공개 저장본은 600 KB 미만이어야 합니다.")
    with tempfile.NamedTemporaryFile(dir=SNAP.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(temp, SNAP)
        finally:
            temp.unlink(missing_ok=True)


def live_pack(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mangroo/2.0 news reader"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            return extract(response.read(2_000_000), response.geturl())
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return None


def wiki_thumbnail(title):
    request = urllib.request.Request(
        "https://ko.wikipedia.org/api/rest_v1/page/summary/" + quote(title.replace(" ", "_")),
        headers={"User-Agent": "Mangroo/2.0 (local news reader)"})
    try:
        with urllib.request.urlopen(request, timeout=6) as response:
            payload = json.loads(response.read().decode())
    except (OSError, urllib.error.URLError, ValueError, TimeoutError, json.JSONDecodeError):
        return ""
    return safe_https((payload.get("thumbnail") or {}).get("source") or "")


def public(value):
    return isinstance(value, str) and value.startswith("https://")


def clean(value):
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items() if key.lower() not in SECRET}
    if isinstance(value, list):
        return [clean(item) for item in value]
    return value


def with_photos(data, pack):
    photos = (pack or {}).get("photos") or []
    tables = (pack or {}).get("tables") or []
    if not photos and not tables:
        return data
    updates = {k: pack[k] for k in ("author","sitename","tables") if pack.get(k)}
    if photos:
        updates.update(photos=photos, image=photos[0]["url"], credit=photos[0]["credit"])
    article = dict(data.get("article") or data["sources"][0], **updates)
    sources = [dict(row) for row in data.get("sources") or []]
    if sources:
        sources[0].update(updates)
    return dict(data, article=article, sources=sources)


def upgrade_public(data):
    article = data["article"]
    sources = [s for s in data["sources"] if s.get("role") not in ROLES]
    by_title = {s["title"]: s for s in sources}
    alternatives = {}
    for row in data.get("alternatives") or []:
        if (row.get("role") not in ROLES or not public(row.get("url"))
                or not on_topic(article, row.get("text", ""))):
            continue
        existing = by_title.get(row["title"])
        if existing:
            row = dict(row, url=existing["url"], domain=existing["domain"])
        alternatives[row["url"]] = row
    urls = {s["url"] for s in sources}
    sources.extend(dict(row, highlights_only=True) for url,row in alternatives.items() if url not in urls)
    result = upgrade_snapshot(dict(data, sources=sources, viz_version=None))
    result["alternatives"] = [alternatives[s["url"]] for s in result["sources"] if s["url"] in alternatives]
    for key in ("story", "story_blueprint", "story_version"):
        if key in data:
            result[key] = data[key]
    if not ((data.get("decision") or {}).get("what_if") or {}).get("baseline"):
        cited = [c for c in result["claims"] if c["citations"]]
        result["decision"] = decision_pack({}, article, result["sources"], data.get("financial_context") or [], cited)
    return attach_story(result)


def journal_examples(data):
    lenses = (
        ("‘맑음’과 ‘대체로 맑음’을 구분하면 두 기사 모두 최상위 업종은 반도체 하나입니다.",
         "수출 전망을 수주로 옮길 때는 고대역폭메모리 출하와 고객사 설비투자를 따로 보세요.",
         "올해 수출액은 추산치입니다. 기준액이 달라지면 내년 증가율도 달라집니다.",
         "AI 서버 한 대에 들어가는 메모리와 서버 출하량을 나눠 수요를 살펴보세요."),
        ("그록의 순위 상승은 공개 전 내부 평가입니다. 독립 시험 결과와 구분하세요.",
         "순위보다 실제 업무에서 드는 비용과 작업 성공률을 비교하세요.",
         "내부 평가와 외부 평가가 같은 문항과 설정을 썼는지 확인하세요.",
         "종합 지수가 올라도 코딩과 추론 성능이 같은 폭으로 오른 것은 아닙니다."),
        ("한국은행은 금리 방향을 확정하지 않고 물가와 성장, 금융안정을 함께 살핀다고 밝혔습니다.",
         "대출 만기가 돌아오는 시점별로 금리 변화가 자금 조달비에 미칠 영향을 살펴보세요.",
         "물가만으로 금리 방향을 단정하면 가계부채와 주택시장 변화를 놓칩니다.",
         "AI 설비투자 자금을 빌릴 때는 금리 변화가 장기 사업비에 미칠 영향도 계산하세요."),
    )
    from .hydrate import SAMPLES
    by_url = dict(zip(SAMPLES, lenses))
    for i, item in enumerate(data["analyses"]):
        if item.get("decision"):
            item["decision"]["label"] = ""
        cards = []
        for card in item["wiki_cards"]:
            text = next((s["text"] for s in item["sources"] if s["kind"]=="wiki" and s["url"]==card["url"]), "")
            if summary := wiki_summary(text):
                if card.get("thumbnail","").startswith("https://thumb.wikimedia.org/"):
                    card = {k:v for k,v in card.items() if k != "thumbnail"}
                cards.append(dict(card, summary=summary))
        row = with_article_context(dict(item, wiki_cards=cards))
        summaries = {card["url"]:card["summary"] for card in cards}
        for entry in row["viz"]["keyword_basket"]:
            entry["wiki_summary"] = summaries.get(entry.get("wiki_url"),"")
        report = data["storm"].get(row["id"])
        if report:
            data["storm"][row["id"]] = with_conversation(report)
        if row["input"] in by_url:
            row["lens_insights"] = dict(zip(("종합","산업·영업","리스크 감사","AI 기술"), by_url[row["input"]]))
        data["analyses"][i] = row
    issue = next(row for row in data["analyses"] if row["input"] == SAMPLES[0])
    sources = {r["domain"]:r for r in issue["sources"]}
    comparison = sources["biz.chosun.com"]
    quote = "내년에도 한국 반도체 수출은 올해보다 약 3배 늘어날 것이라는 전망이 나왔다."
    if quote in comparison["text"]:
        issue["counter_perspective"] = dict(title=comparison["title"],url=comparison["url"],
                                            lines=[quote,"연합뉴스의 ‘3배’는 올해와 작년의 비교입니다. 내년 증가율 전망과 구분해야 합니다."])
    samsung = next(r for r in issue["financial_statements"] if r["corp"]=="삼성전자")
    newest = samsung["years"][0]
    label = f"삼성전자 {newest['year']}년 연결 매출 {newest['revenue_trillion']:.1f}조 원"
    filing = source(newest["url"],"삼성전자 사업보고서",label,kind="dart")
    sources[filing["domain"]] = dict(filing,provenance=newest["provenance"])

    def argument(domain, point, quote, attack_type=None):
        row = sources[domain]
        start = row["text"].index(quote)
        result = dict(point=point, quote=quote, source_url=row["url"], tier=row["tier"],
                      start=start, end=start+len(quote), source_sha256=hashlib.sha256(row["text"].encode()).hexdigest())
        if attack_type:
            result["attack_type"] = attack_type
        return result

    def example(text, refined, premises, support, counter, questions):
        key = hashlib.sha256(("v2_1_claim:"+text).encode()).hexdigest()
        article = dict(source("",text,text), mode="claim", via="검토할 가설")
        urls = list(dict.fromkeys(arg["source_url"] for arg in support+counter))
        rows = [next(row for row in sources.values() if row["url"]==url) for url in urls]
        audit = dict(hidden_premises=[dict(premise=p, omission=o) for p,o in premises],
                     steelman_balance=dict(support=support,counter=counter),counter_arguments=counter,refined_claim=refined)
        personas = ["산업 분석가","리스크 감사관","검증 편집자"]
        logs = []
        for persona,(question,arg) in zip(personas,questions,strict=True):
            index = urls.index(arg["source_url"])+1
            answer = f"{arg['point']} “{arg['quote']}” [{index}]"
            logs.append(dict(perspective=persona,dlg_turns=[dict(user_utterance=question,answer=answer)]))
        data["storm"][key] = dict(topic=text,mode="extractive",personas=personas,conversation_log=logs,sources=rows,
                                 markdown="\n\n".join(f"## {t['perspective']}\n{t['dlg_turns'][0]['answer']}" for t in logs))
        return dict(id=key,input=text,mode="claim",article=article,sources=rows,model="편집 사례",trace=["공개 자료 대조"],
                    summary={k:[refined] for k in issue["summary"]},claims=[],timeline=[],wiki_cards=[],counter_perspective=None,
                    claim_audit=audit,financial_statements=[samsung] if filing["url"] in urls else [])

    demand = argument("yna.co.kr","빅테크의 설비투자가 이어지면 메모리 수요를 뒷받침합니다.",
                      "글로벌 빅테크의 공격적인 설비투자가 당분간 이어질 것으로 내다봤다.")
    revenue = argument(filing["domain"],"삼성전자의 연결 매출은 최근 세 사업연도에 걸쳐 늘었습니다.",label)
    price = argument("news.sbs.co.kr","이미 모든 메모리 가격이 오른다는 말과 달리 일부 낸드 가격은 내렸습니다.",
                     "11월 평균 고정거래가격은 28.2달러로 전월보다 8.0% 하락했습니다.","ATTACK")
    power = argument("mk.co.kr","전력이 부족하면 투자한 장비를 바로 가동할 수 없습니다.",
                     "고성능 그래픽처리장치(GPU)를 아무리 많이 확보해도 돌릴 전기가 없으면 무용지물이다.","UNDERCUT")
    timing = argument("newspim.com","증산 시점이 다가오면 현재의 공급 부족을 그대로 연장하기 어렵습니다.",
                      "2028년 증산으로 공급 부족 완화가 예상되며 메모리주 목표가도 낮아졌다","AMENDS")
    view = argument("news.sbs.co.kr","장기 호황이 아니라 가격 정점에 가까워졌다는 해석도 있습니다.",
                    "최근 투자은행 번스타인은 메모리 반도체 가격의 정점이 가까워졌다고 진단한 바 있습니다.","OPINION")
    headline = argument("segye.com","세계일보 제목은 세 업종을 같은 범주에 넣었습니다.","2027년 반도체·배터리·조선 ‘맑음’")
    grades = argument("segye.com","같은 기사의 본문에서 최상위 등급은 한 업종입니다.","11개 업종 중 ‘맑음’을 받은 업종은 반도체가 유일했다.","ATTACK")
    cycle = argument("yna.co.kr","배터리와 조선의 수요가 늘어나는 조건은 다릅니다.",
                     "조선은 국내 업체들이 2023∼2024년 높은 가격에 수주한 액화천연가스(LNG) 운반선을 내년에 집중적으로 인도하면서 수출이 늘어날 것으로 예상됐다.","UNDERCUT")
    data["claim_examples"] = [
        example("AI 투자로 모든 메모리 가격이 오르고 삼성전자 매출도 계속 늘 것이다.",
                f"삼성전자는 {newest['year']}년 매출 {newest['revenue_trillion']:.1f}조 원을 기록했지만, 앞으로의 성장은 메모리별 가격과 고객사 투자에 달려 있다.",
                [("모든 메모리가 함께 오른다.","낸드와 D램의 거래가격을 따로 봐야 합니다."),
                 ("투자가 바로 매출이 된다.","고객사의 전력 확보와 실제 주문 시점이 빠졌습니다.")],
                [revenue,demand],[price,power,timing,view],
                [("매출이 늘었다는 근거가 있나요?",revenue),("이미 나타난 반례는 무엇인가요?",price),("언제 전망을 다시 봐야 하나요?",timing)]),
        example("반도체·배터리·조선은 모두 최상위 전망이라 수출도 함께 늘 것이다.",
                "최상위 전망은 반도체뿐이고, 배터리와 조선 수출은 각각 전력 저장 수요와 선박 인도 일정에 달려 있다.",
                [("제목과 본문의 등급이 같다.","‘맑음’과 ‘대체로 맑음’을 구분해야 합니다."),
                 ("세 업종은 같은 주기로 움직인다.","수주와 인도 사이의 시차가 빠졌습니다.")],
                [headline],[grades,cycle],
                [("세 업종을 묶은 근거는 무엇인가요?",headline),("어떤 조건이 빠졌나요?",cycle),("등급이 실제로 같은가요?",grades)]),
    ]


def refresh_public():
    data = json.loads(SNAP.read_text())
    journal_examples(data)
    publish(data)


def cache_for(url):
    if not public(url):
        return None, None
    with db() as conn:
        rows = conn.execute("SELECT id, result FROM v2_1").fetchall()
    found = []
    for key, raw in rows:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if data.get("input") == url:
            found.append((key, data))
    found.sort(key=lambda item: bool((item[1].get("decision") or {}).get("what_if")), reverse=True)
    return found[0] if found else (None, None)


def grounded(cached):
    financials = []
    for row in cached.get("financial_context") or []:
        if not isinstance(row, dict) or not row.get("issuer"):
            continue
        years = [year for year in row.get("years") or []
                 if isinstance(year, dict) and public(year.get("url")) and all(metric in year for metric in ("매출액","영업이익","당기순이익"))]
        if len(years) >= 3:
            financials.append(dict(issuer=row["issuer"], years=years[:3]))
    alternatives = [clean(row) for row in cached.get("alternatives") or []
                    if isinstance(row, dict) and public(row.get("url")) and row.get("title")]
    sectors = [clean(row) for row in cached.get("sector_comparators") or []
               if isinstance(row, dict) and row.get("issuer") and "https://dart.fss.or.kr/" in json.dumps(row, ensure_ascii=False)]
    timeline = [{key: row[key] for key in ("date","title","url","kind") if key in row}
                for row in cached.get("timeline") or []
                if isinstance(row, dict) and row.get("date") and (public(row.get("url")) or row.get("title"))]
    decision = clean(cached.get("decision")) if isinstance(cached.get("decision"), dict) and (cached["decision"].get("what_if") or {}).get("base") else None
    return dict(decision=decision, alternatives=alternatives, financial_context=financials,
                sector_comparators=sectors, timeline=timeline)


def apply_grounded(data, fields):
    merged = dict(data)
    if fields["decision"]:
        merged["decision"] = fields["decision"]
    for key in ("alternatives", "financial_context", "sector_comparators", "timeline"):
        if fields[key]:
            merged[key] = fields[key]
    return merged


def redraw(data):
    data = dict(data, claims=data.get("claims") or [], wiki_cards=data.get("wiki_cards") or [])
    removed = (data.get("viz") or {}).get("source_audit", {}).get("deduped_outlets") or []
    told = attach_story(data)
    return dict(told, viz=visualize(told, removed), viz_version=VIZ_VERSION)


def save_cache(key, cached, pack):
    if not key or not public(cached.get("input")):
        return
    updated = redraw(with_photos(cached, pack))
    with db() as conn:
        conn.execute("UPDATE v2_1 SET result=? WHERE id=?", (json.dumps(updated, ensure_ascii=False), key))


def confirmed(url):
    target = safe_https(url) or safe_icon(url)
    if not target:
        return ""
    request = urllib.request.Request(target, headers={"User-Agent": "Mangroo/2.0 news reader", "Range": "bytes=0-63"})
    try:
        with urllib.request.urlopen(request, timeout=6) as response:
            final = response.geturl()
            if not (safe_https(final) or safe_icon(final)):
                return ""
            blob = response.read(64)
            kind = (response.headers.get("Content-Type") or "").lower()
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return ""
    if blob.startswith((b"GIF8", b"<", b"{")) or "image/gif" in kind or "image/svg" in kind:
        return ""
    loaded = kind.startswith("image/") or blob.startswith((b"\x89PNG", b"\xff\xd8", b"RIFF")) or blob[:4] == b"\x00\x00\x01\x00"
    return target if loaded else ""


def fetch_html(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mangroo/2.0 news reader"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            final = response.geturl()
            if not str(final).lower().startswith("https://"):
                return "", ""
            validate(final)
            return final, response.read(800_000).decode("utf-8", "replace")
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return "", ""


def media_for(url):
    final, html = fetch_html(url)
    if not html:
        return "", ""
    photos, _tables, _page = photos_from(html, final)
    for photo in photos:
        if confirmed(photo.get("url") or ""):
            return photo["url"], ""
    for icon in link_icons(html, final):
        if confirmed(icon):
            return "", icon
    host = urlsplit(final).hostname
    if host:
        icon = confirmed(safe_icon(f"https://{host}/favicon.ico"))
        if icon:
            return "", icon
    return "", ""


def with_rows(data):
    story = data.get("story") if isinstance(data.get("story"), dict) else None
    article = data.get("article") if isinstance(data.get("article"), dict) else {}
    fresh = story_adaptive(article.get("text") or "", data.get("sources") or [])
    if not story or not fresh["rows"]:
        return data
    adaptive = dict(story.get("adaptive_data") or {}, rows=fresh["rows"])
    story = dict(story, adaptive_data=adaptive)
    blueprint = data.get("story_blueprint") if isinstance(data.get("story_blueprint"), dict) else None
    if blueprint is not None:
        blueprint = dict(blueprint, adaptive_data=dict(blueprint.get("adaptive_data") or {}, rows=fresh["rows"]))
    return dict(data, story=story, story_blueprint=blueprint or story)


def paint(rows, found):
    painted = []
    for row in rows or []:
        if not isinstance(row, dict) or not public(row.get("url")):
            painted.append(row)
            continue
        if row["url"] not in found:
            found[row["url"]] = media_for(row["url"])
        image, icon = found[row["url"]]
        if image:
            painted.append(dict(row, image=image))
        elif icon and not row.get("image"):
            painted.append(dict(row, favicon=icon))
        else:
            painted.append(row)
    return painted


def patch_public():
    data = json.loads(SNAP.read_text())
    found = {}
    urls = []
    for index, analysis in enumerate(data["analyses"]):
        merged = upgrade_public(with_rows(dict(analysis, alternatives=paint(analysis.get("alternatives") or [], found))))
        data["analyses"][index] = merged
        url = (merged.get("article") or {}).get("url") or merged.get("input") or ""
        if public(url):
            urls.append(url)
    publish(data)
    with db() as conn:
        for key, raw in conn.execute("SELECT id, result FROM v2_1").fetchall():
            try:
                cached = json.loads(raw)
            except json.JSONDecodeError:
                continue
            url = cached.get("input") or (cached.get("article") or {}).get("url") or ""
            if url not in urls:
                continue
            decision, viz = cached.get("decision"), cached.get("viz")
            updated = with_rows(dict(cached, alternatives=paint(cached.get("alternatives") or [], found)))
            updated["decision"] = decision
            updated["viz"] = viz
            conn.execute("UPDATE v2_1 SET result=? WHERE id=?", (json.dumps(updated, ensure_ascii=False), key))
    return found


def main():
    data = json.loads(SNAP.read_text())
    for index, analysis in enumerate(data["analyses"]):
        url = (analysis.get("article") or {}).get("url") or ""
        pack = live_pack(url) if public(url) else None
        key, cached = cache_for(url)
        merged = with_photos(analysis, pack)
        if cached:
            merged = apply_grounded(merged, grounded(cached))
        merged = upgrade_public(merged)
        cards = []
        for card in merged.get("wiki_cards") or []:
            cards.append(dict(card, thumbnail=card.get("thumbnail") or wiki_thumbnail(card.get("term", ""))))
        data["analyses"][index] = dict(merged, wiki_cards=cards)
        save_cache(key, cached, pack)
    journal_examples(data)
    publish(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-only", action="store_true")
    if parser.parse_args().public_only:
        refresh_public()
    else:
        main()
