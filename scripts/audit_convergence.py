"""Local submission checks. Only public fixtures and a new temporary runtime are served."""
import argparse
import ast
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "v2"
FORGE = ROOT / ".forge"
RECEIPT = FORGE / "submission_receipt.json"
SKILL = ROOT / "skills/mangroo-convergence-audit/SKILL.md"
PYTHON = ROOT / ".venv313/bin/python"
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "tests")]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory():
    paths = sorted((V2 / "web/src").rglob("*.ts*"))
    client = "\n".join(p.read_text() for p in paths)
    routes = set()
    imports = set()
    for path in (V2 / "backend").glob("*.py"):
        tree = ast.parse(path.read_text())
        prefix = ""
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "APIRouter":
                prefix = next(k.value.value for k in node.keywords if k.arg == "prefix")
        for node in tree.body:
            for d in getattr(node, "decorator_list", []):
                if isinstance(d, ast.Call) and getattr(d.func, "attr", "") in ("get", "post"):
                    routes.add(prefix + d.args[0].value)
    calls = set(re.findall(r"fetch\(['`]/api/v2/([^`'?]*)", client))
    calls.update(re.findall(r"post(?:<[^\n]+?>)?\('([^']+)'", client))
    calls.update(s+"/stream" for s in re.findall(r"stream(?:<[^\n]+?>)?\('(\w+)'", client))
    calls.update("library/"+s for s in re.findall(r"desk\.change\(['`]([^'`]+)", client))
    def key(s):
        return re.sub(r"\$?\{[^}]+\}", "{}", s.removeprefix("/api/v2/"))
    unused = sorted(r for r in routes if key(r) not in {key(c) for c in calls})
    modules = {str(p.relative_to(ROOT / "src").with_suffix("")).replace("/", ".")
               for p in (ROOT / "src/mangroo").rglob("*.py") if p.name != "__init__.py"}
    table = (ROOT / "docs/reverse_engineering/convergence.md").read_text()
    decisions = [dict(feature=a.strip(), initial=b, action=c) for a,b,c in
                 re.findall(r"^\|([^|]+)\| (LIVE|DRIFT|MISSING|DORMANT) \| (WIRE_NOW|KEEP_ISOLATED) \|", table, re.M)]
    scope = {}
    for path in (ROOT/"src/mangroo", ROOT/"contracts", ROOT/"docs", ROOT/"lenses",
                 ROOT/"deck", V2/"docs", V2/"backend", V2/"web/src"):
        count = 0
        for _, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in {"node_modules","__pycache__","traces","vendor","dist"}]
            count += sum(Path(name).suffix in (".md",".json",".py",".tsx",".ts",".css",".mjs",".pptx",".pdf")
                         for name in files)
        scope[str(path.relative_to(ROOT))] = count
    missing = [name for name in ("MANGROO_A_TO_Z_GUIDE.md","deck") if not (ROOT/name).exists()]
    skill = SKILL.read_text().splitlines()
    installed = (len(skill) <= 90 and all(any(f"G{i} " in line for line in skill) for i in range(1,6))
                 and str(SKILL.relative_to(ROOT)) in (ROOT/"AGENTS.md").read_text())
    return dict(passed=bool(decisions and installed and routes and not unused), files=scope,
                skill_lines=len(skill), skill_installed=installed, missing=missing, decisions=decisions,
                direct_imports=sorted(modules & imports), dormant_candidates=sorted(modules-imports),
                note="직접 가져오지 않는 구형 모듈 후보. 간접 호출·별도 MCP는 판정표와 동작으로 구분.",
                api_paths=sorted(routes), unconnected_candidates=unused)


def environment():
    allowed = ("PATH","HOME","LANG","TMPDIR","TEMP","TMP","PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    return {k:os.environ[k] for k in allowed if k in os.environ} | {
        "HF_HUB_OFFLINE":"1", "PYTHONDONTWRITEBYTECODE":"1", "NO_PROXY":"localhost,127.0.0.1"}


def tests():
    names = ["v2.backend.tests."+p.stem for p in sorted((V2/"backend/tests").glob("test_*.py"))]
    names += ["test_convergence_entry", "test_02_collectors_hwpx_security",
              "test_18_claim_card_and_lore_boundary", "test_21_chunk_provenance_and_eai_views",
              "test_25_storm_3pack_and_mcp.StormPackTests.test_stdlib_storm_and_mcp"]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(stream=io.StringIO(),verbosity=0).run(suite)
    errors = result.failures + result.errors
    for case, trace in errors:
        print(case.id(), trace.splitlines()[-1].replace(str(ROOT), "."), file=sys.stderr)
    return dict(passed=bool(result.testsRun and result.wasSuccessful() and not result.skipped),
                run=result.testsRun, passed_count=result.testsRun-len(errors)-len(result.skipped)
                -len(result.expectedFailures)-len(result.unexpectedSuccesses),
                failed=[case.id() for case,_ in errors], skipped=[case.id() for case,_ in result.skipped],
                scope=names)


