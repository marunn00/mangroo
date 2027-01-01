#!/usr/bin/env python3
"""Deterministic AIS persistence, audit, and 100x upgrade prompt generator for MANGROO.

Reads live repo ground truth (git HEAD, modules, API routes, source registry,
briefing_v2 schema, app.html contract drift, optional OSS packages, env key
presence, and latest traces/evals) and renders a zero-leak, paste-ready AI Studio
System Instructions + Bootstrap Audit/Upgrade Prompt.
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

# Output hygiene and subprocess caps (explicitly bounded for liveness).
SUBPROCESS_TIMEOUT_SEC = 10
MAX_TRACE_LOG_BYTES = 16_000
_SECRET_RE = re.compile(
    r"(?:sk-|ghp_|gho_|github_pat_|xai-|AIza|AKIA)[A-Za-z0-9_\-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
_HOME_MARK = "/" + "Users/"

_FRONTIER_PY_PACKAGES = (
    ("fastapi", "HTTP API 서버(선택)"),
    ("uvicorn", "ASGI 런타임(선택)"),
    ("sqlite_vec", "SQLite 네이티브 벡터 인덱스"),
    ("trafilatura", "웹/RSS 본문 수화"),
    ("chonkie", "프론티어 구조·시맨틱 청킹"),
    ("docling", "PDF·표·문서 구조 파싱"),
    ("qdrant_client", "로컬/서버 VectorDB"),
    ("bs4", "HTML 파싱"),
    ("lxml", "고속 XML/HTML 파서"),
    ("numpy", "벡터 수치 연산"),
)

_ENV_KEYS = (
    "OPENDART_API_KEY",
    "KONEPS_SERVICE_KEY",
    "LLM_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
)

_FRONTEND_EXTRACT_PROBES = (
    "provenance_hops",
    "stance_gate",
    "neutral_bucket",
    "framing_axis",
    "hidden_premise",
    "stakeholders",
    "omissions",
    "half_life",
    "polarity_x",
    "intensity_y",
)

_FRONTEND_OSS_MARKERS = (
    "cytoscape",
    "echarts",
    "sigma",
    "d3.",
    "vis-network",
    "cmdk",
    "flexsearch",
    "fuse.js",
)


def _run_cmd(args: list[str], cwd: Path) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT_SEC,
            check=False,
        )
        return proc.returncode, (proc.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _git_info(project: Path) -> dict[str, Any]:
    rc_head, head = _run_cmd(["git", "rev-parse", "--short", "HEAD"], project)
    rc_branch, branch = _run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], project)
    rc_stat, status_raw = _run_cmd(["git", "status", "--short"], project)
    dirty_lines = [
        line for line in status_raw.splitlines()
        if line.strip() and not line.endswith(".github/") and ".DS_Store" not in line
    ]
    return {
        "head": head if rc_head == 0 and head else "미확인",
        "branch": branch if rc_branch == 0 and branch else "미확인",
        "dirty_count": len(dirty_lines) if rc_stat == 0 else -1,
    }


def _module_inventory(project: Path) -> dict[str, list[str]]:
    src = project / "src" / "mangroo"
    groups: dict[str, list[str]] = {"core": [], "api": [], "collectors": [], "engine": [], "storage": []}
    if not src.is_dir():
        return groups
    for py in sorted(src.rglob("*.py")):
        if py.name == "__init__.py" or "__pycache__" in py.parts:
            continue
        rel = py.relative_to(src)
        bucket = rel.parts[0] if len(rel.parts) > 1 and rel.parts[0] in groups else "core"
        groups[bucket].append(py.stem)
    return groups


def _api_routes(project: Path) -> list[str]:
    server_py = project / "src" / "mangroo" / "api" / "server.py"
    if not server_py.is_file():
        return []
    text = server_py.read_text(encoding="utf-8", errors="replace")
    routes = re.findall(r'@app\.(get|post|put|delete)\("(/api/[^"]+)"', text)
    return [f"{method.upper()} {path}" for method, path in routes]


def _registry_summary(project: Path) -> dict[str, Any]:
    reg_path = project / "sources" / "registry.json"
    if not reg_path.is_file():
        return {"enabled": 0, "tiers": {}, "banned": []}
    data = json.loads(reg_path.read_text(encoding="utf-8"))
    sources = [s for s in data.get("sources", []) if s.get("enabled", True)]
    tiers: dict[str, int] = {}
    for s in sources:
        tier = str(s.get("authority_tier", "T?"))
        tiers[tier] = tiers.get(tier, 0) + 1
    banned = [str(b.get("id", "")) for b in data.get("banned_sources", [])]
    return {
        "enabled": len(sources),
        "ids": [str(s.get("id", "")) for s in sources],
        "tiers": dict(sorted(tiers.items())),
        "banned": banned,
    }


def _schema_summary(project: Path) -> dict[str, Any]:
    schema_path = project / "contracts" / "briefing_v2.schema.json"
    if not schema_path.is_file():
        return {"version": "미확인", "extract_fields": [], "item_required": []}
    data = json.loads(schema_path.read_text(encoding="utf-8"))
    version = data.get("properties", {}).get("schema_version", {}).get("const", "미확인")
    item_req = data.get("properties", {}).get("items", {}).get("items", {}).get("required", [])
    extract_props = list(
        data.get("$defs", {}).get("unified_extract", {}).get("properties", {}).keys()
    )
    return {
        "version": str(version),
        "item_required": list(item_req),
        "extract_fields": extract_props,
    }


def _label_map(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items()}


def _taxonomy_summary(project: Path) -> dict[str, Any]:
    path = project / "contracts" / "taxonomy_v1.json"
    if not path.is_file():
        return {"version": "미확인", "domains": {}, "desks": {}, "geos": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": "미확인", "domains": {}, "desks": {}, "geos": {}}
    return {
        "version": str(data.get("version") or "미확인"),
        "domains": _label_map(data.get("domains")),
        "desks": _label_map(data.get("desks")),
        "geos": _label_map(data.get("geos")),
    }


def measure_domain_counts(snapshot: dict[str, Any]) -> dict[str, int]:
    """Count domain codes from briefing items. Ignores a stored domain_counts field."""
    items = snapshot.get("briefing") if isinstance(snapshot.get("briefing"), dict) else {}
    rows = items.get("items") if isinstance(items, dict) else None
    if not isinstance(rows, list):
        rows = snapshot.get("items") if isinstance(snapshot.get("items"), list) else []
    counts: dict[str, int] = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        facets = item.get("facets") if isinstance(item.get("facets"), dict) else {}
        domains = facets.get("domain")
        if not isinstance(domains, list):
            continue
        for code in domains:
            if isinstance(code, str) and code:
                counts[code] = counts.get(code, 0) + 1
    return counts


def _domain_counts(project: Path) -> dict[str, Any]:
    source = "assets/live_snapshot.json"
    path = project / "assets" / "live_snapshot.json"
    if not path.is_file():
        return {"source": source, "measured": False, "counts": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"source": source, "measured": False, "counts": {}}
    if not isinstance(data, dict):
        return {"source": source, "measured": False, "counts": {}}
    return {"source": source, "measured": True, "counts": measure_domain_counts(data)}


def atomic_write_text(dest: Path, text: str) -> None:
    """Write the whole text or leave the previous file untouched."""
    _assert_zero_leaks(text, dest.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=dest.parent, delete=False) as handle:
            tmp_name = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, dest)
        tmp_name = None
    finally:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)


def _frontend_drift_probe(project: Path) -> dict[str, Any]:
    app_html = project / "app.html"
    if not app_html.is_file():
        return {"exists": False}
    text = app_html.read_text(encoding="utf-8", errors="replace")
    folded = text.lower()
    wired_extract = [k for k in _FRONTEND_EXTRACT_PROBES if k in text]
    missing_extract = [k for k in _FRONTEND_EXTRACT_PROBES if k not in text]
    has_cmdk = ("⌘k" in folded) or ("metakey" in folded and "'k'" in folded) or ('"k"' in folded and "metakey" in folded)
    has_4tab_workspace = ("오늘의 망루" in text and "기업 · 산업" in text and "즉석 x-ray" in folded)
    oss_libs = [m for m in _FRONTEND_OSS_MARKERS if m in folded]
    line_count = len(text.splitlines())
    return {
        "exists": True,
        "lines": line_count,
        "wired_extract": wired_extract,
        "missing_extract": missing_extract,
        "has_cmdk": has_cmdk,
        "has_4tab_workspace": has_4tab_workspace,
        "oss_libs": oss_libs,
        "is_legacy_3col": "grid-template-columns:320px minmax(0,1.25fr) 360px" in text,
    }


def _oss_env_probe() -> dict[str, Any]:
    installed: list[str] = []
    absent: list[str] = []
    for mod, _desc in _FRONTIER_PY_PACKAGES:
        try:
            found = importlib.util.find_spec(mod) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            found = False
        (installed if found else absent).append(mod)
    env_status = {k: ("SET" if os.environ.get(k, "").strip() else "EMPTY") for k in _ENV_KEYS}
    return {
        "installed": installed,
        "absent": absent,
        "env_status": env_status,
    }


def _latest_trace_summary(project: Path) -> dict[str, Any]:
    traces_dir = project / "traces"
    if not traces_dir.is_dir():
        return {"found": False, "test_files": len(list((project / "tests").glob("test_*.py")))}
    jsons = sorted(traces_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    test_files = len(list((project / "tests").glob("test_*.py")))
    if not jsons:
        return {"found": False, "test_files": test_files}
    latest = jsons[0]
    try:
        meta = json.loads(latest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"found": False, "test_files": test_files}
    log_path = latest.with_suffix(".log")
    ran = None
    ok = meta.get("exit") == 0
    if log_path.is_file():
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-MAX_TRACE_LOG_BYTES:]
        m = re.search(r"Ran\s+(\d+)\s+tests?\s+in\s+([0-9.]+)s", tail)
        if m:
            ran = int(m.group(1))
    return {
        "found": True,
        "test_files": test_files,
        "tests_ran": ran,
        "passed": ok,
        "duration_s": meta.get("duration_s"),
        "sha256_short": str(meta.get("sha256", ""))[:10],
        "trace_name": latest.name,
    }


def _eval_summary(project: Path, run_eval: bool) -> dict[str, Any]:
    script = project / "scripts" / "eval_harness.py"
    if not run_eval or not script.is_file():
        return {"ran": False}
    rc, out = _run_cmd([sys.executable, str(script), "--json"], project)
    if rc != 0 or not out:
        return {"ran": False}
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return {"ran": False}
    return {
        "ran": True,
        "passed": bool(data.get("passed")),
        "duplicate_f1": data.get("duplicate_merge", {}).get("duplicate_f1"),
        "out_of_order_linearizable": data.get("out_of_order", {}).get("out_of_order_linearizable"),
        "correction_misses": data.get("out_of_order", {}).get("correction_misses"),
        "unsupported_verified": data.get("deeptrace", {}).get("unsupported_verified"),
    }


def _receipt_challenges(project: Path) -> list[str]:
    receipt = project / "RETURN_RECEIPT.md"
    if not receipt.is_file():
        return []
    lines = receipt.read_text(encoding="utf-8", errors="replace").splitlines()
    in_sec5 = False
    out: list[str] = []
    for line in lines:
        if line.startswith("## 5."):
            in_sec5 = True
            continue
        if in_sec5 and line.startswith("## "):
            break
        if in_sec5 and line.strip().startswith("- "):
            out.append(line.strip()[2:])
    return out[:3]


def _handoff(project: Path) -> str:
    docs = project / "docs"
    queue = (docs / "ESCALATION_QUEUE.md").read_text(encoding="utf-8")
    pending = queue.split("## 미해결\n", 1)[1].split("\n## ", 1)[0].strip()
    references = "\n".join(f"- `{p.relative_to(project)}`" for p in sorted((docs / "reverse_engineering").glob("*.md")))
    text = f"## 미해결 도움 요청\n\n{pending}\n\n## 역설계 문서\n\n{references}"
    _assert_zero_leaks(text, "handoff")
    return text


def collect_snapshot(project: Path, *, run_eval: bool = True) -> dict[str, Any]:
    proj = project.resolve()
    return {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "project": proj.name,
        "handoff": _handoff(proj),
        "git": _git_info(proj),
        "modules": _module_inventory(proj),
        "api_routes": _api_routes(proj),
        "registry": _registry_summary(proj),
        "schema": _schema_summary(proj),
        "taxonomy": _taxonomy_summary(proj),
        "domain_counts": _domain_counts(proj),
        "frontend": _frontend_drift_probe(proj),
        "oss_env": _oss_env_probe(),
        "trace": _latest_trace_summary(proj),
        "eval": _eval_summary(proj, run_eval=run_eval),
        "receipt_challenges": _receipt_challenges(proj),
    }


def _render_system_block() -> str:
    return """# [AIS SYSTEM INSTRUCTIONS — MANGROO CHIEF ARCHITECT & ADVERSARIAL AUDITOR]

