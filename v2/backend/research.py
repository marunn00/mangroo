import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, timedelta
from urllib.parse import quote

import requests

from .hydrate import BANNED, KEYS, belongs, domain, source, validate
from .financial import disclosures

POOL = ThreadPoolExecutor(9)
MIRRORS = ("collector.com.tr",)


def title_words(title):
    base = re.split(r"\s*(?:\||｜)\s*|\s+[-–—]\s+(?=[^\s]{2,24}$)", title.strip())[0]
    return set(re.findall(r"[가-힣a-z0-9]+", base.casefold()))


def mirror(url):
    host = domain(url)
    return belongs(host, MIRRORS) or bool(re.search(r"(?:^|[.-])(?:collector|scraper|mirror)(?:[.-]|$)", host))


def issuer_mentioned(name, article):
    issuer = re.sub(r"^(?:주식회사|\(주\)|㈜)\s*", "", name.strip())
    if len(issuer)<2:
        return False
    context = article["title"]+"\n"+article["text"]
    return bool(re.search(r"(?<!\w)"+re.escape(issuer)+r"(?:에서|으로|의|은|는|이|가|을|를|도|과|와)?(?!\w)",context,re.I))


def deduplicate(rows):
    from .alternatives import sector_issuers
    kept, tokens, removed, indices = [], [], [], {}
    article = next((r for r in rows if r["kind"]=="article"),None)
    sectors = sector_issuers(article) if article else {}
    for i,row in enumerate(rows, 1):
        if row["kind"]=="dart" and article:
            issuer = row.get("issuer") or row["title"].partition(" ")[0]
            context = dict(article,text=article["text"]+"\n"+article.get("sector_mentions",""))
            if issuer not in sectors and not issuer_mentioned(issuer,context):
                continue
        words = set() if row["kind"]=="dart" else title_words(row["title"])
        if mirror(row["url"]):
            removed.append(row["domain"])
            continue
        match = next((j for j,seen in enumerate(tokens) if row["url"] == kept[j]["url"] or
                      (words and len(words & seen) / len(words | seen) >= .72)), None)
        if match is not None:
            old = kept[match]
            if old["kind"]!="article" and (len(row.get("financials") or [])>len(old.get("financials") or [])
                    or old.get("highlights_only") and not row.get("highlights_only")
                    or row["kind"]=="opposition" and old["kind"]=="cross" and not row.get("highlights_only")):
                kept[match],tokens[match] = row,words
            indices[i] = match+1
            removed.append(row["domain"])
            continue
        kept.append(row)
        tokens.append(words)
        indices[i] = len(kept)
    return kept, removed, indices


STOP = set("기상 맑음 흐림 기상도 청신호 적신호 껑충 제자리 산업 내년 올해 국내 주요 업종 유일 공개 결과 성능 종합 순위 기사 기자 연합뉴스 결정 기존 최근 대비 전망 규모 평가 발표 서울 상승 기준 한국시간".split())
ENTITIES = {
    "반도체": ("Semiconductor", "전자 전기 소자 실리콘 메모리 전도 electrical electronic silicon"),
    "철강": ("Steel", "합금 철강재 철광석 철과 탄소 iron carbon"),
    "석유화학": ("Petrochemical", "화학 석유 원유 에틸렌 petroleum chemical"),
    "일론 머스크": ("Elon Musk", "기업 테슬라 스페이스X 사업가 경영 SpaceX Tesla"),
    "그록 (챗봇)": ("Grok (chatbot)", "인공지능 언어 모델 xAI 챗봇 chatbot model"),
    "인공지능": ("Artificial intelligence", "지능 컴퓨터 기계 학습 intelligence machines"),
    "한국은행": ("Bank of Korea", "중앙은행 통화 금융 화폐 central monetary"),
    "기준금리": ("Bank rate", "은행 통화 대출 이자 금리 interest central"),
    "인플레이션": ("Inflation", "물가 가격 통화 경제 prices economy"),
}
ALIASES = {"석화":"석유화학", "머스크":"일론 머스크", "그록":"그록 (챗봇)", "AI":"인공지능",
           "한은":"한국은행", "물가":"인플레이션"}


def nouns(text):
    return [re.sub(r"(?<=..)(?:에서|으로|보다|의|가|을|를|에|이|는|은|과|와)$", "", t)
            for t in re.findall(r"[가-힣A-Za-z]{2,}", text)]


def entities(text):
    words = nouns(text)
    terms = [name for name in ENTITIES if name in text or any(k in text and v == name for k, v in ALIASES.items())]
    terms += [w for w in words if w not in STOP and w not in ALIASES and len(w) >= 2
              and not w.endswith(("다", "음", "됐다")) and words.count(w) > 1]
    return list(dict.fromkeys(terms))[:3]


def related(term, extract, context):
    if term in STOP or re.search(r"\d", term):
        return False
    domain_words = set(nouns(context)) - STOP - set(nouns(term))
    if term in ENTITIES:
        if term not in context and not any(k in context and v == term for k,v in ALIASES.items()):
            return False
        domain_words.update(ENTITIES[term][1].split())
    else:
        if term not in context:
            return False
    return any(w.casefold() in extract.casefold() for w in domain_words if len(w) >= 2)


def wiki_summary(text):
    ends = re.finditer(r"""(?<!\.)[.!?。！？]["'”’」』)]*(?=\s|$)""", text)
    end = 0
    count = 0
    for match in ends:
        segment = text[end:match.start()].strip()
        if not segment or re.search(r"\b(?:[A-Z]|Dr|Mr|Mrs|Ms|Prof|Inc|Ltd|etc)$",segment):
            continue
        count += 1
        end = match.end()
        if count == 3:
            break
    return text[:end].strip() if count>=2 else ""


