#!/usr/bin/env python3
"""Share gate for the two-person mangroo repo. Stdlib only."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET_RE_SRC = r"(?:(?<![A-Za-z0-9])sk-|ghp_|gho_|github_pat_|xai-|AIza|AKIA)[A-Za-z0-9_\-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
HOME_MARK = "/" + "Users/"
TEXT_SUFFIXES = {".py", ".md", ".html", ".js", ".ts", ".css", ".yml", ".yaml", ".toml", ".json", ".txt", ".example", ".mdc"}
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".venv313", "venv", "runtime", "traces", ".dot", "dist", "build", ".forge"}


def _fail(rows: list[str]) -> int:
    sys.stdout.write("\n".join(rows) + "\n")
    return 1


def _tracked_leak(rel: str) -> str | None:
    name = Path(rel).name
    if name == ".env" or (name.startswith(".env") and name != ".env.example"):
        return "추적된 환경파일"
    if name.endswith(".db"):
        return "추적된 데이터베이스"
    if "traces" in Path(rel).parts:
        return "추적된 traces"
    return None


def check_python() -> str | None:
    if sys.version_info < (3, 11):
        return f"python: {sys.version.split()[0]} 은 3.11 미만"
    print(f"python: {sys.version.split()[0]} OK")
    return None


def check_sqlite() -> str | None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "wal-check.sqlite3"
        conn = sqlite3.connect(db_path)
        try:
            mode = str(conn.execute("PRAGMA journal_mode=WAL;").fetchone()[0]).lower()
            conn.execute("CREATE VIRTUAL TABLE docs_fts USING fts5(body)")
            conn.execute("INSERT INTO docs_fts(body) VALUES ('확인')")
            hit = conn.execute("SELECT body FROM docs_fts WHERE docs_fts MATCH '확인'").fetchone()
        finally:
            conn.close()
    if mode != "wal" or not hit:
        return "sqlite: WAL 또는 FTS5 사용 불가"
    print("sqlite: WAL+FTS5 OK")
    return None


def check_env() -> None:
    if (ROOT / ".env").is_file():
        print("env: .env 가 있습니다. 커밋하지 말고 이 머신에만 두세요.")
    else:
        print("env: .env 없음 → 오프라인 모드 (LLM 키 없이 결정론 폴백)")


def check_leaks() -> list[str]:
    secret_re = re.compile(SECRET_RE_SRC)
    findings: list[str] = []
    for name in ("AGENTS.md", "README.md", ".env.example"):
        if not (ROOT / name).is_file():
            findings.append(f"{name}:1: 필수 온보딩 문서 없음")
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        findings.append(".:1: git ls-files 실패")
        tracked: list[str] = []
    else:
        tracked = [part.decode("utf-8", "surrogateescape") for part in proc.stdout.split(b"\0") if part]
    for rel in tracked:
        reason = _tracked_leak(rel)
        if reason:
            findings.append(f"{rel}:1: {reason}")
    for root, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            path = Path(root) / name
            if path.name == ".env" or path.suffix == ".db":
                continue
            if path.suffix not in TEXT_SUFFIXES and path.name != ".env.example":
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rel = path.relative_to(ROOT).as_posix()
            for lineno, line in enumerate(text.splitlines(), start=1):
                if secret_re.search(line):
                    findings.append(f"{rel}:{lineno}: 비밀키 패턴")
                if HOME_MARK in line:
                    findings.append(f"{rel}:{lineno}: 개인 절대경로")
    if findings:
        return findings
    print("leaks: 추적 파일·비밀키·개인경로 0건")
    return []


def check_provenance(root=ROOT) -> list[str]:
    schema = root / "contracts/chunk_provenance.schema.json"
    protocol = root / "docs/HARNESS_REVERSE_ENG_PROTOCOL.md"
    missing = [p.name for p in (schema, protocol, root / "docs/ESCALATION_QUEUE.md") if not p.is_file()]
    if missing:
        return missing
    sys.path.insert(0, str(ROOT / "src"))
    from mangroo.storage.chunker import chunk_document, validate_provenance
    try:
        contract = json.loads(schema.read_text(encoding="utf-8"))
        text = "공시 내용을 확인했다.\r\n두 번째 근거다."
        meta = dict(doc_id="audit", event_id="audit", source_id="audit", source_name="검사 표본",
                    source_url="https://example.org/audit", authority_tier="T1",
                    facets={"domain": ["CORP"]},
                    published_at="2026-01-01T00:00:00Z", ingested_at="2026-01-01T00:01:00Z")
        parsed = chunk_document(text, meta=meta)
        for kind in ("parents", "sentences"):
            if not parsed[kind]:
                return [f"missing {kind}"]
            for row in parsed[kind]:
                p = validate_provenance(row["provenance"], text)
                if (set(p) != set(contract["required"]) or not set(p) <= contract["properties"].keys()
                        or p["evidence_quote"] != row["text"] or any(p[k] != v for k, v in meta.items())):
                    return [f"{kind}: invalid chunk provenance"]
    except (KeyError, ValueError, TypeError, OSError) as exc:
        return [f"chunk provenance: {exc}"]
    finally:
        sys.path.pop(0)
    print("chunk provenance: parents + sentences OK")
    return []


def run_tests() -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=ROOT,
        check=False,
    )
    return proc.returncode


def main() -> int:
    problems: list[str] = []
    py_problem = check_python()
    if py_problem:
        problems.append(py_problem)
    sql_problem = check_sqlite()
    if sql_problem:
        problems.append(sql_problem)
    check_env()
    problems.extend(check_provenance())
    problems.extend(check_leaks())
    if problems:
        return _fail(problems)
    return run_tests()


if __name__ == "__main__":
    raise SystemExit(main())
