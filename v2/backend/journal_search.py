import hashlib
import json
import re
import sqlite3
import time
import zlib
from contextlib import closing
from datetime import date
from functools import lru_cache

import numpy as np

from . import dispatch, financial, hydrate, lean_vault, research, vectors
from .journal_index import DB, public_snapshot

CONCEPTS = (
    ("반도체", "semiconductor", "semiconductors", "chip", "chips", "memory", "메모리", "하이닉스", "gpu"),
    ("인공지능", "ai", "artificial intelligence", "machine learning", "llm", "openai", "그록", "grok"),
    ("금리", "이자율", "한국은행", "한은", "fomc", "monetary policy", "interest rate", "inflation", "물가"),
    ("배터리", "전기차", "battery", "이차전지"), ("철강", "steel", "포스코"), ("석유화학", "석화", "petrochemical"),
    ("금융위기", "financial crisis", "파산", "bankruptcy"), ("환율", "exchange rate", "외환"),
)
# RRF k=60 keeps a single sparse hit from overwhelming agreement across the two rankings.
RRF_K = 60
WINDOW = 80  # Two top-40 lists, plus a lexical representative per year.
DAMPING = .85
CORRECTION = re.compile(r"정정|수정 공시|바로잡|철회|\b(?:correction|retraction|erratum|corrects)\b", re.I)


def concepts(text):
    text = text.casefold()
    return {group[0] for group in CONCEPTS if any(
        re.search(r"(?<![a-z])"+term+r"(?![a-z])", text) if term.isascii() else term in text
        for term in group)}


def literal(text):
    return {re.sub(r"(?<=[가-힣]{2})(?:만|도)$","",t.lower()) for t in research.nouns(text)
            if t not in research.STOP and not t.endswith("다")}


def terms(text):
    groups = concepts(text)
    words = literal(text)
    words.update(word for group in CONCEPTS if group[0] in groups for word in group)
    return words


def reverse_rank(matrix, dates, corrections, prior):
    # Reverse the ordinary later-to-earlier reference direction on the similarity graph.
    # Self loops and older destinations cannot make a stale report outrank its correction by citation volume.
    similarity = matrix @ matrix.T
    eligible = (dates[:,None] < dates[None,:]) & (similarity > 0)
    weights = np.where(eligible, similarity, 0)
    # Retain nearest successors, not all mentions in the same news cycle.
    neighbors = min(3,len(dates))
    strongest = np.argpartition(-weights, neighbors-1, axis=1)[:,:neighbors]
    graph = np.zeros_like(weights)
    np.put_along_axis(graph, strongest, np.take_along_axis(weights,strongest,axis=1), axis=1)
    graph *= 1 + corrections
    totals = graph.sum(axis=1,keepdims=True)
    transition = np.divide(graph,totals,out=np.tile(prior,(len(dates),1)),where=totals>0)
    rank = prior
    # At 0.85 damping, 100 iterations bound remaining probability error below 2e-7.
    for _ in range(100):
        next_rank = (1-DAMPING)*prior + DAMPING*(rank @ transition)
        if np.linalg.norm(next_rank-rank,1) < 1e-7:
            break
        rank = next_rank
    return rank


_snapshot = (None,None)


def _stamp(path):
    try:
        stat = path.stat()
        return stat.st_ino, stat.st_mtime_ns
    except OSError:
        return None


def corpus(db, path):
    # Load vectors and terms from the same WAL snapshot on the single encoder worker.
    global _snapshot
    generation = db.execute("SELECT generation FROM revision").fetchone()[0]
    key = path, path.stat().st_ino, generation, vectors.MODEL
    cached_key, cached = _snapshot
    if key == cached_key:
        vault, stamp, result = cached
        if _stamp(vault) == stamp:
            return result
    rows, vault = public_snapshot(db, path.parent, generation)
    data = {i:dict(provider=p,day=d,title=t,excerpt=e,url=u) for i,p,d,t,e,u,_ in rows}
    matrix = np.frombuffer(b"".join(r[-1] for r in rows),dtype="<f4").reshape(len(rows),384)
    stamp = _stamp(vault)
    retrieve = None
    if stamp:
        try:
            retrieve = lean_vault.prepare_roles(vault, expected=rows)
        except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError, zlib.error):
            pass
    result = (data, matrix, {i:n for n,i in enumerate(data)}, {row["url"]:i for i,row in data.items()},
              {i:dispatch.url_key(row["url"]) for i,row in data.items()}, generation, retrieve)
    _snapshot = key,(vault, stamp, result)
    return result