def wiki(article, end):
    context = article["title"] + "\n" + article["text"][:2400]
    rows = []
    for term in entities(context):
        if article.get("mode")=="claim" and term not in ENTITIES:
            continue
        for lang, name in (("ko", term), ("en", ENTITIES.get(term, (term,))[0])):
            remaining = end - time.monotonic()
            if remaining <= 0:
                return rows
            url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/" + quote(name.replace(" ", "_"))
            try:
                r = requests.get(url, timeout=min(1.5,remaining), headers={"User-Agent":"Mangroo/2.0 (local news reader)"}, allow_redirects=False)
                if r.status_code != 200:
                    continue
                info = r.json()
                text = info.get("extract", "")
                if info.get("type") != "disambiguation" and related(term, text, context):
                    link = info["content_urls"]["desktop"]["page"]
                    if validate(link).hostname == f"{lang}.wikipedia.org":
                        row = source(link, term, text, info.get("timestamp"), "wiki")
                        from .media import safe_https
                        thumb = safe_https((info.get("thumbnail") or {}).get("source") or "")
                        if thumb:
                            row.update(image=thumb, thumbnail=thumb)
                        rows.append(row)
                        break
            except (requests.RequestException, ValueError, KeyError):
                continue
    return rows


def exa(article, opposition=False, similar=False):
    if not KEYS["EXA_API_KEY"]:
        return []
    if similar and not article["url"]:
        return []
    from .alternatives import relevant, subject_query, topic_terms
    terms = topic_terms(article)
    endpoint = "findSimilar" if similar else "search"
    payload = {"category":"news","numResults":3 if opposition or similar else 5,
               "startPublishedDate":(date.today()-timedelta(days=365)).isoformat()+"T00:00:00Z",
               "excludeDomains":list(BANNED + MIRRORS),
               "contents":{"highlights":{"numSentences":3},"text":{"maxCharacters":1600}}}
    if similar:
        payload["url"] = article["url"]
    else:
        subject = article["title"] if article.get("url") and article.get("mode")!="claim" else subject_query(article)
        if not subject:
            return []
        payload.update(type="auto",query=subject+(" 가장 강력한 반론 반대 근거 반증 위험" if opposition else " 주장을 뒷받침하는 근거 통계 실적"))
    r = requests.post("https://api.exa.ai/"+endpoint, headers={"x-api-key":KEYS["EXA_API_KEY"]},
                      json=payload, timeout=4.8, allow_redirects=False)
    r.raise_for_status()
    rows = []
    for item in r.json()["results"]:
        try:
            validate(item["url"])
        except ValueError:
            continue
        highlights = item.get("highlights") or []
        text = item.get("text") or "\n".join(highlights)
        if item.get("title") and text:
            related_result = bool(item.get("text")) and relevant(item,terms)
            if opposition:
                related_result = related_result and bool(re.search(r"반론|반대|반박|반증|우려|위험|한계|둔화|과잉|하방|리스크",text))
            row = source(item["url"], item["title"], text, item.get("publishedDate"),
                         "opposition" if opposition else "cross")
            row.update(author=item.get("author") or "",highlights=highlights,via="Exa "+endpoint,
                       search_intent="similar" if similar else "opposition" if opposition else "support",
                       relevance="related" if related_result else "candidate",highlights_only=not related_result)
            from .media import safe_https
            image, icon = safe_https(item.get("image") or ""), safe_https(item.get("favicon") or "")
            if image:
                row["image"] = image
            if icon:
                row["favicon"] = icon
            rows.append(row)
    return rows


def dart(article, end=None):
    if not KEYS["OPENDART_API_KEY"]:
        return []
    return disclosures(article, issuer_mentioned, end or time.monotonic()+5)


def research(article, related=()):
    from .alternatives import blocked, excluded, history, local_filings, sector_issuers
    end = time.monotonic()+5
    from .alternatives import JOBS
    hosts = excluded(article)
    mentioned = "\n".join(sector_issuers(article))
    article["sector_mentions"]=mentioned
    jobs = [POOL.submit(fn,article,hosts,end-.1) for fn in JOBS.values()]
    jobs += [POOL.submit(wiki, article, end-.1), POOL.submit(dart, article,end-.1),
             POOL.submit(exa, article, False, False), POOL.submit(exa, article, True, False)]
    if article.get("url") and article.get("mode")!="claim":
        jobs.append(POOL.submit(exa,article,False,True))
    dated = history(article,hosts,related)
    done, pending = wait(jobs, timeout=max(0, end-time.monotonic()))
    for job in pending:
        job.cancel()
    rows = [article]
    trace = []
    for label, job in zip((*JOBS, "위키백과", "전자공시", "Exa 검색 지지 근거", "Exa 최강 반론", "Exa 유사"), jobs):
        if job not in done or job.exception():
            trace.append(label + (" 시간 초과" if job in pending else " 연결 실패"))
            continue
        found = job.result()
        if label in JOBS or label.startswith("Exa"):
            found = [row for row in found if not blocked(row["url"],hosts) and not mirror(row["url"])]
        rows.extend(found)
        trace.append(f"{label} {len(found)}건")
    rows.extend(local_filings(article["title"]+"\n"+article["text"]+"\n"+mentioned))
    rows.extend(dated)
    rows.sort(key=lambda row: bool(row.get("highlights_only")))
    trace.append(f"공개 뉴스 색인 대조 {sum(bool(r.get('rss_only')) for r in dated)}건")
    trace.append(f"저장 기사 후보 {len(dated)}건 · 유사 기사 {sum(r['via']=='유사 기사' for r in dated)}건 포함")
    return rows, trace
