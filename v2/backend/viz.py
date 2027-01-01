import re
import sqlite3
from collections import Counter
from datetime import date, timedelta

from .research import ALIASES, STOP, nouns
from .financial import profit_loss

VIZ_VERSION = 6
LANES = ["공시·공식", "주요 보도", "배경·위키", "반대·쟁점"]
CAUSES = ["원화 강세","특허 만료","공급 과잉","설비 투자",*"설비투자 수요 관세 수출 가격 벤치마크 성능 점유율 물가 금융안정 성장 가계부채 경쟁 예산 투자 규제 금리 지원 인상 인하 공급망".split()]
SECTORS = "반도체 철강 석유화학 배터리 자동차 섬유패션 조선 바이오 디스플레이 건설 기계 그록 코딩 인공지능 기준금리 대출 외환시장 원화".split()
PEOPLE = ["의류 생산국","국내 업체","참가 기관",*"대한상공회의소 대한상의 빅테크 머스크 구글 오픈AI 앤트로픽 한국은행 한은 금융기관 중소기업 정부 국회 소비자".split()]
ACTOR = re.compile(r"(?<!\w)[가-힣A-Za-z]{2,}(?:협회|회의소|위원회|연구원|은행|공사|기업|그룹|전자|산업부|장관|대표|노조)(?=[가-힣]{0,2}(?:\W|$))")
FIELD = re.compile(r"(?<!\w)[가-힣]{2,}(?:사업|정책|산업|시장|분야|제도|서비스|법안)")


def day(row):
    try:
        return date.fromisoformat(row["published_at"][:10]).isoformat()
    except (ValueError, KeyError, TypeError):
        return ""


HISTORY_TERMS = ("반도체","철강","석유화학","배터리","자동차","섬유","조선","바이오","디스플레이","금리","환율","기준금리")


def in_business_window(value, today):
    try:
        found = date.fromisoformat(str(value)[:10])
    except ValueError:
        return False
    return today - timedelta(days=365) <= found <= today - timedelta(days=183)


def business_history(sources, today=None):
    today = today or date.today()
    article = next((row for row in sources if row.get("kind")=="article"), sources[0] if sources else {})
    text = f"{article.get('title') or ''} {article.get('text') or ''}"
    terms = [term for term in HISTORY_TERMS if term in text]
    if not terms:
        return []
    from .synthesize import RUNTIME
    path = RUNTIME / "v2.sqlite3"
    if not path.exists():
        return []
    query = " OR ".join(f'"{term}"' for term in terms)
    start, end = (today - timedelta(days=365)).isoformat(), (today - timedelta(days=183)).isoformat()
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return []
    try:
        likes = " OR ".join("c.title LIKE ?" for _ in terms)
        rows = conn.execute(f"""SELECT c.url,c.title,c.published_at,c.channel FROM historical_corpus c
            JOIN historical_corpus_fts f ON f.rowid=c.rowid
            WHERE historical_corpus_fts MATCH ? AND c.published_at>=? AND c.published_at<=?
            AND c.channel IN ('cross','dart') AND ({likes})
            ORDER BY c.published_at LIMIT 8""", (query, start, end, *[f"%{term}%" for term in terms])).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    known = {row.get("url") for row in sources}
    events = []
    for url, title, published, channel in rows:
        if not str(url).startswith("https://") or url in known or not any(term in (title or "") for term in terms):
            continue
        events.append(dict(date=str(published)[:10], lane=LANES[0] if channel=="dart" else LANES[1],
                           title=title, url=url, tier="T1" if channel=="dart" else "T3", weight=1))
    return events


def swimlane(sources, today=None):
    today = today or date.today()
    events = []
    for r in sources:
        if not day(r):
            continue
        lane = {"wiki":2, "opposition":3, "dart":0}.get(r["kind"], 0 if r["tier"]=="T1" else 1)
        events.append(dict(date=day(r), lane=LANES[lane], title=r["title"], url=r["url"], tier=r["tier"], weight=1))
    known = {event["url"] for event in events}
    for extra in business_history(sources, today):
        if extra["url"] not in known:
            events.append(extra)
            known.add(extra["url"])
    events.sort(key=lambda x:x["date"])
    business = [event for event in events if event["lane"] != "배경·위키" and in_business_window(event["date"], today)]
    counts = Counter(e["date"] for e in events)
    return dict(lanes=LANES, events=events, business=business, trend=[dict(date=d,count=n) for d,n in counts.items()])


def bands(parts):
    return [dict(label=label,count=count,tone=tone) for label,count,tone in parts]


