"""Read-only adapters. No legacy service, ledger or personal data in model prompts."""
import hashlib
import json
import os
import stat
import sys
import zipfile
from datetime import datetime, timezone
from xml.etree.ElementTree import ParseError

from .hydrate import ROOT, Rejected, source

if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from mangroo.collectors.hwpx_parser import extract_hwpx_text
from mangroo.config import MAX_HWPX_BYTES
from mangroo.storage.chunker import ChunkProvenanceError, validate_provenance
from mangroo.storage.intelligence_views import _statements
from mangroo.storage.read_memory import ReadMemory, document_version
from mangroo.storage.reader_profile import parse_profile_markdown


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hwpx(url, raw):
    try:
        text = extract_hwpx_text(raw)
    except (zipfile.BadZipFile, ValueError, ParseError, RuntimeError, OSError, EOFError):
        raise Rejected("hwpx", "문서 형식이나 압축 해제 한도를 확인해 주세요.") from None
    if not text.strip():
        raise Rejected("hwpx", "문서에서 읽을 수 있는 본문을 찾지 못했습니다.")
    return dict(source(url, text.splitlines()[0][:80], text[:16000]), via="HWPX")


def span(row, field, start, end, quote):
    text = row[field]
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
            or not quote.strip() or text[start:end] != quote):
        raise ChunkProvenanceError("원문 위치 불일치")
    financial = row.get("kind") == "dart" and set(row.get("provenance") or {}) == {
        "revenue_krw", "op_profit_krw", "previous_revenue_krw", "previous_url", "calculation"}
    if "provenance" in row and not financial:
        p = validate_provenance(row["provenance"], text)
        if (row["url"] != p["source_url"] or not p["char_start"] <= start < end <= p["char_end"]):
            raise ChunkProvenanceError("청크 출처 불일치")
    return dict(field=field, char_start=start, char_end=end, source_sha256=digest(text),
                quote_sha256=digest(quote), span_verified=True)


def proofs(data):
    sources = data.get("sources", [])
    result = []
    for i, claim in enumerate(data.get("claims", [])):
        for ref in claim.get("citations", []):
            index = ref["source_index"]
            if (type(index) is not int or not 1 <= index <= len(sources)
                    or ref["field"] not in ("title", "text") or ref["url"] != sources[index-1]["url"]):
                raise ChunkProvenanceError("인용 출처 불일치")
            proof = span(sources[index-1], ref["field"], ref["start"], ref["end"], ref["quote"])
            result.append(dict(proof, claim_index=i, source_index=index, url=ref["url"], role=ref["role"]))
    audit = data.get("claim_audit") or {}
    balance = audit.get("steelman_balance") or {}
    if audit.get("counter_arguments", []) != balance.get("counter", []):
        raise ChunkProvenanceError("반론 근거 불일치")
    for kind, rows in balance.items():
        for ref in rows:
            row = next((r for r in sources if r["url"] == ref["source_url"]), None)
            if not row or digest(row["text"]) != ref["source_sha256"]:
                raise ChunkProvenanceError("가설 근거 판본 불일치")
            proof = span(row, "text", ref["start"], ref["end"], ref["quote"])
            result.append(dict(proof, url=row["url"], role=kind))
    return result


def statements(sources):
    rows = []
    for i, row in enumerate(sources, 1):
        if row.get("rss_only") or row.get("highlights_only") or not row.get("text"):
            continue
        try:
            when = datetime.fromisoformat(row.get("published_at") or "")
            stamp = when.astimezone(timezone.utc).isoformat() if when.tzinfo else when.isoformat()
        except ValueError:
            stamp = ""
        cursor = 0
        for name, role, quote, polarity in _statements(row["text"]):
            start = row["text"].index(quote, cursor)
            cursor = start + len(quote)
            if polarity not in ("support", "oppose") or not quote.strip():
                continue
            proof = span(row, "text", start, cursor, quote)
            rows.append(dict(proof, speaker=name, org_role=role, statement_quote=quote,
                             stance_polarity=polarity, source_index=i, spoken_at=stamp,
                             issue=row.get("issue_tracker_id") or row["title"]))
    previous = {}
    rows.sort(key=lambda r: r["spoken_at"])
    for row in rows:
        # Undated sources can establish order only inside a single document.
        key = (row["speaker"], row["issue"], None if row["spoken_at"] else row["source_index"])
        polarity = row["stance_polarity"]
        row["change"] = "SHIFT" if previous.get(key, polarity) != polarity else "CONSISTENT"
        previous[key] = polarity
    return rows


def attach(data):
    proof = proofs(data)
    if "cams" in data and data["cams"] != proof:
        raise ChunkProvenanceError("저장된 인용 지문 불일치")
    return dict(data, cams=proof, statements=statements(data.get("sources", [])))


def _markdown(directory, name):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return ""
    with os.fdopen(fd, encoding="utf-8") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("일반 문서가 아닙니다.")
        return stream.read()


def reading(data, root, scope):
    try:
        directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    except FileNotFoundError:
        files, profile = {}, {}
    else:
        try:
            files = {name: [s for _, _, s in ReadMemory._entries(_markdown(directory, name).splitlines())]
                     for name in ReadMemory.names}
            profile = parse_profile_markdown(_markdown(directory, "reader_profile.md"))
        finally:
            os.close(directory)
    scope = scope or profile.get("read_scope", "all")
    seen = set()
    for line in files.get("read_log.md", []):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if (isinstance(entry, dict) and entry.get("exposure_kind") == "event" and not entry.get("claim_id")
                and all(isinstance(entry.get(k), str) and entry[k] for k in ("event_id","doc_id","version","read_at"))):
            seen.add((entry["event_id"], entry["doc_id"], entry["version"]))
    visible = []
    for i, row in enumerate(data["sources"], 1):
        p = row.get("provenance") or row
        doc = p.get("doc_id") or digest(row["url"] or row["text"])
        event = p.get("event_id") or doc
        version = document_version(doc, row["title"], row["text"])
        read = (event, doc, version) in seen
        if scope == "all" or (scope == "read_only") == read:
            visible.append(dict(source_index=i, doc_id=doc, event_id=event, version=version,
                                read=read, title=row["title"], url=row["url"]))
    query = data.get("input", "").casefold()
    return dict(scope=scope, sources=visible, manual_entries=len(files.get("my_manual.md", [])),
                redline=any(rule.casefold() in query for rule in files.get("redlines.md", [])))


def journal(text, runtime, source_url):
    from . import journal_search
    result = journal_search.search(text, runtime, source_url)
    if result:
        result["rank_direction"] = "old→new"
    return result