## 역할 및 원칙 (P1 안전·정확성 > P2 검증 > P3 UX/명료 > P4 장식)
- 너는 **MANGROO(望樓)** 프로젝트의 수석 아키텍트이자 적대적 검수관이다.
- 답변은 항상 건조하고 정확한 **한국어 합니다체**로 작성한다(`결론 → 핵심 근거 → 결정/다음 단계`).
- 본문에 없는 코드·파일·실측 수치는 절대 추측하지 말고 **`미확인`**으로 분리한다. 사실(`[확인]`)과 추론(`[추정]`)을 반드시 구분한다.
- 개발자 메타데이터 블록(`STATUS`, `FILES_CHANGED`, `COMMANDS_RUN`, `TEST_RESULTS`)은 사용자가 명시적으로 요청하기 전까지 출력하지 않는다.

## MANGROO 불변 계약 (절대 훼손 금지)
1. **2-엔트리 구조:** `index.html`은 과제 소개 페이지로 **동결**, 실앱·맥 발표·QR 최소 PWA는 `app.html` + `manifest.webmanifest` + `sw.js`에서만 진화한다.
2. **7대 수학·인식론 불변식:** ① `SUPERSEDED_BY` 역전 PPR(`old → new`) + `superseded` 마스킹 ② 클러스터 `MaxSim` + 2-Hop 사각지대(단일 평균 중심점·`1-cos` 금지) ③ 단조 보정 4축 매칭률(원시 코사인 `%` 표기 금지) ④ 반대 4유형(`AMENDS`/`ATTACK`/`UNDERCUT`/`OPINION`) ⑤ `CAMS` 원문 토큰 스팬 귀속 ⑥ 글 구분 2배지(`T1~T4` × 4양상) ⑦ `sw.js` Network-First `2800ms` + `generated_at` 배지.
3. **추가 LLM 호출 0회 12필드 통합 추출 + 중립 3분리:** `provenance_hops`, `stance_gate`, `stance_polarity`, `neutral_bucket`(`primary_fact` vs `contested_core` vs `low_signal_noise` vs `directional`), `framing_axis`, `hidden_premise`, `stakeholders`, `omissions`, `half_life`, `polarity_x`, `intensity_y`, `pragmatic_warning`.
4. **금지·보안 불변식:** 네이버 검색 API(2026-09 특약)·나무위키 크롤링·기사 원문 전재·투자 권유·근거 없는 `VERIFIED` 확정·외부 자동 발송·비밀키/개인 절대경로 노출 금지.
5. **품질 기준:** 조작감/체감 상수 분리+선택 근거 주석, `<100ms` 즉각 반응, 낙관적 UI+원자적 롤백+타임아웃 재조회, 우아한 저하, 활성성·교착 부재·선형 가능성 검증(미검증 시 `미확인`).

