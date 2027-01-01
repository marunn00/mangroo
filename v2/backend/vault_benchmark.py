"""Read-only measurements. The prototype writes only a new, separate public index."""
import argparse
import hashlib
import json
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from statistics import mean, median
from time import perf_counter_ns

import numpy as np

from . import hydrate, journal_index, lean_vault, research, role_vault, vectors


K = 10
PROMPTS = (
    "연방공개시장위원회 통화정책 성명", "기준금리와 원화 환율", "세계 금융위기와 은행 파산",
    "유럽 단일통화와 유로화", "한국은행의 물가 전망", "미국의 은행 자본 규제",
    "인공지능 반도체 전력 수요", "낸드 가격과 D램 가격의 차이", "전기차 배터리 공급망",
    "중국 철강 수출", "휴대전화와 인터넷 보급", "OpenAI and machine learning",
    "GPU semiconductor manufacturing", "stress test correction", "Federal Reserve discount rate",
    "산업별 설비투자", "인공지능 벤치마크 독립 검증", "메모리 공급 과잉",
    "삼성전자 영업이익", "대출 금리와 금융안정", "신용 위험과 은행 유동성",
    "소비자물가와 에너지", "AI 데이터센터 전력망", "기업의 반도체 투자",
    "경제성장과 고용",
)


def show(label, **data):
    print(label, json.dumps(data,ensure_ascii=False,sort_keys=True),flush=True)


def readonly(path):
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=3)
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def timing(values):
    return dict(n=len(values),p50=round(median(values),4),
                p95=round(sorted(values)[int(np.ceil(.95*len(values)))-1],4))


def measure(fn):
    start = perf_counter_ns()
    result = fn()
    return result,(perf_counter_ns()-start)/1e6


def operations(queries):
    import sqlite_vec
    import zlib
    import zstandard
    path = hydrate.RUNTIME/"v2.sqlite3"
    with closing(readonly(path)) as db:
        db.enable_load_extension(True)
        try:
            sqlite_vec.load(db)
        finally:
            db.enable_load_extension(False)
        page = db.execute("PRAGMA page_size").fetchone()[0]
        sizes = dict(db.execute("SELECT name,sum(pgsize) FROM dbstat GROUP BY name"))
        show("sqlite",version=sqlite3.sqlite_version,main=path.stat().st_size,
             wal=Path(str(path)+"-wal").stat().st_size if Path(str(path)+"-wal").exists() else 0,
             free=page*db.execute("PRAGMA freelist_count").fetchone()[0],tables=sizes)
        for name in ("historical_corpus","corpus_archive","v2_1","article_vec","reports","corp_financials"):
            count = db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
            total = sum(n for t,n in sizes.items() if t==name or t.startswith((name+"_","sqlite_autoindex_"+name+"_")))
            show(name,rows=count,bytes=total,average=round(total/count,2) if count else None)
        show("overlap",unique_urls=db.execute("SELECT count(*) FROM (SELECT url FROM historical_corpus UNION SELECT url FROM corpus_archive)").fetchone()[0],
             unique_bodies=db.execute("SELECT count(*) FROM (SELECT text FROM historical_corpus UNION SELECT text FROM corpus_archive)").fetchone()[0],
             identical=db.execute("SELECT count(*) FROM historical_corpus a JOIN corpus_archive b USING(url) WHERE a.text=b.text").fetchone()[0],
             slots=db.execute("SELECT sum(size) FROM article_vec_chunks").fetchone()[0])
        zstd = zstandard.ZstdCompressor(level=3)
        for name in ("historical_corpus","corpus_archive"):
            raw = compressed = zbytes = 0
            for body, in db.execute(f"SELECT cast(text AS blob) FROM {name}"):
                raw += len(body)
                compressed += len(zlib.compress(body))
                zbytes += len(zstd.compress(body))
            show("codec",table=name,raw=raw,zlib=compressed,zstd3=zbytes)
        fts = "SELECT rowid,rank FROM historical_corpus_fts WHERE historical_corpus_fts MATCH ? ORDER BY rank LIMIT 4"
        knn = "SELECT distance FROM article_vec WHERE embedding MATCH ? AND k=4 ORDER BY distance"
        for query,param in [(fts,q) for q in ("반도체*","그록* OR Grok*","기준금리*")]+[(knn,v) for v in queries]:
            def run():
                return db.execute(query,(param,)).fetchall()
            n = len(run())
            show("operating-ms",query=param if query==fts else "vec",hits=n,**timing([measure(run)[1] for _ in range(100)]))
        assert db.total_changes==0