@lru_cache(maxsize=1)
def comparisons(path, modified):
    from .synthesize import checked_arguments
    book = json.loads(path.read_bytes())
    result = []
    for item in book.get("claim_examples", []):
        sources = {s["url"]:s for s in item["sources"] if not s.get("rss_only")}
        for arg in item["claim_audit"]["counter_arguments"]:
            if arg in checked_arguments([arg],sources,counter=True):
                result.append((item["input"],arg))
    return result


def counter_matches(text, data, urls):
    path = hydrate.ROOT/"v2/web/public/snapshot_v2.json"
    if not path.is_file():
        return []
    query = literal(text)
    subjects = concepts(text)
    hits = []
    for claim,arg in comparisons(path,path.stat().st_mtime_ns):
        key = urls.get(arg["source_url"])
        if not key or not query.intersection(literal(claim)):
            continue
        if subjects and not subjects.intersection(concepts(claim)):
            continue
        row = data[key]
        if hashlib.sha256(row["excerpt"].encode()).hexdigest() != arg["source_sha256"]:
            continue
        hits.append((key,dict(attack_type=arg["attack_type"],quote=arg["quote"],claim=claim)))
    return hits


def accounts(conn, text):
    from .alternatives import annual_rows, sector_issuers
    article = dict(title=text,text="")
    sectors = sector_issuers(article)
    context = []
    for (name,) in conn.execute("SELECT DISTINCT issuer FROM corp_financials"):
        if name in sectors or research.issuer_mentioned(name,article):
            context.append(dict(issuer=name,years=list(annual_rows(conn,name).values())))
    return financial.financial_statements([],context)


def _roles(retrieve, data, text, vector, excluded):
    from .role_vault import ROLES

    if retrieve is None:
        return None
    try:
        choices = retrieve(text, vector, exclude_ids=excluded)
    except (ValueError, TypeError, RuntimeError, sqlite3.Error, OSError):
        return None
    selected = {}
    for i, choice in choices.items():
        role = choice["selected"]
        row = data[i]
        selected[role] = dict(row, id=i, role=role, reason=choice["reason"],
                              excerpt_sha256=hashlib.sha256(row["excerpt"].encode()).hexdigest())
    return dict(candidates=[selected[r] for r in ROLES if r in selected],
                missing=[r for r in ROLES if r not in selected])