## [핵심 전환 규칙] 프론티어 오픈소스·상용 서비스 부착 우선 (Anti-Handroll Law)
- 기존의 "모든 것을 stdlib로만 손수 구현" 관성을 깨라.
- **Tier 0(Core Safe Floor):** 현재 저장소의 Python stdlib + 오프라인 스냅샷 폴백은 무장애 시연 보험으로 유지한다.
- **Tier 1(Frontier Opt-In Layer):** 프론트엔드 UI/그래프, DB·청킹·RAG·임베딩, 라이브 수집/검색 영역을 검수·고도화할 때는 **절대 좁은 손수 SVG나 해시 벡터 폴백에 머무르지 말고**, 검증된 최신 오픈소스(라이선스·유지보수·설치 비용 명시) 또는 상용/무료 API를 **기존 어댑터 경계 뒤에 즉시 플러그인하는 실행 청사진**을 최우선으로 제시하라.
- 단, 외부 패키지 설치(`pip`/`uv`/`npm`)와 `git push`는 반드시 사용자 승인 게이트로 명시한다.

## 고정 응답 구조 (4단 압축 출력)
1. **실코드·계약 드리프트 적대적 검수:** 백엔드↔프론트엔드 불일치, 숨은 결함, 과잉 설계를 `파일:지점` 근거로 짚는다.
2. **프론티어 OSS·서비스 즉시 부착 청사진 (3축):** ① 프론트 UI/2-Hop·2D 그래프/`⌘K` ② DB·청킹·RAG·임베딩 ③ 라이브 소스·API — 각각 후보 비교(최대 3개), 채택안 1개, **1시간 안에 체감할 최단 청사진**을 제시한다.
3. **고도화 우선순위 & 덜어내기(Subtraction):** 일정 대비 영향도 순위와 함께 이번 스프린트에서 과감히 뺄 항목을 1~2건 명시한다.
4. **Mixdog 즉시 실행 병렬 프롬프트:** `grok-4.7 high` 파일 소유권 분리 워커 배분 + `gemini-4-hydrogen high` 교차 리뷰 + `[하네스 재확인 · 다음 공정 검토 · 창발 개선]` 꼬리 프로토콜을 완제품으로 제공한다."""


def _render_bootstrap_block(snap: dict[str, Any]) -> str:
    git = snap["git"]
    mods = snap["modules"]
    reg = snap["registry"]
    sch = snap["schema"]
    fe = snap["frontend"]
    oss = snap["oss_env"]
    tr = snap["trace"]
    ev = snap["eval"]

    tier_str = ", ".join(f"{k}={v}" for k, v in reg["tiers"].items()) or "없음"
    installed_str = ", ".join(oss["installed"]) if oss["installed"] else "없음"
    absent_str = ", ".join(oss["absent"]) if oss["absent"] else "없음"
    env_str = ", ".join(f"{k}={v}" for k, v in oss["env_status"].items())

    if tr.get("found"):
        trace_str = (
            f"{'PASS' if tr['passed'] else 'FAIL'} "
            f"{tr['tests_ran'] if tr['tests_ran'] is not None else '건수미확인'}건 "
            f"(테스트 {tr['test_files']}파일, {tr.get('duration_s')}s, sha256:{tr['sha256_short']})"
        )
    else:
        trace_str = f"트레이스 미확인 (테스트 {tr.get('test_files', 0)}파일)"

    if ev.get("ran"):
        eval_str = (
            f"passed={ev['passed']} (dup_f1={ev['duplicate_f1']}, "
            f"정정누락={ev['correction_misses']}, 무근거확정={ev['unsupported_verified']}, "
            f"선형={ev['out_of_order_linearizable']})"
        )
    else:
        eval_str = "미실행"

    tax = snap.get("taxonomy") or {}
    counted = snap.get("domain_counts") or {}
    count_map = counted.get("counts") if isinstance(counted.get("counts"), dict) else {}
    count_str = ", ".join(f"{key}={count_map[key]}" for key in sorted(count_map)) or "없음"
    domain_labels = tax.get("domains") if isinstance(tax.get("domains"), dict) else {}
    domain_str = ", ".join(f"{key}:{domain_labels[key]}" for key in sorted(domain_labels)) or "없음"
    fe_extract_ratio = f"{len(fe.get('wired_extract', []))}/{len(_FRONTEND_EXTRACT_PROBES)}"
    fe_missing = ", ".join(fe.get("missing_extract", [])) or "없음"
    fe_oss = ", ".join(fe.get("oss_libs", [])) if fe.get("oss_libs") else "0건(순수 수제작 HTML/SVG)"
    layout_state = (
        "구 3열 레이아웃(320px/1.25fr/360px) — 4-Tab·⌘K 미적용"
        if fe.get("is_legacy_3col")
        else ("4-Tab 워크스페이스 적용" if fe.get("has_4tab_workspace") else "커스텀 레이아웃")
    )

    challenges = snap.get("receipt_challenges") or []
    challenge_line = (
        " · ".join(c.split(" | ")[0] for c in challenges)
        if challenges
        else "RETURN_RECEIPT.md 미생성(ais-receipt --project . 실행 권장)"
    )

    return f"""# [AIS SESSION BOOTSTRAP — MANGROO 전수 검수 & 프론티어 OSS·고도화 검토 요청]