def leaks():
    from scripts.doctor_repo import SECRET_RE_SRC
    secret = re.compile(SECRET_RE_SRC)
    home = re.compile(r"/(?:Users|home)/[^/\s\"']+/|[A-Za-z]:\\Users\\[^\\]+\\")
    names = subprocess.check_output(["git","ls-files","-z","--cached","--others","--exclude-standard"],
                                    cwd=ROOT).decode().split("\0")
    forbidden, flagged = [], []
    scanned = 0
    for name in names:
        path = ROOT/name
        parts = set(Path(name).parts)
        if (path.name == ".env" or path.name.startswith(".env.") and path.name != ".env.example"
                or ".venv313" in parts or path.suffix in (".db",".sqlite3",".sqlite")):
            forbidden.append(name)
            continue
        if (not name or path.is_symlink() or not path.is_file() or path.name.startswith(".env")
                or parts & {"memory","runtime","traces","exports","vendor","node_modules","dist"}
                or path.suffix not in {".md",".py",".tsx",".ts",".js",".css",".mjs",".json",".toml",".yml",".sh"}):
            continue
        text = path.read_text()
        scanned += 1
        if secret.search(text) or home.search(text):
            flagged.append(name)
    return dict(scanned_text_files=scanned, forbidden_files=len(forbidden), pattern_hits=len(flagged),
                passed=not forbidden and not flagged,
                excluded="동결 페이지·HTML·환경 파일 내용·바이너리·개인 기록·제외 폴더")


def persistence(book, tmp):
    from v2.backend import refresh_snapshot
    target = tmp/"snapshot.json"
    with patch.object(refresh_snapshot, "SNAP", target):
        refresh_snapshot.publish(book)
        old = digest(target)
        with patch.object(os, "replace", side_effect=OSError("교체 불가")):
            try:
                refresh_snapshot.publish(book)
            except OSError:
                atomic = digest(target) == old
            else:
                atomic = False
    ledger = json.loads((FORGE/"ledger.json").read_bytes())
    ids = [row["id"] for row in ledger["passes"]]
    fields = {"legacy": ("ledger", dict), "init": ("mode", str), "numeric_triage_freeze": ("checks", dict)}
    def valid_event(row):
        if not row.get("at") or row.get("event") not in fields:
            return False
        key, kind = fields[row["event"]]
        return isinstance(row.get(key), kind) and bool(row[key])
    valid = (ledger["version"] == 1 and bool(ids) and len(ids)==len(set(ids))
             and all(row["status"]=="done" and row["requires"] for row in ledger["passes"])
             and bool(ledger["history"]) and all(map(valid_event, ledger["history"]))
             and all({"name","value"} <= row.keys() for row in ledger["numbers"]))
    size = refresh_snapshot.SNAP.stat().st_size
    return dict(passed=valid and atomic and size<600000 and json.loads(target.read_bytes())==book,
                snapshot_bytes=size, snapshot_kb=size/1000, atomic_failure_preserved=atomic,
                ledger_structure=valid, ledger_passes=len(ids), ledger_unverified=len(ledger["unverified"]))


def truth(book):
    from scripts.doctor_repo import check_provenance
    from v2.backend import research, hydrate, synthesize, unified_bridge
    report = leaks()
    unsupported = blocked = claims = spans = 0
    for item in book["analyses"]+book["claim_examples"]:
        spans += len(unified_bridge.attach(item)["cams"])
        for row in item["sources"]:
            try:
                hydrate.validate(row["url"])
                blocked += int(research.mirror(row["url"]))
            except ValueError:
                blocked += 1
        for claim in item["claims"]:
            claims += 1
            checked = synthesize.checked_claim(claim, item["sources"])
            if claim["verdict"] in ("사실","VERIFIED") and not (
                    checked and checked["verdict"]=="사실" and checked["evidence_indices"]
                    and checked["citations"]==claim.get("citations")
                    and checked["evidence_indices"]==claim.get("evidence_indices")):
                unsupported += 1
    schema = not check_provenance()
    return dict(passed=bool(report["passed"] and claims and spans and not unsupported and not blocked and schema),
                public_claims=claims, verified_without_evidence=unsupported, public_spans=spans,
                blocked_urls=blocked, chunk_schema=schema, leaks=report)


