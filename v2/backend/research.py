import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, timedelta
from urllib.parse import quote

import requests

from .hydrate import BANNED, KEYS, belongs, domain, source, validate
from .financial import disclosures

POOL = ThreadPoolExecutor(5)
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
    kept, tokens, removed, indices = [], [], [], {}
    article = next((r for r in rows if r["kind"]=="article"),None)
    for i,row in enumerate(rows, 1):
        if row.get("role")=="local_annual":
            kept.append(row)
            tokens.append(set())
            indices[i]=len(kept)
            continue
        if row["kind"]=="dart" and article:
            issuer = row.get("issuer") or row["title"].partition(" ")[0]
            context = dict(article,text=article["text"]+"\n"+article.get("sector_mentions",""))
            if not issuer_mentioned(issuer,context):
                continue
        words = title_words(row["title"])
        if mirror(row["url"]):
            removed.append(row["domain"])
            continue
        match = next((j for j,seen in enumerate(tokens) if row["url"] == kept[j]["url"] or
                      (words and len(words & seen) / len(words | seen) >= .72)), None)
        if match is not None:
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


def wiki(article, end):
    context = article["title"] + "\n" + article["text"][:2400]
    rows = []
    for term in entities(context):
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
                        rows.append(source(link, term, text[:900], info.get("timestamp"), "wiki"))
                        break
            except (requests.RequestException, ValueError, KeyError):
                continue
    return rows


def exa(article, opposition=False, similar=False):
    if not KEYS["EXA_API_KEY"]:
        return []
    if similar and not article["url"]:
        return []
    endpoint = "findSimilar" if similar else "search"
    payload = {"category":"news","numResults":3 if opposition or similar else 5,
               "startPublishedDate":(date.today()-timedelta(days=365)).isoformat()+"T00:00:00Z",
               "excludeDomains":list(BANNED + MIRRORS),
               "contents":{"highlights":{"numSentences":3},"text":{"maxCharacters":1600}}}
    if similar:
        payload["url"] = article["url"]
    else:
        payload.update(type="auto",query=article["title"]+(" 한계 반론 우려 위험 반대 전망" if opposition else ""))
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
            row = source(item["url"], item["title"], text, item.get("publishedDate"),
                         "opposition" if opposition else "cross")
            row.update(author=item.get("author") or "",highlights=highlights,via="Exa "+endpoint)
            rows.append(row)
    return rows


def dart(article, end=None):
    if not KEYS["OPENDART_API_KEY"]:
        return []
    return disclosures(article, issuer_mentioned, end or time.monotonic()+5)


def research(article):
    from .alternatives import alternatives, excluded, history, local_filings, sector_context
    end = time.monotonic()+5
    from .alternatives import JOBS
    hosts = excluded(article)
    jobs = [POOL.submit(fn,article,hosts,end-.1) for fn in JOBS.values()]
    jobs += [POOL.submit(wiki, article, end-.1), POOL.submit(dart, article,end-.1)]
    done, pending = wait(jobs, timeout=end-time.monotonic())
    for job in pending:
        job.cancel()
    rows = [article]
    trace = []
    for label, job in zip((*JOBS, "위키백과", "전자공시"), jobs):
        if job not in done or job.exception():
            trace.append(label + (" 시간 초과" if job in pending else " 연결 실패"))
            continue
        found = job.result()
        if label in JOBS:
            found = [row for row in found if row["domain"] not in {kept["domain"] for kept in rows}]
        rows.extend(found)
        trace.append(f"{label} {len(job.result())}건")
    dated = history(article,excluded(article))
    mentioned="\n".join(row["issuer"] for row in sector_context(article))
    article["sector_mentions"]=mentioned
    rows.extend(local_filings(article["title"]+"\n"+article["text"]+"\n"+mentioned))
    rows.extend(dated)
    trace.append(f"저장 이력 {len(dated)}건")
    return rows, trace