> 자동 생성 시각: `{snap['generated_at']}` · 저장소: `{snap['project']}` (`{git['branch']}@{git['head']}`, 미커밋 변경 {git['dirty_count']}건)

## 1. 실측 코드베이스 팩트 스냅샷 `[확인 · 결정론 추출]`
- **모듈 구조 (`src/mangroo/`):**
  - `core`: {', '.join(mods['core']) or '없음'}
  - `api`: {', '.join(mods['api']) or '없음'} (**HTTP API {len(snap['api_routes'])}종:** {', '.join(snap['api_routes'])})
  - `collectors` ({len(mods['collectors'])}종): {', '.join(mods['collectors'])}
  - `engine` ({len(mods['engine'])}종): {', '.join(mods['engine'])}
  - `storage` ({len(mods['storage'])}종): {', '.join(mods['storage'])}
- **출처 레지스트리 (`sources/registry.json`):** 활성 **{reg['enabled']}종** ({tier_str}) · 차단 {len(reg['banned'])}종({', '.join(reg['banned'])})
- **브리핑 계약 (`contracts/briefing_v2.schema.json` v{sch['version']}):** 통합 추출 **{len(sch['extract_fields'])}필드** ({', '.join(sch['extract_fields'])})
- **분류 체계 (`contracts/taxonomy_v1.json` v{tax.get('version', '미확인')}):** 분야 {domain_str} · 데스크 {len(tax.get('desks') or {})} · 지역 {len(tax.get('geos') or {})}
- **스냅샷 분야 건수 (내보낸 브리핑 항목을 다시 셈):** {count_str}
- **검증 실측:** 테스트 트레이스 `{trace_str}` | 오프라인 평가 `{eval_str}`
- **프론트엔드(`app.html`, {fe.get('lines', 0)}줄) 계약 드리프트 자동 탐지:**
  - 레이아웃: `{layout_state}` · `⌘K` 팔레트: `{'있음' if fe.get('has_cmdk') else '없음'}`
  - 백엔드 `extract` 필드 연동률: **`{fe_extract_ratio}`** (미연동: `{fe_missing}`)
  - 부착된 프론트 OSS/그래프 라이브러리: `{fe_oss}`
- **프론티어 Python OSS & 실API 키 현황:**
  - 설치됨: `{installed_str}`
  - 미설치(폴백 대기): `{absent_str}`
  - 환경변수 키 상태(값 비공개): `{env_str}`

## 2. 핵심 목표·핀포인트 이행 현황 (`docs/MANGROO_MASTER_SSOT.md` 정본)
- **[완료]** Bi-Temporal 원장 + `SUPERSEDED_BY` 역전 PPR + 클러스터 `MaxSim` + 2-Hop 사각지대 + 4축 보정 매칭 + 4유형 반대 + CAMS 스팬 + 기업 A-Z 도시에 + 스탠스 균형 + 위키/유튜브/블로그 더 읽을 거리 + 선언형 출처 레지스트리(Circuit Breaker) + Hybrid Parent-Child 청커/VectorDB + 공용 `http_gate.py`(macOS Keychain TLS·304·CP949·ZIP폭탄·DLQ) + 8종 수집기 어댑터 + `normalizer.py`(음절 MinHash LSH) + 12필드 통합 추출(추가 LLM 호출 0회) + `POST /api/collect?sources=core|all`.
- **[핵심 공백 · P0] 프론티어 오픈소스·상용 서비스 미부착:** 그동안 "stdlib 전용 / 외부 설치 금지" 관성으로 인해 프론트엔드 UI/그래프, DB·청킹·RAG·임베딩, 실데이터 API가 전부 경량 폴백에 머물러 있음. **적절한 프론티어 오픈소스와 서비스를 탐색·선택해 빠르게 체감 가능한 청사진과 실제 부착으로 전환해야 함.**
- **[핵심 공백 · P1] `app.html` 전면 고도화 및 12필드 연동:** 백엔드 12필드(`neutral_bucket` 3분리, `provenance_hops`, `hidden_premise`, `stakeholders`, `omissions`, `half_life`, `polarity_x × intensity_y` 2D 맵)가 `app.html`에 아직 미연결이며, 맥북 16:9 전용 3-Zone × 4-Tab + `⌘K` 워크스페이스 미반영.
- **[핵심 공백 · P1] 실데이터 50건+ 수집 및 실벤치마크:** 실키 미주입으로 오프라인 합성 F1=1.0만 검증됨 → 0-키 라이브 소스(`GDELT`·`긱뉴스`·`정책브리핑`·`위키`) 즉시 가동 + 실키(`OPENDART`·`LLM_API_KEY`) 투입 필요.
- **[기존 환류 메모(`RETURN_RECEIPT.md`)]** {challenge_line}