def audit(sources, claims, removed):
    rows = []
    external = set()
    for i,r in enumerate(sources,1):
        author = r.get("author","")
        candidate = r.get("highlights_only") or r.get("role")=="historical_context"
        other_outlet = not candidate and i>1 and r["kind"]!="wiki" and r["domain"]!=sources[0]["domain"]
        if other_outlet:
            external.add(r["domain"])
        refs = [j for j,c in enumerate(claims,1) if i==1 or i in c["evidence_indices"]]
        status = {"article":"원문","cross":"비교","opposition":"쟁점","wiki":"배경","dart":"공시"}[r["kind"]]
        if candidate:
            status = "비교 후보"
        rows.append(dict(other_outlet=other_outlet, reporter_or_org=author or r.get("issuer") or r["domain"], byline_type="작성자" if author else "기관" if r.get("issuer") else "매체",
                         media=r.get("sitename") or r["domain"],tier=r["tier"],date=day(r),title=r["title"],url=r["url"],status=status,claim_refs=refs))
    checked = sum(c["verdict"] in ("사실","대체로 사실","반박됨") and bool(c["evidence_indices"]) for c in claims)
    kpi = dict(total=len(sources)+len(removed), independent=len(external), deduped=len(removed),
               verified_ratio=round(checked/len(claims),4) if claims else 0)
    tiers = Counter(s["tier"] for s in sources)
    buckets = bands([("T1 공식",tiers["T1"],"confirmed"),("T2 기관",tiers["T2"],"confirmed"),
                     ("T3 보도",tiers["T3"],"analysis"),("T4 참고",tiers["T4"],"neutral"),("중복·미러 제외",len(removed),"opposing")])
    return dict(kpi=kpi,buckets=buckets,rows=rows,deduped_outlets=removed)


def poster(sources,claims,kpi):
    counts = Counter(r["kind"] for r in sources[1:])
    signals = Counter("forecast" if c["category"]=="forecast" else
                      "opposing" if c["evidence_indices"] and c["verdict"]=="반박됨" else
                      "confirmed" if c["evidence_indices"] and c["verdict"] in ("사실","대체로 사실") else "neutral"
                      for c in claims)
    forecast = any(c["category"]=="forecast" for c in claims)
    headline = "전망과 실적을 구분하세요" if forecast else "외부 검증이 필요합니다"
    if claims and kpi["verified_ratio"]==1:
        headline = "모든 주장에 대조 근거가 있습니다"
    return dict(headline_signal=headline,total_sources=len(sources),independent_count=kpi["independent"],
                deduped_count=kpi["deduped"],total_claims=len(claims),
                claim_bands=bands([("확인",signals["confirmed"],"confirmed"),("전망",signals["forecast"],"forecast"),
                                   ("반박",signals["opposing"],"opposing"),("미확인",signals["neutral"],"neutral")]),
                bands=bands([
                    ("전망 원문" if forecast else "기사 원문",1,"forecast" if forecast else "analysis"),
                    ("공식 공시",counts["dart"],"confirmed"),("비교 보도",counts["cross"],"analysis"),
                    ("쟁점 검색",counts["opposition"],"opposing"),("배경 자료",counts["wiki"],"neutral")]))


def relation(sources):
    groups, links, evidence = {}, Counter(), []
    for i,r in enumerate(sources,1):
        if r["kind"] in ("wiki","dart"):
            continue
        for sentence in dict.fromkeys(re.split(r"\n+|(?<=[.!?])\s+",r["text"])):
            actors = [*ACTOR.findall(sentence), *(p for p in PEOPLE if p in sentence)]
            fields = [s for s in SECTORS if s in sentence] or FIELD.findall(sentence)
            cause = next((c for c in CAUSES if c in sentence),None)
            if not cause or not fields or not actors:
                continue
            who = min(actors,key=sentence.index)
            sector = min(fields,key=sentence.index)
            if len({cause,sector,who})!=3:
                continue
            impact = re.search(re.escape(cause)+r"[^,.]{0,24}(?:때문에|영향으로|힘입어|에 따른|로 인해)",sentence)
            if cause=="설비 투자":
                cause="설비투자"
            groups.update({cause:"요인",sector:"분야",who:"관계자"})
            links[cause,sector] += 1
            links[sector,who] += 1
            evidence.append(dict(source_index=i,excerpt=sentence,cause=cause,sector=sector,actor=who,
                                 kind="영향 서술" if impact else "동시 언급"))
    return dict(nodes=[dict(name=n,group=g) for n,g in groups.items()],
                links=[dict(source=a,target=b,value=n) for (a,b),n in links.items()],evidence=evidence)


