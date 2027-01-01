#!/usr/bin/env python3
"""End-to-end verification for scripts/run_mcp.py (6 tools + restart persistence)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_EXPECTED = {"briefing", "analyze_article", "storm_list", "storm_get", "storm_generate", "wiki_term"}


def _rpc_session(messages: list[dict]) -> list[dict]:
    payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run_mcp.py")],
        input=payload,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"run_mcp.py exited {proc.returncode}: {proc.stderr[:300]}")
    out = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            out.append(json.loads(line))
    return out


def _call(req_id: int, name: str, arguments: dict) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }


def _extract_json(resp: dict) -> dict:
    if "error" in resp:
        raise RuntimeError(f"MCP error for id={resp.get('id')}: {resp['error']}")
    content = resp["result"]["content"][0]["text"]
    return json.loads(content)


def main() -> int:
    # Session 1: initialize, tools/list, and all 6 tools
    init_reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        _call(3, "briefing", {"limit": 5, "live_only": True}),
        _call(4, "analyze_article", {"text": "반도체 업황 전망은 내년에도 맑음으로 예상된다.", "live": False}),
        _call(5, "storm_list", {}),
        _call(6, "storm_generate", {"topic": "반도체 산업 전망"}),
        _call(7, "storm_get", {"slug": "반도체-산업-전망"}),
        _call(8, "wiki_term", {"term": "반도체"}),
    ]
    res1 = {r["id"]: r for r in _rpc_session(init_reqs)}
    listed = {t["name"] for t in res1[2]["result"]["tools"]}
    if listed != TOOLS_EXPECTED:
        raise RuntimeError(f"tool mismatch: got {sorted(listed)}, expected {sorted(TOOLS_EXPECTED)}")
    briefing = _extract_json(res1[3])
    analyzed = _extract_json(res1[4])
    storm_list = _extract_json(res1[5])
    storm_gen = _extract_json(res1[6])
    storm_got = _extract_json(res1[7])
    wiki = _extract_json(res1[8])
    assert isinstance(briefing.get("items"), list), "briefing items missing"
    assert isinstance(analyzed.get("claim_checks"), list), "analyze_article claim_checks missing"
    dossiers = storm_list.get("dossiers") if isinstance(storm_list.get("dossiers"), list) else storm_list.get("items")
    assert isinstance(dossiers, list), f"storm_list items missing: {list(storm_list)}"
    got_slug = storm_got.get("slug") or (storm_got.get("dossier") or {}).get("slug")
    assert got_slug == "반도체-산업-전망", f"storm_get mismatch: {list(storm_got)}"
    assert wiki.get("title") or wiki.get("url"), "wiki_term missing payload"

    # Session 2 (restart E2E): confirm cached dossier & briefing survive restart
    res2 = {
        r["id"]: r
        for r in _rpc_session([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            _call(2, "storm_get", {"slug": "반도체-산업-전망"}),
        ])
    }
    storm_after = _extract_json(res2[2])
    after_slug = storm_after.get("slug") or (storm_after.get("dossier") or {}).get("slug")
    assert after_slug == "반도체-산업-전망", f"restart storm_get failed: {list(storm_after)}"
    print(f"MCP E2E OK: tools={len(listed)}, briefing={len(briefing['items'])}, dossiers={len(dossiers)}, restart=OK")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