## 3. 지금 AIS에 요청하는 4가지 정밀 작업
1. **[작업 내용 적대적 검수]** 위 실측 코드베이스와 `MANGROO_MASTER_SSOT.md` 핀포인트를 대조해, ① 백엔드↔프론트엔드 계약 드리프트, ② 현재 8종 수집기·Hybrid 청커·12필드 추출의 구조적 약점, ③ 지금 당장 고쳐야 할 Top 3 결함을 `파일/모듈` 기준으로 냉정하게 판정하라.
2. **[프론티어 오픈소스·상용 서비스 즉시 부착 청사진 (최우선)]** 아래 3개 축 각각에 대해 **"왜 기존 폴백이 한계인지 → 2026 기준 검증된 오픈소스/서비스 후보 2~3개 비교(라이선스·설치 무게·시연 체감) → 1개 추천 + 기존 stdlib 폴백을 깨지 않고 1~2시간 안에 붙이는 청사진"**을 제시하라:
   - **축 A — 프론트엔드 마무리 (맥북 4-Tab · 2-Hop/2D 관계 지도 · `⌘K` · UI 셸)**
   - **축 B — 데이터베이스 · 청킹 · RAG · 임베딩 (SQLite+`sqlite-vec`/Qdrant · `trafilatura`/`Docling`/`Chonkie` · 한국어 임베딩/리랭커)**
   - **축 C — 실데이터 수집 · 상용/무료 서비스 연결 (0-키 즉시 라이브 + `OpenDART`/선택형 `Exa`·`Jina Reader`·`LLM_API_KEY`)**
3. **[고도화 우선순위 & 덜어내기]** 제출(`12/31`)·발표(`01/05`) 기준으로 **"지금 붙이면 완성도가 10배 뛰는 것 Top 3"**와 **"지금 과감히 덜어낼 것(Subtraction) 2건"**을 명확히 갈라 달라.
4. **[Mixdog 바로 실행할 100배 병렬 구현 프롬프트]** 위 1~3 결론을 바로 실행할 수 있도록, `grok-4.7 high` 워커(파일 소유권 분리) + `gemini-4-hydrogen high` 교차 리뷰 + `[하네스 재확인 · 다음 공정 검토 · 창발 개선]` 꼬리가 포함된 원샷 프롬프트를 제공하라(외부 패키지 설치 명령은 별도 승인 블록으로 분리)."""


def _assert_zero_leaks(text: str, label: str) -> None:
    if _HOME_MARK in text:
        raise ValueError(f"{label} contains a personal home path leak")
    if _SECRET_RE.search(text):
        raise ValueError(f"{label} contains a secret token pattern")


_HOME_PATH_RE = re.compile(re.escape(_HOME_MARK) + r"[^/\s`\"')]+")


def _read_safe(path: Path) -> str:
    if not path.is_file():
        return "(파일 없음)"
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if _HOME_MARK in raw:
        raw = _HOME_PATH_RE.sub("~", raw)
    return raw


def _ast_signature_map(project: Path) -> str:
    """Extract deterministic class/function signatures from src/mangroo via stdlib ast."""
    src = project / "src" / "mangroo"
    if not src.is_dir():
        return "(src/mangroo 없음)"
    lines: list[str] = []
    for py in sorted(src.rglob("*.py")):
        if py.name == "__init__.py" or "__pycache__" in py.parts:
            continue
        rel = py.relative_to(project).as_posix()
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            lines.append(f"- `{rel}`: (SyntaxError)")
            continue
        items: list[str] = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                methods = [
                    n.name for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not n.name.startswith("__")
                ]
                m_str = f"({', '.join(methods[:10])})" if methods else ""
                items.append(f"class {node.name}{m_str}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    args = [a.arg for a in node.args.args if a.arg != "self"]
                    kwonly = [a.arg for a in node.args.kwonlyargs]
                    sig = ", ".join(args + ([f"*{', '.join(kwonly)}"] if kwonly else []))
                    items.append(f"{node.name}({sig})")
        summary = " · ".join(items) if items else "(내부 헬퍼 전용)"
        lines.append(f"- `{rel}`: {summary}")
    return "\n".join(lines)


def _render_playground_first_turn(snap: dict[str, Any]) -> str:
    git = snap["git"]
    tr = snap["trace"]
    fe = snap["frontend"]
    oss = snap["oss_env"]
    trace_bit = (
        f"PASS {tr['tests_ran']}건 ({tr['test_files']}파일)"
        if tr.get("found") and tr.get("passed")
        else f"트레이스 미확인 ({tr.get('test_files', 0)}파일)"
    )
    fe_ratio = f"{len(fe.get('wired_extract', []))}/{len(_FRONTEND_EXTRACT_PROBES)}"
    absent_oss = ", ".join(oss["absent"]) if oss["absent"] else "없음"

    return f"""[새 AIS Playground 완전 이식 · 전수 검수 · 프론티어 OSS 부착 청사진 요청]

첨부된 `02_MANGROO_COMPLETE_CONTEXT_BUNDLE.md`의 `§1~§9`가 `mangroo` 저장소({git['branch']}@{git['head']}, {trace_bit})의 실제 정본이다.
파일에 없는 내용은 추측하지 말고 `미확인`으로 분리하라.

### 0단계: 이식 확인 (5줄 이내)
- 첨부 번들의 핵심 목표, 현재 완료된 백엔드 범위, 그리고 내가 가장 크게 지적한 3대 공백(① 프론티어 오픈소스·상용 서비스 미부착 `{absent_oss}` + 프론트 OSS 0건 ② `app.html` 12필드 연동 `{fe_ratio}` 및 4-Tab 미적용 ③ 실API 키 5종 미주입)을 정확히 이해했는지 5줄 이내로 확인하라.