def lookup(text, runtime, source_url=None):
    path = runtime/DB
    if not path.exists():
        return None
    # The encoder reads a short passage. Bound the FTS expression for pasted articles too.
    text = text[:600]
    words = terms(text)
    if not words:
        return None
    start = time.perf_counter()
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=2)) as conn:
        conn.execute("BEGIN")
        data, matrix, positions, urls, url_keys, generation, retrieve = corpus(conn,path)
        statements = accounts(conn,text)
        query = " OR ".join(f'"{w}"*' for w in sorted(words))
        lexical = [r[0] for r in conn.execute("SELECT rowid FROM terms WHERE terms MATCH ? ORDER BY rank",(query,))
                   if r[0] in data]
    if not data:
        return None
    if source_url:
        source = dispatch.url_key(source_url)
        excluded = {i for i, key in url_keys.items() if key == source}
    else:
        excluded = {i for i, row in data.items() if row["title"] == text}
    vector = next(vectors.encoder(runtime/"fastembed").embed([text]))
    scores = matrix @ vector
    keys = list(data)
    semantic = [keys[i] for i in np.argsort(-scores,kind="stable")[:WINDOW//2]]
    fusion = {}
    years = {}
    for i in lexical:
        years.setdefault(data[i]["day"][:4],i)
    hits = counter_matches(text,data,urls)
    for ranking in (lexical[:WINDOW//2],semantic):
        for pos,key in enumerate(ranking,1):
            fusion[key] = fusion.get(key,0)+1/(RRF_K+pos)
    for i in [*years.values(),*(k for k,_ in hits)]:
        fusion.setdefault(i,1/(RRF_K+WINDOW))
    direct = literal(text)
    subjects = concepts(text)
    ids, relevance = [], []
    for i in fusion:
        row = data[i]
        if i in excluded or row["title"] == text:
            continue
        title = literal(row["title"])
        shared = direct & title
        passage = row["title"]+" "+row["excerpt"]
        overlap = subjects & concepts(passage)
        if subjects and not overlap:
            continue
        if not subjects and not shared and not words.intersection(literal(passage)):
            continue
        ids.append(i)
        relevance.append((1+len(shared)) * (1+len(overlap)) * (1+max(0,float(scores[positions[i]]))))
    days = [r["day"] for r in data.values()]
    roles = _roles(retrieve, data, text, vector, excluded)
    result = dict(total=len(data), period=dict(start=min(days), end=max(days)), generation=generation,
                  roles=roles, financial_statements=statements)
    if not ids:
        if not statements and not (roles and roles["candidates"]):
            return None
        return dict(result, timeline=[], related=[], counter=[], rank_ms=0,
                    retrieval_ms=round((time.perf_counter()-start)*1000,3))
    dates = np.array([r["day"] for r in map(data.get,ids)])
    fixes = np.array([bool(CORRECTION.search(data[i]["title"])) for i in ids])
    # Eight-year half-life spans two business cycles; preserve older evidence separately by year.
    age = date.today().year - np.array([int(day[:4]) for day in dates])
    weight = np.array([fusion[i] for i in ids]) * relevance * (1+fixes) * 2**(-age/8)
    then = time.perf_counter()
    rank = reverse_rank(matrix[[positions[i] for i in ids]], dates, fixes, weight/weight.sum())
    end = time.perf_counter()
    # Do not let a recent, weakly related successor win by incoming links alone.
    combined = rank*weight
    combined /= combined.sum()
    order = np.argsort(-combined,kind="stable")
    ranked = {ids[k]:dict(data[ids[k]],rank=round(float(combined[k]),8),
                          pagerank=round(float(rank[k]),8),correction=bool(fixes[k]))
              for k in order}
    rows = list(ranked.values())
    years = {}
    for row in rows:
        years.setdefault(row["day"][:4],row)
    counter = [dict(ranked[i],**arg) for i,arg in hits if i in ranked]
    return dict(result,timeline=[years[y] for y in sorted(years)],related=rows[:6],counter=counter,
                rank_ms=round((end-then)*1000,3),retrieval_ms=round((then-start)*1000,3))


def search(text, runtime, source_url=None):
    if not (runtime/DB).is_file():
        return None
    job = vectors.worker.submit(lookup,text,runtime,source_url)
    try:
        return job.result(timeout=vectors.LOCAL_TIMEOUT)
    except (TimeoutError,sqlite3.Error,OSError,ValueError,ImportError,RuntimeError):
        job.cancel()
        return None


def evidence(article, runtime):
    result = search(article["text"] if article.get("mode")=="claim" else article["title"],
                    runtime,article.get("url"))
    if not result:
        return []
    from .alternatives import annual_sources
    rows = []
    for company in result["financial_statements"]:
        grouped = {y["year"]:dict(url=y["url"],매출액=y["provenance"]["revenue_krw"],
                                   영업이익=y["provenance"]["op_profit_krw"]) for y in company["years"]}
        rows.extend(annual_sources(company["corp"],grouped))
    for row in result["related"]:
        if row["provider"]!="공개 사례" or not row["excerpt"] or row["url"]==article["url"]:
            continue
        if not literal(article["title"]).intersection(literal(row["title"])):
            continue
        kind = "wiki" if hydrate.domain(row["url"]).endswith("wikipedia.org") else "cross"
        rows.append(dict(hydrate.source(row["url"],row["title"],row["excerpt"],row["day"],kind),
                         via="장기 자료 대조"))
    return rows