def benchmark(tmp):
    from v2.backend import vault_benchmark as bench
    measurements = {}
    def take(label, **row):
        if label in {"public-gates","public-corpus","storage","integrity","vectors","role-pool","text-storage"}:
            measurements.setdefault(label, []).append(row)
    with patch.object(bench, "show", take):
        bench.benchmark(tmp/"comparison.sqlite3", False)
    storage = measurements["storage"][0]
    dates = measurements["public-corpus"][0]["dates"]
    measurements["passed"] = (dates[0][:4]=="2000" and dates[1][:4]=="2026" and dates[2]==27
                               and storage["records"]==measurements["integrity"][0]["restored"]
                               and storage["after"]<storage["same_fields"])
    return measurements


def prepare(tmp):
    from v2.backend import journal_index, vault_benchmark
    for rel in ("scripts","v2/backend","v2/runtime","v2/web"):
        (tmp/rel).mkdir(parents=True, exist_ok=True)
    for rel in (".venv313","src","contracts","v2/web/dist","v2/web/public","v2/runtime/fastembed"):
        (tmp/rel).symlink_to(ROOT/rel, target_is_directory=True)
    for path in [ROOT/"scripts/launch_mangroo.py", *(V2/"backend").glob("*.py")]:
        shutil.copyfile(path, tmp/path.relative_to(ROOT))
    runtime = tmp/"v2/runtime"
    with closing(vault_benchmark.readonly(V2/"runtime"/journal_index.DB)) as source, \
            closing(sqlite3.connect(runtime/journal_index.DB)) as dest:
        source.backup(dest)
    journal_index.publish_vault(runtime)


@contextmanager
def server(tmp):
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port = s.getsockname()[1]
    cmd = [sys.executable,"-B",str(tmp/"scripts/launch_mangroo.py"),"--smoke","--port",str(port)]
    process = subprocess.Popen(cmd, cwd=tmp, env=environment(), stderr=subprocess.PIPE,
                               stdout=subprocess.DEVNULL, text=True)
    try:
        for line in process.stderr:
            if f"Uvicorn running on http://127.0.0.1:{port}" in line:
                break
        else:
            raise RuntimeError("실행기 기동 실패")
        yield port
    finally:
        process.terminate()
        process.wait(timeout=15)
        process.stderr.close()


def http(port, path, body=None):
    with closing(HTTPConnection("127.0.0.1",port,timeout=15)) as conn:
        conn.request("GET" if body is None else "POST",path,json.dumps(body) if body else None,
                     {"Content-Type":"application/json","Origin":f"http://127.0.0.1:{port}"})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"HTTP {response.status}")
            return json.loads(response.read())


def mcp(port, name, **args):
    message = dict(jsonrpc="2.0",id=1,method="tools/call",params=dict(name=name,arguments=args))
    raw = subprocess.run([str(PYTHON),"-B",str(ROOT/"scripts/run_mcp.py"),"--v2","--port",str(port)],
                         env=environment(), input=json.dumps(message)+"\n", text=True,
                         capture_output=True, timeout=45, check=True)
    result = json.loads(raw.stdout)["result"]
    if result["isError"]:
        raise ValueError(name)
    return json.loads(result["content"][0]["text"])