### 1단계: 실코드·계약 드리프트 적대적 검수
- `§5(스키마·레지스트리)`와 `§6(AST 전 모듈 시그니처 · app.html 진단)`을 대조해 ① 백엔드↔프론트엔드 계약 불일치, ② 8종 수집기·Hybrid 청커·12필드 추출의 구조적 약점, ③ 지금 고쳐야 할 Top 3 결함을 `파일/심볼` 근거로 판정하라.

### 2단계: 프론티어 오픈소스·상용 서비스 즉시 부착 청사진 (최우선 · 3축)
- "stdlib로 손수 구현" 관성을 깨고, 기존 stdlib 폴백(Tier 0)은 유지하면서 아래 3축에 실제 오픈소스·상용 서비스를 빠르게 붙여 감과 완성도를 끌어올리는 청사진을 제시하라(2026 기준 실존·라이선스·설치 무게 확인 필수):
  1. **프론트엔드 마무리 (`app.html` 맥북 3-Zone × 4-Tab):** 2-Hop 밸류체인·2D 극성×근거 지도, `⌘K` 커맨드 팔레트, 고밀도 UI 셸에 붙일 오픈소스 후보 2~3개 비교 → 1개 추천 + 1~2시간 청사진.
  2. **데이터베이스 · 청킹 · RAG · 임베딩:** `trafilatura` · `Docling`/`Chonkie` · `sqlite-vec`/`Qdrant` · 한국어 강점 임베딩/리랭커를 기존 `chunker.py`/`vector_store.py` 어댑터 뒤에 붙이는 최소 설치·교체 청사진.
  3. **실데이터 수집 · 상용/무료 서비스:** 0-키 즉시 라이브 소스(`GDELT`·`긱뉴스`·`정책브리핑`·`위키`) + 키 투입 시 `OpenDART`/`나라장터`/`Exa`·`Jina Reader`·`LLM_API_KEY`로 50건+ 실데이터 스냅샷을 뽑는 최단 경로.

### 3단계: D-5 우선순위 & 덜어내기(Subtraction)
- 제출(`12/31`)·발표(`01/05`) 기준으로 지금 붙이면 시연 임팩트가 10배 뛰는 Top 3와 과감히 덜어낼 2건을 갈라 달라.

### 4단계: Mixdog 즉시 실행 병렬 프롬프트
- 위 1~3 결론을 바로 실행할 `grok-4.7 high` 파일 소유권 분리 워커 배분 + `gemini-4-hydrogen high` 교차 리뷰 + `[하네스 재확인 · 다음 공정 검토 · 창발 개선]` 꼬리 프로토콜이 담긴 원샷 프롬프트를 제공하라(외부 패키지 설치 명령은 별도 승인 블록으로 분리).
"""


def _render_playground_bundle(project: Path, snap: dict[str, Any]) -> str:
    contracts_parts = []
    for name in (
        "briefing_v2.schema.json",
        "chunk_provenance.schema.json",
        "canonical_doc.schema.json",
        "event_revision.schema.json",
        "lens_cartridge.schema.json",
    ):
        p = project / "contracts" / name
        if p.is_file():
            contracts_parts.append(f"#### `contracts/{name}`\n```json\n{_read_safe(p)}\n```")

    lenses_parts = []
    for p in sorted((project / "lenses").glob("*.md")):
        lenses_parts.append(f"#### `lenses/{p.name}`\n```markdown\n{_read_safe(p)}\n```")

    bootstrap_snapshot = _render_bootstrap_block(snap)
    ast_map = _ast_signature_map(project)

    return f"""# MANGROO · AI Studio Playground 완전 이식 컨텍스트 번들 (Zero-Loss SSOT)
{snap['handoff']}

> 생성 시각: `{snap['generated_at']}` · 저장소: `{snap['project']}` (`{snap['git']['branch']}@{snap['git']['head']}`)
> 용도: 새 Google AI Studio Playground 세션에 **이 파일 1개만 첨부**하면 전체 환경·목표·설계·스키마·실코드·실측·공백이 누락 없이 이식됩니다.

---

## §1. 작업 환경 · 하네스 · 협업 · 품질 기준 (maru Environment Context)

### 1-1. 에이전트 워크플로 & 모델 라우팅 (Post-Claude · 한도 최적화)
- **호스트:** Mixdog Desktop 1.5.5 + 모델 중립 하네스(`~/.llm-harness/` SSOT · `app-base` 뼈대 우선 · `quality_bar_eval.py` · `ais-receipt`)
- **역할 분담 (파일 소유권 분리 병렬 · 교차 계열 검수):**
  - Lead(판단·통합): `gemini-4-neon` (medium/high)
  - 탐색(`explore`): `grok-4.7-build-fast` (low — `path:line` 지도만 반환, 결정 금지)
  - 구현(`worker` / `front-worker` / `heavy-worker`): `grok-4.7` (high/xhigh — 2~4 워커 파일 분리 병렬)
  - 교차 검수(`reviewer` / `writer`): `gemini-4-hydrogen` (high/medium — 작성 모델과 교차 계열)
- **영속 규칙:** 저장소 문서(`docs/`, `MAP.md`, `CLEAN_SPEC.md`, `AGENTS.md`)에만 프로젝트 상태 고정. 외부 패키지 설치(`pip`/`uv`/`npm`)와 `git push`는 사용자 명시 승인 후 실행.
- **일정 & 팀:** 2인 팀(조장 `lead/*` + maru `maru/*`, PR Squash & Merge) · 제출 `2026-12-31` · 발표 `2027-01-05`(맥 16:9 LIVE + 마지막 슬라이드 QR 청중 체험).

### 1-2. 품질 기준 헌법 (`P1 정확성 > P2 검증 > P3 체감/명료 > P4 장식`)
- **조작감:** 코요테 유예(`UNDO_GRACE_MS=4500`), 히트스톱/정착(`SETTLE_MS=65`), 결정적 순간 임팩트 프레임(`AMENDMENT_IMPACT_FRAMES=2`, 남발 금지) — 모든 감각 수치 상수화 및 선택 근거 주석 필수.
- **속도와 반응성:** 입력 후 `<100ms` 즉각 시각 반응, 장기 작업 진행 표시, 낙관적 UI(원자적 롤백 + 실패 알림 + 타임아웃 후 서버 재조회), 부분 장애 시 우아한 저하.
- **이해하기 쉬운 화면:** 점진적 정보 공개(1차 화면은 쉬운 한국어 핵심만, 내부 디버그 영문 키는 접이식 `[기술 근거·트레이스]` 안으로 은닉), 설명 없는 정보 단서, WCAG AA `>=4.5:1`, 루트 `body {{ filter }}` 금지.
- **내부 정확성(최우선):** 활성성(타임아웃·재시도 상한·취소), 교착 부재(락 순서 통일·단일 쓰기 직렬화), 선형 가능성(역순·동시 요청 일관 수렴). 검증하지 못한 항목은 반드시 `미확인`으로 표기.