def breakdown(sources):
    for i,r in enumerate(sources,1):
        if r.get("financials"):
            return profit_loss(r,i)
    text = sources[0]["text"]
    counts = re.search(r"올해 (\d+)개로 줄었다가 내년에 다시 (\d+)개로",text)
    changed = re.search(r"([가-힣]+)와 ([가-힣]+) 산업 전망도 올해 '([^']+)'에서 '흐림'으로",text)
    if counts and changed and int(counts[2])-int(counts[1])==2:
        prev,curr = map(int,counts.groups())
        tree = [dict(category="업황 부진 업종",prev_label=f"올해 {prev}개",curr_label=f"내년 {curr}개",
                     delta_note=f"+{curr-prev}개",children=[
                         dict(name=n,status="신규 부진",note=changed[3]+" → 흐림") for n in changed.groups()[:2]])]
        steps = [("올해",prev,"total"),(changed[1],1,"delta"),(changed[2],1,"delta"),("내년",curr,"total")]
        for term in ("철강","석유화학","반도체","건설"):
            lines = [s for s in text.splitlines() if term in s and re.search(r"연속|예상|전망",s)]
            if lines:
                tree.append(dict(category=term,prev_label="원문",curr_label="전망",delta_note="참고",
                                 children=[dict(name=term,status="기사 발췌",note=s) for s in lines[:2]]))
    else:
        dates = sorted({day(r) for r in sources if day(r)})
        prev, curr = (["",""]+dates)[-2:]
        steps,tree = [("이전",sum(bool(prev) and day(r)==prev for r in sources),"total")],[]
        for label in LANES:
            events = [e for e in swimlane(sources)["events"] if e["lane"]==label and e["date"] in (prev,curr)]
            if not events:
                continue
            before = sum(e["date"]==prev for e in events)
            after = len(events)-before
            steps.append((label,after-before,"delta"))
            tree.append(dict(category=label,prev_label=f"{prev or '이전'} {before}건",curr_label=f"{curr} {after}건",
                             delta_note=f"{after-before:+}건",children=[dict(name=e["date"],status=e["tier"],note=e["title"]) for e in events]))
        steps.append(("최근",sum(bool(curr) and day(r)==curr for r in sources),"total"))
        if len(dates)<2:
            steps=[]
    return dict(waterfall=[dict(name=n,delta=d,kind=k) for n,d,k in steps],tree=tree)


def basket(sources,cards):
    docs = [(r, s) for r in sources if r["kind"]!="wiki"
            for s in re.split(r"\n+|(?<=[.!?])\s+", r["text"]) if s.strip()]
    if not docs:
        return []
    def hits(term):
        names = [term.split(" (")[0]] + [k for k,v in ALIASES.items() if v==term]
        return {i for i,(_,line) in enumerate(docs) if any(n in line for n in names)}
    card_map = {c["term"]:c for c in cards if c["term"] not in STOP}
    vocab = dict.fromkeys([*card_map,*SECTORS,*CAUSES,*PEOPLE])
    if not card_map:
        vocab.update(dict.fromkeys(w for w in nouns(sources[0]["title"]) if w not in STOP and not w.endswith("다")))
    sets = {word:ix for word in vocab if (ix:=hits(word))}
    output = []
    for base,indices in sets.items():
        if card_map and base not in card_map:
            continue
        subs = []
        for word,other in sets.items():
            common = sorted(indices & other)
            if not common or word in base or base in word or word in ALIASES and ALIASES[word]==base:
                continue
            r,line = docs[common[0]]
            lift = len(common)*len(docs)/(len(indices)*len(other))
            subs.append(dict(term=word,lift=round(lift,2),support=round(len(common)/len(docs),4),blurb=line,url=r["url"]))
        subs.sort(key=lambda t:(t["support"],t["lift"]), reverse=True)
        card = card_map.get(base,{})
        qs = card.get("questions") or [f"{base}의 근거는?",f"{base}의 산업 영향은?",f"{base}가 소비자에게 미칠 영향은?"]
        output.append(dict(keyword=base,support=round(len(indices)/len(docs),4),lift=max((x["lift"] for x in subs),default=0),
                           wiki_summary=card.get("summary",""),wiki_url=card.get("url",""),related_sub=subs[:10],
                           questions=[dict(role=role,q=q) for role,q in zip(("회의","산업","소비"),qs)]))
    return output[:6]


def visualize(result, removed):
    sources,claims = result["sources"],result["claims"]
    board = audit(sources,claims,removed)
    pl = breakdown(sources)
    annual = []
    for issuer in result.get("financial_context",[]):
        years = list(reversed(issuer["years"][:3]))
        if len(years)<3 or any(metric not in year for year in years for metric in ("매출액","영업이익","당기순이익")):
            continue
        previous, current = years[-2], years[-1]
        steps=[]
        tree=[]
        for metric in ("매출액","영업이익","당기순이익"):
            steps += [(str(year["year"]),year[metric],metric) for year in years]
            tree.append(dict(category=metric,prev_label=f"{previous[metric]:,}",curr_label=f"{current[metric]:,}",
                             delta_note=f"{current[metric]-previous[metric]:+,}",children=[
                                 dict(name=f"{year['year']}년",status=year["currency"],note=year["url"],amount=year[metric]) for year in years]))
        annual.append(dict(issuer=issuer["issuer"],unit=current["currency"],period=f"{years[0]['year']}–{current['year']}",
                           url=current["url"],waterfall=[dict(name=name,delta=delta,kind=kind) for name,delta,kind in steps],tree=tree))
    if annual:
        pl = dict(pl,annual=annual,issuers=[row["issuer"] for row in annual])
    return dict(warning_poster=poster(sources,claims,board["kpi"]),swimlane=swimlane(sources),
                relation_sankey=relation(sources),breakdown_pl=pl,
                keyword_basket=basket(sources,result["wiki_cards"]),source_audit=board)