def integration(tmp, book):
    from v2.tests import submission_visual
    prepare(tmp)
    with server(tmp) as port:
        paths = sorted(http(port,"/openapi.json")["paths"])
        first = mcp(port,"v2_analyze",input="가상장비의 수출이 지난해보다 20% 증가했다.")
        second = mcp(port,"v2_interrogate",input="가상장비의 수출은 매년 증가할 것이다.")
        storm = mcp(port,"v2_storm",id=first["id"],topic="가상장비 수출")
        read = http(port,"/api/v2/reading/"+first["id"])
        journal = []
        for item in book["analyses"][:2]:
            article = item["article"]
            result = http(port,"/api/v2/journal",dict(input=article["title"],source_url=article["url"]))
            choices = result["roles"]["candidates"]
            journal.append(dict(period=result["period"],generation=result["generation"],records=result["total"],
                                roles=[r["role"] for r in choices], missing=result["roles"]["missing"],
                                source_excluded=all(r["url"]!=article["url"] for r in choices),
                                financial_years=[[y["year"] for y in f["years"]] for f in result["financial_statements"]]))
    with server(tmp) as port:
        loaded = http(port, "/api/v2/library/read/"+first["id"])
        with closing(sqlite3.connect((tmp/"v2/runtime/v2.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
            wal = db.execute("PRAGMA journal_mode").fetchone()[0]
            reports = db.execute("SELECT count(*) FROM reports").fetchone()[0]
        restart = (wal=="wal" and reports>0 and loaded["id"]==first["id"] and loaded["input"]==first["input"]
                   and loaded["cams"]==first["cams"] and loaded["claims"]==first["claims"])
        passed = (first["mode"]=="article" and second["mode"]=="claim" and "claim_audit" in second
                  and storm["mode"]=="extractive" and storm["markdown"] and read["sources"]
                  and len(journal[0]["roles"])==4 and all(r["source_excluded"] for r in journal)
                  and any(len(years)==3 for years in journal[0]["financial_years"])
                  and "PINPOINT" in journal[1]["missing"])
        entry = dict(passed=bool(passed), live_api_paths=paths, journal=journal, analysis=first["mode"],
                     interrogation=second["mode"], storm=storm["mode"], launcher="isolated --smoke")
        print("MCP", entry["passed"], "WAL", restart, flush=True)
        visual = safe(submission_visual.run,f"http://127.0.0.1:{port}/",FORGE/"submission_visual",offline=True)
    return dict(entry=entry, restart=restart, mode=wal, visual=visual)


def safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        import traceback
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        failure = dict(passed=False, error=type(exc).__name__, at=f"{Path(frame.filename).name}:{frame.lineno}")
        print(fn.__name__, failure, file=sys.stderr, flush=True)
        return failure


def record(data):
    if RECEIPT.is_file():
        previous = json.loads(RECEIPT.read_bytes())
        failures = previous.get("failed_attempts", [])
        gates = previous["gates"]
        failed = [name for name, gate in gates.items() if not gate["passed"]]
        if failed:
            scenes = [s for view in gates["G4"].get("viewports", []) for s in view["scenes"]]
            failures.append(dict(measured_at=previous["measured_at"], failed_gates=failed,
                                 ledger_structure=gates["G2"].get("ledger_structure"),
                                 failed_tests=gates["G5"]["tests"].get("failed"),
                                 visual_errors=sorted({e for s in scenes for e in s["errors"]}),
                                 failed_scenes=sorted({s["scene"] for s in scenes if not s["passed"]}),
                                 min_contrast=min((s["metrics"]["contrast"]["minimum"] for s in scenes
                                                   if s.get("metrics",{}).get("contrast",{}).get("minimum") is not None),
                                                  default=None)))
        data["failed_attempts"] = failures
    raw = json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n"
    with tempfile.NamedTemporaryFile("w", dir=FORGE, encoding="utf-8", delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(temp,RECEIPT)
        finally:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", action="store_true")
    args = parser.parse_args()
    g1 = inventory()
    if args.inventory:
        print(json.dumps(g1, ensure_ascii=False))
        return int(not g1["passed"])
    if not __debug__:
        raise RuntimeError("검사에는 Python 최적화 모드를 사용하지 마세요.")
    os.chdir(ROOT)
    book = json.loads((V2/"web/public/snapshot_v2.json").read_bytes())
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        g2 = safe(persistence,book,tmp)
        g3 = safe(truth,book)
        build = subprocess.run(["npm","--prefix","web","run","build"],cwd=V2,env=environment())
        regression = safe(tests)
        print("regression",regression.get("passed_count"),regression["passed"],flush=True)
        bench = safe(benchmark,tmp)
        live = safe(integration,tmp,book) if not build.returncode else dict(passed=False,error="build")
    g4 = live.get("visual", live)
    entry = live.get("entry",live)
    dead = sum(len(scene["metrics"]["dead_controls"]) for view in g4.get("viewports",[])
               for scene in view["scenes"] if "metrics" in scene)
    g1.update(dead_controls=dead, passed=bool(g1["passed"] and g4.get("viewports") and not dead
                                             and entry.get("live_api_paths")==g1["api_paths"]))
    g2.update(wal_restart=live.get("restart"),journal_mode=live.get("mode"),
              passed=bool(g2["passed"] and live.get("restart") and regression["passed"]))
    g3["passed"] = bool(g3["passed"] and regression["passed"] and bench["passed"])
    g5 = dict(build_exit=build.returncode, tests=regression, public_benchmark=bench, integration=entry,
              passed=not build.returncode and regression["passed"] and bench["passed"] and entry["passed"])
    gates = dict(G1=g1,G2=g2,G3=g3,G4=g4,G5=g5)
    passed = {k:v["passed"] for k,v in gates.items()}
    print("gates",passed)
    record(dict(measured_at=datetime.now(timezone.utc).isoformat(), gates=gates,
                automated_pass=all(passed.values()), independent_review="미확인", approval_requested=False,
                unverified=["외부 공급자·유료 모델 실호출", "개인 원장과 개인 기록", "고정 페이지를 읽는 루트 전체 검사",
                            "모든 주제에 대한 역할 선정 정확도", "기존 서버 교체·배포", *g4.get("coverage_gaps",[])]))
    return int(not all(passed.values()))


if __name__=="__main__":
    with patch.dict(os.environ, environment(), clear=True):
        raise SystemExit(main())