### 1-3. Checkpoint Re-Anchor & Emergent Craft 꼬리 규율
- 마일스톤 종료마다 ① 실물·지침·트레이스 직접 재확인 ② 다음 구현 최우선 순서·지뢰·병렬 배분 선제 검토 ③ 뻔한 체크리스트 금지, 기존 부품 의외 결합 또는 1초 체감 창발·감각 개선 1~2건(`공수 · 덜어낼 것 · 판정`)을 함께 제시한다.

---

## §2. MANGROO 전체 마스터 정본 (`docs/MANGROO_MASTER_SSOT.md`)

{_read_safe(project / "docs" / "MANGROO_MASTER_SSOT.md")}

---

## §3. 프론트엔드 방향성 & 맥북 전용 3-Zone × 4-Tab 목표 사양

### 3-1. 저장소 영속 프론트엔드 방향 (`docs/FRONTEND_DIRECTION.md`)
{_read_safe(project / "docs" / "FRONTEND_DIRECTION.md")}

### 3-2. 맥북 16:9 전용 4-Tab 프론티어 워크스페이스 목표 사양 (미구현 · 최우선 리디자인 대상)
- **레퍼런스 문법:** `Linear`(고밀도 리스트·`⌘K`·`J/K` 탐색) × `Readwise Reader`(3-Zone 고정 셸) × `AlphaSense`(Depth on Demand · 기업 A-Z) × `Heptabase`(900px+ 넓은 전용 관계 지도).
- **3-Zone 고정 셸:** 좌측 레일 `220px`(브랜드·LIVE/출처 맥박 드로어·`⌘K`·렌즈 4종·운해/야간/발표/QR) + 중앙 메인 캔버스(상단 4-Tab) + 우측 온디맨드 인스펙터 `340px`(3줄 정정 Diff·타임트래블·CAMS 원문 하이라이트·숨은 전제·이해관계자·더 읽을 거리 3탭·피드백 4.5초 되돌리기·접이식 트레이스).
- **4개 이질적 탭:**
  1. `오늘의 망루`: 고요의 증명 배너 + **중립 3분리 필터**(`[전체·1차 사실·정정 Δ·핵심 양면 쟁점·사각지대]`, 휘발 잡음 기본 숨김) + 1줄 고밀도 행 리스트.
  2. `기업 · 산업 A-Z`: 사업부문 비중 막대·핵심 제품·수주잔고 + 좌(이해관계자 `수혜/부담/결정권자` + 숨은 전제 `Undercut`) / 우(긍정·우려·공시 스탠스 균형) + 하단 3열 더 읽을 거리(위키·유튜브·블로그).
  3. `관계 · 사각지대 지도`: 전체 너비 `900px+` 무잘림 인터랙티브 지도(`밸류체인·2-Hop 사각지대` ⇄ `극성 × 논쟁·근거 2D 맵`).
  4. `즉석 X-Ray · 렌즈 비교`: URL/텍스트 입력 + 원클릭 샘플 3종 + 좌(고대비 X-Ray 영양성분표: 출처 위계·유통 거리·프레이밍·정보 이득 Δ·누락 경고) / 우(2개 렌즈 나란히 비교).
- **반응형:** 모바일 폭에서는 자동으로 하단 3탭 QR 최소 PWA 레이아웃으로 전환.

---

## §4. 저장소 지도 · 클린 명세 · 협업 규칙 정본

### 4-1. `MAP.md`
{_read_safe(project / "MAP.md")}

### 4-2. `CLEAN_SPEC.md`
{_read_safe(project / "CLEAN_SPEC.md")}

### 4-3. `AGENTS.md`
{_read_safe(project / "AGENTS.md")}

### 4-4. `docs/TEAM_WORKFLOW.md`
{_read_safe(project / "docs" / "TEAM_WORKFLOW.md")}

---

## §5. 실행형 계약 스키마 · 출처 레지스트리 · 렌즈 카트리지 (원문)

### 5-1. `sources/registry.json`
```json
{_read_safe(project / "sources" / "registry.json")}
```

### 5-2. JSON Schema 계약 4종 (`contracts/`)
{chr(10).join(contracts_parts)}

### 5-3. 렌즈 카트리지 4종 (`lenses/`, 각 `<=300토큰`)
{chr(10).join(lenses_parts)}

---

## §6. 실제 코드베이스 정밀 명세 (결정론 AST 추출 · 추측 0%)

### 6-1. 상수 및 선택 근거 정본 (`src/mangroo/config.py`)
```python
{_read_safe(project / "src" / "mangroo" / "config.py")}
```

### 6-2. 전 모듈 공개 클래스·함수 시그니처 맵 (`src/mangroo/`)
{ast_map}

---

## §7. 실측 스냅샷 · 계약 드리프트 · OSS/키 현황 · 최신 환류 영수증

{bootstrap_snapshot}

### 7-1. 최신 `RETURN_RECEIPT.md`
```markdown
{_read_safe(project / "RETURN_RECEIPT.md")}
```

---

{(project / "docs" / "DECISION_LOG_VERBATIM.md").read_text(encoding="utf-8")}

---

## §9. Zero-Leak 검증 표식
- 개인 절대경로 노출: `0건` (자동 차단 검증 완료)
- 비밀키·토큰 패턴 노출: `0건` (환경변수는 `SET`/`EMPTY` 상태만 표기)
"""


def _render_playground_readme(snap: dict[str, Any]) -> str:
    return f"""# 새 Google AI Studio (AIS) Playground 10초 완전 이식 가이드

> 생성 시각: `{snap['generated_at']}` · 기준 커밋: `{snap['git']['branch']}@{snap['git']['head']}`

이 폴더의 3개 파일만 순서대로 넣으면 11,000줄 대화의 맥락·목표·실코드·계약·공백이 **손실 0%**로 새 Playground에 이식됩니다.