def comparable_bytes(rows):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE records(id INTEGER PRIMARY KEY,provider TEXT,day TEXT,title TEXT,
                                 excerpt TEXT,url TEXT,vector BLOB);
            CREATE VIRTUAL TABLE terms USING fts5(title,excerpt,tokenize='unicode61');
        """)
        with db:
            db.executemany("INSERT INTO records VALUES (:id,:provider,:day,:title,:excerpt,:url,:vector)", rows)
            db.executemany("INSERT INTO terms(rowid,title,excerpt) VALUES (:id,:title,:excerpt)", rows)
        return db.execute("SELECT sum(pgsize) FROM dbstat").fetchone()[0]


def vector_trials(rows, path, prompts):
    ids = np.array([r["id"] for r in rows])
    matrix = np.frombuffer(b"".join(r["vector"] for r in rows),dtype="<f4").reshape(len(ids),384)
    norms = np.linalg.norm(matrix,axis=1)
    unit = matrix/norms[:,None]
    compact,load_ms = measure(lambda:lean_vault.load(path))
    stored,quant = compact
    assert np.array_equal(stored,ids) and quant.dtype==np.int8 and quant.shape==matrix.shape
    q8 = lean_vault.prepare(stored,quant)
    bits = np.packbits(quant>=0,axis=1)
    counts = np.unpackbits(np.arange(256,dtype=np.uint8)[:,None],axis=1).sum(axis=1,dtype=np.uint8)
    show("vectors",norm_min=float(norms.min()),norm_max=float(norms.max()),fp32=matrix.nbytes,
         int8=quant.nbytes,binary=bits.nbytes,load_ms=round(load_ms,3))

    def exact(query):
        return ids[np.argsort(-(unit@query),kind="stable")[:K]].tolist()

    def cascade(query):
        distances = counts[bits ^ np.packbits(query>=0)].sum(axis=1)
        candidates = np.argsort(distances,kind="stable")[:128]
        return lean_vault.search(stored[candidates],quant[candidates],query,K)

    methods = {"fp32":exact,"int8":lambda q:q8(q,K),"binary128_int8":cascade}
    times = {key:[] for key in methods}
    recalls = {key:[] for key in methods}
    queries = np.array(list(vectors.encoder(hydrate.RUNTIME/"fastembed").embed(prompts)),dtype=np.float32)
    queries /= np.linalg.norm(queries,axis=1,keepdims=True)
    for query in queries:
        target = set(exact(query))
        for label,fn in methods.items():
            result = fn(query)
            assert len(set(result))==K
            recalls[label].append(len(target.intersection(result))/K)
    labels = list(methods)
    for rep in range(6):
        for query in queries:
            for label in labels[rep%3:]+labels[:rep%3]:
                _,ms = measure(lambda:methods[label](query))
                times[label].append(ms)
    for key in methods:
        show("vector-ms",method=key,recall=round(mean(recalls[key]),5),worst=min(recalls[key]),
             examples=recalls[key][:2],**timing(times[key]))
    return matrix,unit,queries


def facets(case,row):
    text = row["title"]+" "+row["excerpt"]
    if case==0:
        return (("대한상공회의소" in text or "대한상의" in text) and "맑음" in text and "11개" in text,
                row["provider"]=="OpenDART" and "연결 실적" in text and "매출" in text and "영업이익" in text,
                ("전력" in text or "전기가" in text) and ("AI" in text or "GPU" in text),
                ("메모리" in text or "낸드" in text) and ("하락" in text or "공급 부족 완화" in text))
    return ("6위" in text and ("자체" in text or "내부" in text),
            None,
            ("그록" in text or "Grok" in text) and ("산업 인프라" in text or "차량" in text),
            any(word in text for word in ("독립 검증","외부 검증","실제 업무 성능을 보장하지")))


def compare(rows,matrix,unit,queries,articles,path):
    from .hydrate import domain
    retrieve,load_ms = measure(lambda:lean_vault.prepare_roles(path))
    show("role-load-ms",elapsed=round(load_ms,3))
    for case,article in enumerate(articles):
        pool = [r for r in rows if r["url"]!=article["url"]]
        dot = dict(zip((r["id"] for r in rows),matrix@queries[case],strict=True))
        original = sorted(pool,key=lambda r:-dot[r["id"]])[:4]
        scores = {r["id"]:float(score) for r,score in zip(rows,unit@queries[case],strict=True)
                  if r["url"]!=article["url"]}
        results = role_vault.select(article["title"],pool,scores)
        assert results.keys()==scores.keys()
        top = sorted(pool,key=lambda r:-scores[r["id"]])[:4]
        balanced = [r for r in pool if results[r["id"]]["selected"]]
        assert len(balanced)<=4 and len({r["url"] for r in balanced})==len(balanced)
        support = Counter(role for r in results.values() for role in r["roles"])
        def compact():
            return retrieve(article["title"],queries[case],article["url"])
        selected = compact()
        elapsed = [measure(compact)[1] for _ in range(10)]
        show("role-pool",case=case,candidates=support,**timing(elapsed))
        for key,value in selected.items():
            show("reason",case=case,id=key,role=value["selected"],detail=value["reason"][:180])
        for method,chosen in (("existing-dot",original),("cosine",top),("roles",balanced),
                              ("vault",[r for r in pool if r["id"] in selected])):
            assert len(chosen)<=4
            if method=="vault":
                assert len(chosen)==len(selected)==len({r["url"] for r in chosen})
                assert all(set(v)=={"selected","roles","reason"} for v in selected.values())
            classified = selected if method=="vault" else results
            eligible = {role for r in chosen for role in classified[r["id"]]["roles"]}
            coverage = [None if case==1 and j==1 else int(any(facets(case,r)[j] for r in chosen))
                        for j in range(4)]
            labels = selected if method=="vault" else results if method=="roles" else {}
            show("case",case=case,method=method,roles=sorted(eligible),facets=coverage,
                 domains=len({domain(r['url']) for r in chosen}),
                 sources=[(r["id"],domain(r["url"]),labels.get(r["id"],{}).get("selected"),
                           r["provider"]) for r in chosen])


def benchmark(path, profile):
    book = json.loads((hydrate.ROOT/"v2/web/public/snapshot_v2.json").read_bytes())
    articles = [s["article"] for s in book["analyses"]]
    assert "반도체" in articles[0]["title"] and "그록" in articles[1]["title"]
    prompts = [a["title"] for a in articles]+[s["input"] for s in book["claim_examples"]]+list(PROMPTS)
    with closing(readonly(hydrate.RUNTIME/journal_index.DB)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute("SELECT rowid id,provider,day,title,excerpt,url,vector FROM records WHERE model=? ORDER BY rowid",(vectors.MODEL,))]
        assert len(rows)==db.execute("SELECT count(*) FROM records").fetchone()[0]
        before = db.execute("""SELECT sum(pgsize) FROM dbstat WHERE name NOT IN
            ('corp_financials','sqlite_autoindex_corp_financials_1','revision')""").fetchone()[0]
        if profile:
            operations([next(r["vector"] for r in rows if r["url"]==a["url"]) for a in articles[:2]])
        digest = hashlib.sha256()
        verdicts = Counter(c["verdict"] for s in book["analyses"]+book["claim_examples"] for c in s["claims"])
        from .synthesize import checked_claim
        checked = [checked_claim(claim,s["sources"]) for s in book["analyses"] for claim in s["claims"]]
        assert verdicts and set(verdicts)=={"불확실"}
        assert all(item and item["verdict"]=="불확실" for item in checked)
        for r in rows:
            hydrate.validate(r["url"])
            assert not research.mirror(r["url"])
            digest.update(json.dumps([r[k] for k in r if k!="vector"],ensure_ascii=False).encode())
            digest.update(r["vector"])
        show("public-gates",checked=len(rows),blocked_in_index=0,verdicts=verdicts,rechecked=len(checked))
        show("public-corpus",dates=db.execute("SELECT min(day),max(day),count(distinct substr(day,1,4)) FROM records").fetchone()[:],
             providers=Counter(r["provider"] for r in rows),urls=len({r["url"] for r in rows}),
             excerpts=len({r["excerpt"] for r in rows if r["excerpt"]}),vectors=len({r["vector"] for r in rows}),
             grok_mentions=Counter(r["provider"] for r in rows if any(word in (r["title"]+r["excerpt"]).lower()
                                                                    for word in ("그록","grok"))))
        control = comparable_bytes(rows)
        _,build_ms = measure(lambda:lean_vault.build(path,rows))
        after = path.stat().st_size
        with closing(readonly(path)) as vault:
            show("text-storage",raw=sum(len(r[k].encode()) for r in rows for k in ("title","excerpt")),
                 distinct=sum(len(s.encode()) for s in {r[k] for r in rows for k in ("title","excerpt")}),
                 stored=vault.execute("SELECT sum(length(payload)) FROM texts").fetchone()[0],
                 pages=dict(vault.execute("SELECT name,sum(pgsize) FROM dbstat GROUP BY name")))
        show("storage",records=len(rows),digest=digest.hexdigest(),before=before,after=after,
             same_fields=control,control_ratio=round(control/after,4),
             before_B=round(before/len(rows),2),after_B=round(after/len(rows),2),ratio=round(before/after,4),
             build_ms=round(build_ms,2),extra=sum(f.stat().st_size for f in path.parent.glob(path.name+"-*")))
        for r in rows:
            restored = lean_vault.get(path,r["id"])
            assert all(restored[k]==r[k] for k in r if k!="vector")
        for expr in ("반도체*","그록* OR Grok*","기준금리*","GPU","inflation"):
            baseline = {r[0] for r in db.execute("SELECT rowid FROM terms WHERE terms MATCH ?",(expr,))}
            assert set(lean_vault.lexical(path,expr,len(rows)))==baseline
        show("integrity",restored=len(rows),fts_sets=5)
    matrix,unit,queries = vector_trials(rows,path,prompts)
    compare(rows,matrix,unit,queries,articles[:2],path)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,help="New SQLite path. Default: disposable scratch file.")
    parser.add_argument("--profile-operating",action="store_true",help="Also measure read-only v2.sqlite3 aggregates.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        benchmark(args.output or Path(scratch)/"lean.sqlite3",args.profile_operating)