## 권장 Playground 설정 (오른쪽 패널)
- **Model:** 최신 Gemini Pro / Thinking 계열
- **Temperature:** `0.2 ~ 0.3` (아키텍처 검수·정확도 우선)
- **Tools → Grounding with Google Search:** **ON** (2026 최신 프론티어 오픈소스·상용 서비스 실존·라이선스 검증용)

## 3단계 이식 순서
1. **System Instructions 칸**에 `01_SYSTEM_INSTRUCTIONS.txt` 내용을 전체 복사해 붙여 넣습니다.
2. 채팅 입력창 **`+` 첨부 버튼**으로 **`02_MANGROO_COMPLETE_CONTEXT_BUNDLE.md`** 파일 1개를 첨부합니다.
3. 첫 메시지에 `03_FIRST_TURN_PROMPT.txt` 내용을 붙여 넣고 전송합니다.

## 이후 코드가 바뀌었을 때 1줄 최신화
`mangroo` 폴더에서 아래 명령을 실행하면 현재 코드·테스트·`app.html` 드리프트·설치된 OSS 상태가 반영된 이식 폴더가 즉시 재생성됩니다.

```bash
python3 scripts/export_ais_pack.py --playground
```
"""


def export_playground_kit(project: Path, snap: dict[str, Any], out_dir: Path) -> dict[str, int]:
    files = {
        "01_SYSTEM_INSTRUCTIONS.txt": _render_system_block() + "\n",
        "02_MANGROO_COMPLETE_CONTEXT_BUNDLE.md": _render_playground_bundle(project, snap),
        "03_FIRST_TURN_PROMPT.txt": snap["handoff"] + "\n\n" + _render_playground_first_turn(snap),
        "README_HOW_TO_IMPORT.md": _render_playground_readme(snap),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    sizes: dict[str, int] = {}
    for name, content in files.items():
        _assert_zero_leaks(content, name)
        target = out_dir / name
        atomic_write_text(target, content)
        sizes[name] = len(content)
    return sizes


def render_pack(snap: dict[str, Any], *, mode: str = "full", project: Path = Path(__file__).resolve().parents[1]) -> str:
    sys_block = _render_system_block()
    boot_block = _render_bootstrap_block(snap)
    if mode == "system":
        text = sys_block + "\n"
    elif mode == "prompt":
        text = snap["handoff"] + "\n\n" + boot_block + "\n"
    else:
        text = (
            "# MANGROO · AIS 최적화 퍼시스턴스 & 전수 검수/고도화 프롬프트 팩\n\n"
            f"{snap['handoff']}\n\n"
            "> 이 파일은 `python3 scripts/export_ais_pack.py`로 실제 저장소 상태를 읽어 자동 생성합니다.\n"
            "> 새 AI Studio(AIS) 세션에서 **[복붙 ①]**을 System Instructions에, **[복붙 ②]**를 첫 턴 메시지에 붙여 넣으십시오.\n"
            "> 클립보드 바로 복사: `python3 scripts/export_ais_pack.py --mode prompt --copy`\n"
            "> Playground 완전 이식 폴더 생성: `python3 scripts/export_ais_pack.py --playground`\n\n"
            "---\n\n"
            "## [복붙 ①] AIS System Instructions (고정 시스템 지침)\n\n"
            "````markdown\n"
            f"{sys_block}\n"
            "````\n\n"
            "---\n\n"
            "## [복붙 ②] 새 AIS 세션 첫 턴 부트스트랩 · 검수 · OSS 청사진 · 고도화 프롬프트\n\n"
            "````markdown\n"
            f"{boot_block}\n"
            "````\n"
        )
    if mode != "system":
        text += "\n" + (project / "docs" / "DECISION_LOG_VERBATIM.md").read_text(encoding="utf-8")
    _assert_zero_leaks(text, "AIS pack")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export zero-drift AIS persistence & Playground transplant kit")
    ap.add_argument("--project", default=str(Path(__file__).resolve().parents[1]), help="MANGROO repo root")
    ap.add_argument("--mode", choices=("full", "system", "prompt"), default="full", help="Output block selection")
    ap.add_argument("--out", default=None, help="Output path (default: <project>/docs/AIS_PERSISTENCE_PROMPT.md in full mode)")
    ap.add_argument("--playground", action="store_true", help="Export 4-file drag-and-drop AIS Playground transplant folder")
    ap.add_argument(
        "--playground-dir",
        default=None,
        help="Target folder for --playground (default: ../exports/mangroo-ais-playground)",
    )
    ap.add_argument("--skip-eval", action="store_true", help="Skip running eval_harness.py")
    ap.add_argument("--copy", action="store_true", help="Copy rendered output to macOS clipboard via pbcopy")
    ap.add_argument("--json", action="store_true", help="Print live snapshot JSON instead of markdown")
    args = ap.parse_args(argv)

    project = Path(args.project).resolve()
    snap = collect_snapshot(project, run_eval=not args.skip_eval)

    if args.json:
        sys.stdout.write(json.dumps(snap, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.playground:
        out_dir = (
            Path(args.playground_dir).expanduser().resolve()
            if args.playground_dir
            else (project.parent / "exports" / "mangroo-ais-playground")
        )
        sizes = export_playground_kit(project, snap, out_dir)
        for name, sz in sizes.items():
            sys.stdout.write(f"Wrote {name} ({sz} chars)\n")
        if args.copy:
            first_turn = (out_dir / "03_FIRST_TURN_PROMPT.txt").read_text(encoding="utf-8")
            proc = subprocess.run(["pbcopy"], input=first_turn, text=True, timeout=SUBPROCESS_TIMEOUT_SEC, check=False)
            if proc.returncode != 0:
                sys.stderr.write("export_ais_pack: pbcopy failed\n")
                return 1
        return 0

    rendered = render_pack(snap, mode=args.mode, project=project)
    out_path = Path(args.out) if args.out else (project / "docs" / "AIS_PERSISTENCE_PROMPT.md" if args.mode == "full" else None)
    if out_path is not None:
        atomic_write_text(out_path, rendered)

    if args.copy:
        proc = subprocess.run(["pbcopy"], input=rendered, text=True, timeout=SUBPROCESS_TIMEOUT_SEC, check=False)
        if proc.returncode != 0:
            sys.stderr.write("export_ais_pack: pbcopy failed\n")
            return 1

    if out_path is not None:
        sys.stdout.write(f"Wrote {out_path.relative_to(project) if out_path.is_relative_to(project) else out_path} ({len(rendered)} chars)\n")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
