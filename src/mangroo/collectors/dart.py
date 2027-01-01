"""OpenDART primary-source collector (last_reprt_at=N, 14-digit rcept_no, correction detection)."""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import sqlite3
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt, official_today, run_with_receipt
from mangroo.collectors.normalizer import finish_doc, http_cache_path
from mangroo.collectors.registry import attach_source_meta
from mangroo.collectors.http_gate import fetch_url, reject_zip_bomb
from mangroo.config import DEFAULT_FIXTURES_DIR, FETCH_TIMEOUT_SEC
from mangroo.security import sanitize_untrusted_text

OPENDART_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
OPENDART_CORP_CODE_URL = "https://opendart.fss.or.kr/api/corpCode.xml"
OPENDART_DOCUMENT_URL = "https://opendart.fss.or.kr/api/document.xml"
OPENDART_COMPANY_URL = "https://opendart.fss.or.kr/api/company.json"
OPENDART_FNLTT_URL = "https://opendart.fss.or.kr/api/fnlttSinglAcnt.json"
DART_VIEWER_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcept_no={rcept_no}"
_RCEPT_RE = re.compile(r"^\d{14}$")
_CORP_RE = re.compile(r"^\d{8}$")
_CORRECTION_PREFIX_RE = re.compile(r"^(?:\[기재정정\]|\[첨부정정\]|\[첨부추가\]|\[정정\])\s*")
_TABLE_TAGS = {"table", "tbl"}
_CELL_TAGS = {"td", "th", "tc"}

# The corp list changes slowly and the ZIP is large, so don't download it every run.
CORP_CACHE_TTL_SEC = 30 * 24 * 3600


def build_dart_query_url(
    *,
    api_key: str,
    bgn_de: str = "20261215",
    end_de: str = "20261222",
    page_no: int = 1,
    page_count: int = 50,
) -> str:
    """Build OpenDART list.json URL with last_reprt_at=N required to preserve correction chains."""
    params = urllib.parse.urlencode(
        {
            "crtfc_key": api_key,
            "bgn_de": bgn_de,
            "end_de": end_de,
            "last_reprt_at": "N",
            "page_no": page_no,
            "page_count": page_count,
        }
    )
    return f"{OPENDART_LIST_URL}?{params}"


def build_corp_code_url(api_key: str) -> str:
    """Live corp-code URL. OpenDART serves the ZIP at corpCode.xml, never a .xml.zip path."""
    params = urllib.parse.urlencode({"crtfc_key": api_key})
    return f"{OPENDART_CORP_CODE_URL}?{params}"


def _query_url(base: str, params: dict[str, str]) -> str:
    return f"{base}?{urllib.parse.urlencode(params)}"


def _normalize_dart_item(raw: dict[str, Any]) -> dict[str, Any]:
    rcept_no = str(raw.get("rcept_no") or "").strip()
    if not _RCEPT_RE.fullmatch(rcept_no):
        raise ValueError(f"Invalid 14-digit OpenDART rcept_no: '{rcept_no}'")

    report_nm = sanitize_untrusted_text(str(raw.get("report_nm") or ""))
    corp_code = str(raw.get("corp_code") or "unknown").strip()
    corp_name = sanitize_untrusted_text(str(raw.get("corp_name") or ""))
    is_correction = bool(
        raw.get("is_correction")
        or "[기재정정]" in report_nm
        or "[첨부정정]" in report_nm
        or report_nm.startswith("[정정]")
    )
    base_report = _CORRECTION_PREFIX_RE.sub("", report_nm).strip() or report_nm
    event_id = f"dart:{corp_code}:{base_report}"

    rcept_dt = str(raw.get("rcept_dt") or rcept_no[:8])
    published_at = str(
        raw.get("published_at")
        or f"{rcept_dt[:4]}-{rcept_dt[4:6]}-{rcept_dt[6:8]}T00:00:00Z"
    )
    body_text = sanitize_untrusted_text(
        str(raw.get("body_text") or f"{corp_name} {report_nm} (접수번호 {rcept_no})")
    )
    summary = body_text[:280]
    url = DART_VIEWER_URL.format(rcept_no=rcept_no)

    doc = {
        "doc_id": f"dart:{rcept_no}",
        "source": "dart",
        "external_id": rcept_no,
        "rcept_no": rcept_no,
        "event_id": event_id,
        "event_seq": rcept_no,
        "title": f"{corp_name} — {report_nm}" if corp_name else report_nm,
        "summary": summary,
        "raw_text": body_text,
        "url": url,
        "is_correction": is_correction,
        "published_at": published_at,
        "facts": dict(raw.get("facts") or {}),
        "meta": {
            "corp_code": corp_code,
            "corp_name": corp_name,
            "base_report": base_report,
            "last_reprt_at": "N",
        },
    }
    return finish_doc(attach_source_meta(doc, "dart_filings"))


_DART_MESSAGES = {
    "000": "정상입니다.",
    "010": "등록되지 않은 키입니다.",
    "011": "사용할 수 없는 키입니다.",
    "013": "조회된 데이터가 없습니다.",
    "020": "요청 제한을 초과하였습니다.",
    "100": "필드의 부적절한 값입니다.",
}


def _dart_diagnostic(status: Any, message: Any) -> tuple[str | None, str | None]:
    if not isinstance(status, str) or not re.fullmatch(r"[0-9]{3}", status):
        return None, None
    # Never forward a reflected credential, signed URL or arbitrary provider text.
    if isinstance(message, str) and re.fullmatch(r"[가-힣][가-힣 .,()]*", message.strip()):
        return status, message.strip()
    return status, _DART_MESSAGES.get(status, "공시 조회 오류입니다.")


def dart_health(conn: sqlite3.Connection) -> dict[str, str | None]:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(source_health)")}
    status = message = None
    if {"dart_status", "dart_message"} <= columns:
        row = conn.execute(
            "SELECT dart_status, dart_message FROM source_health WHERE source_id = 'dart'"
        ).fetchone()
        if row is not None:
            status, message = _dart_diagnostic(row[0], row[1])
    return {"dart_status": status, "dart_message": message}


def parse_dart_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    status, message = _dart_diagnostic(payload.get("status"), payload.get("message"))
    if status is None:
        raise ValueError("Invalid OpenDART list response")
    if status == "013":
        return []
    if status != "000":
        raise RuntimeError(f"OpenDART API error status={status}: {message}")
    if not isinstance(payload.get("list"), list):
        raise ValueError("Invalid OpenDART list response")
    return [_normalize_dart_item(item) for item in payload["list"]]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _contains_table(elem: ET.Element) -> bool:
    if _local(elem.tag) in _TABLE_TAGS:
        return True
    for node in elem.iter():
        if node is not elem and _local(node.tag) in _TABLE_TAGS:
            return True
    return False


def _xml_lines(root: ET.Element) -> list[str]:
    lines: list[str] = []

    def walk(elem: ET.Element) -> None:
        if _local(elem.tag) in _TABLE_TAGS:
            for tr in elem.iter():
                if _local(tr.tag) != "tr":
                    continue
                cells = [
                    " ".join("".join(child.itertext()).split())
                    for child in list(tr)
                    if _local(child.tag) in _CELL_TAGS
                ]
                if any(cells):
                    lines.append(" | ".join(cells))
            return
        if any(_contains_table(child) for child in list(elem)):
            if elem.text and elem.text.strip():
                lines.append(" ".join(elem.text.split()))
            for child in list(elem):
                walk(child)
            return
        text = " ".join("".join(elem.itertext()).split())
        if text:
            lines.append(text)

    walk(root)
    return lines


class _FilingHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._table = 0
        self._in_cell = False
        self._cell: list[str] = []
        self._row: list[str] = []
        self._text: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in {"script", "style"}:
            self._skip += 1
        elif name == "table":
            self._flush()
            self._table += 1
        elif self._table and name == "tr":
            self._row = []
        elif self._table and name in {"td", "th"}:
            self._in_cell = True
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in {"script", "style"} and self._skip:
            self._skip -= 1
            return
        if name in {"td", "th"} and self._in_cell:
            self._row.append(" ".join("".join(self._cell).split()))
            self._in_cell = False
            self._cell = []
        elif name == "tr" and self._table:
            if any(self._row):
                self.lines.append(" | ".join(self._row))
            self._row = []
        elif name == "table" and self._table:
            self._table -= 1
        elif name in {"p", "div", "li", "h1", "h2", "h3"} and not self._table:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_cell:
            self._cell.append(data)
        elif not self._table:
            self._text.append(data)

    def _flush(self) -> None:
        text = " ".join("".join(self._text).split())
        self._text = []
        if text:
            self.lines.append(text)

    def close(self) -> None:
        super().close()
        self._flush()


def _html_lines(text: str) -> list[str]:
    parser = _FilingHTMLParser()
    parser.feed(text)
    parser.close()
    return parser.lines


def extract_document_text(zip_bytes: bytes, *, limit: int = 500_000) -> str:
    """Read an OpenDART document.xml ZIP (text plus pipe-joined tables)."""
    reject_zip_bomb(zip_bytes)
    lines: list[str] = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        names = [
            info.filename
            for info in archive.infolist()
            if not info.is_dir() and info.filename.lower().endswith((".xml", ".html", ".htm", ".xhtml"))
        ]
        if not names:
            names = [info.filename for info in archive.infolist() if not info.is_dir()]
        for name in names:
            raw = archive.read(name)
            try:
                lines.extend(_xml_lines(ET.fromstring(raw)))
            except ET.ParseError:
                from mangroo.collectors.http_gate import decode_bytes

                text, _encoding = decode_bytes(raw)
                lines.extend(_html_lines(text))
    # 500_000 chars: an 80-page filing must stay searchable without pinning unbounded memory.
    merged = sanitize_untrusted_text("\n".join(lines))
    return merged[:limit]


def _as_epoch(now: Any) -> float:
    if isinstance(now, dt.datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=dt.timezone.utc)
        return now.timestamp()
    if isinstance(now, dt.date):
        return dt.datetime(now.year, now.month, now.day, tzinfo=dt.timezone.utc).timestamp()
    if isinstance(now, (int, float)):
        return float(now)
    if isinstance(now, str):
        parsed = dt.datetime.fromisoformat(now)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    raise TypeError("now must be an epoch, date, or datetime")


def _corp_conn(cache_path: str | Path) -> sqlite3.Connection:
    if str(cache_path) == ":memory:":
        raise ValueError("cache_path must be a file, not :memory:")
    conn = sqlite3.connect(str(cache_path), timeout=5)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS corp_code_map (
            lookup_key TEXT PRIMARY KEY,
            corp_code TEXT NOT NULL,
            stored_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dart_seen (
            rcept_no TEXT PRIMARY KEY,
            stored_at REAL NOT NULL
        )
        """
    )
    return conn


def _parse_corpcode_zip(blob: bytes) -> dict[str, str]:
    reject_zip_bomb(blob)
    mapping: dict[str, str] = {}
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".xml")]
        if not names:
            raise ValueError("CORPCODE.xml missing from corp-code ZIP")
        names.sort(key=lambda name: (0 if "corpcode.xml" in name.lower() else 1, name.lower()))
        root = ET.fromstring(archive.read(names[0]))
    for node in root.iter():
        if _local(node.tag) != "list":
            continue
        fields = {_local(child.tag): (child.text or "").strip() for child in list(node)}
        code = fields.get("corp_code", "")
        if not _CORP_RE.fullmatch(code):
            continue
        if fields.get("corp_name"):
            mapping[fields["corp_name"]] = code
        if fields.get("stock_code"):
            mapping[fields["stock_code"]] = code
    return mapping


def resolve_corp_code(
    name_or_stock: str,
    *,
    corp_xml: bytes | None = None,
    cache_path: str | Path,
    now: Any,
) -> str:
    """Map corp_name or stock_code to an 8-digit corp_code, cached for CORP_CACHE_TTL_SEC."""
    key = name_or_stock.strip()
    if not key:
        raise KeyError("empty corp lookup")
    now_ts = _as_epoch(now)
    conn = _corp_conn(cache_path)
    try:
        if corp_xml is None:
            row = conn.execute(
                "SELECT corp_code, stored_at FROM corp_code_map WHERE lookup_key = ?",
                (key,),
            ).fetchone()
            if row and now_ts - float(row[1]) < CORP_CACHE_TTL_SEC:
                return str(row[0])
            raise KeyError(f"corp code not found: {key}")
        mapping = _parse_corpcode_zip(corp_xml)
        code = mapping.get(key)
        if not code:
            raise KeyError(f"corp code not found: {key}")
        for lookup, corp_code in mapping.items():
            conn.execute(
                """
                INSERT INTO corp_code_map(lookup_key, corp_code, stored_at) VALUES (?, ?, ?)
                ON CONFLICT(lookup_key) DO UPDATE SET
                    corp_code = excluded.corp_code,
                    stored_at = excluded.stored_at
                """,
                (lookup, corp_code, now_ts),
            )
        conn.commit()
        return code
    finally:
        conn.close()


def _is_new_or_correction(item: dict[str, Any], cache_path: str | Path | None) -> bool:
    if item.get("is_correction"):
        return True
    if not cache_path:
        return True
    conn = _corp_conn(cache_path)
    try:
        row = conn.execute("SELECT 1 FROM dart_seen WHERE rcept_no = ?", (item["rcept_no"],)).fetchone()
    finally:
        conn.close()
    return row is None


def _mark_seen(cache_path: str | Path | None, rcept_no: str) -> None:
    if not cache_path:
        return
    conn = _corp_conn(cache_path)
    try:
        conn.execute(
            """
            INSERT INTO dart_seen(rcept_no, stored_at) VALUES (?, ?)
            ON CONFLICT(rcept_no) DO UPDATE SET stored_at = excluded.stored_at
            """,
            (rcept_no, _time_now()),
        )
        conn.commit()
    finally:
        conn.close()


def _time_now() -> float:
    return dt.datetime.now(dt.timezone.utc).timestamp()


def _attach_live_details(
    items: list[dict[str, Any]],
    *,
    api_key: str,
    fetcher: Callable[..., Any] | None,
    timeout: float,
    cache_path: str | Path | None,
) -> None:
    from mangroo.collectors.dossier import map_company_json, map_fnltt_singl_acnt

    deadline = _time_now() + max(0.8, min(timeout * 0.55, 2.8)) if fetcher is None else None
    for item in items:
        if not _is_new_or_correction(item, cache_path):
            finish_doc(item)
            continue
        if deadline is not None and (deadline - _time_now()) < 0.35:
            finish_doc(item)
            continue
        req_timeout = min(timeout, max(0.5, deadline - _time_now())) if deadline is not None else timeout
        rcept_no = str(item["rcept_no"])
        corp_code = str(item.get("meta", {}).get("corp_code") or "")
        year = str(item.get("published_at") or rcept_no)[:4]
        enriched = False
        doc_url = _query_url(OPENDART_DOCUMENT_URL, {"crtfc_key": api_key, "rcept_no": rcept_no})
        try:
            doc = fetch_url(
                doc_url,
                timeout=req_timeout,
                fetcher=fetcher,
                cache_path=http_cache_path(doc_url, cache_path),
                source_id="dart",
                attempts=1 if fetcher is None else 3,
            )
            if doc.error or doc.not_modified or not doc.body:
                raise RuntimeError(doc.error or "empty document")
            text = extract_document_text(doc.body)
            if text:
                item["raw_text"] = text
                item["summary"] = text[:280]
                finish_doc(item)
            enriched = True
        except Exception:
            item["meta"]["document_status"] = "degraded"
        if _CORP_RE.fullmatch(corp_code) and (deadline is None or (deadline - _time_now()) >= 0.35):
            company_url = _query_url(OPENDART_COMPANY_URL, {"crtfc_key": api_key, "corp_code": corp_code})
            try:
                company = fetch_url(
                    company_url,
                    timeout=min(timeout, max(0.5, deadline - _time_now())) if deadline is not None else timeout,
                    fetcher=fetcher,
                    cache_path=http_cache_path(company_url, cache_path),
                    source_id="dart",
                    attempts=1 if fetcher is None else 3,
                )
                if company.error or company.not_modified:
                    raise RuntimeError(company.error or "empty company")
                item["meta"]["company"] = map_company_json(json.loads(company.text))
                enriched = True
            except Exception:
                item["meta"]["company_status"] = "degraded"
            if deadline is None or (deadline - _time_now()) >= 0.35:
                fnltt_url = _query_url(
                    OPENDART_FNLTT_URL,
                    {
                        "crtfc_key": api_key,
                        "corp_code": corp_code,
                        "bsns_year": year,
                        "reprt_code": "11011",
                        "fs_div": "CFS",
                    },
                )
                try:
                    fnltt = fetch_url(
                        fnltt_url,
                        timeout=min(timeout, max(0.5, deadline - _time_now())) if deadline is not None else timeout,
                        fetcher=fetcher,
                        cache_path=http_cache_path(fnltt_url, cache_path),
                        source_id="dart",
                        attempts=1 if fetcher is None else 3,
                    )
                    if fnltt.error or fnltt.not_modified:
                        raise RuntimeError(fnltt.error or "empty fnltt")
                    item["meta"]["financials"] = map_fnltt_singl_acnt(json.loads(fnltt.text))
                    enriched = True
                except Exception:
                    item["meta"]["financials_status"] = "degraded"
        if enriched:
            _mark_seen(cache_path, rcept_no)


def collect_dart(
    *,
    offline: bool = True,
    fixture_path: Path | None = None,
    api_key: str | None = None,
    fetcher: Callable[..., Any] | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
    cache_path: Path | None = None,
) -> SourceReceipt:
    """Collect OpenDART disclosures. The live list is one gate call (attempts=3), not a second retry loop."""
    status = message = None
    failure = "OpenDART request failed"

    def _run() -> list[dict[str, Any]] | None:
        nonlocal status, message, failure
        if offline:
            path = fixture_path or (DEFAULT_FIXTURES_DIR / "dart_out_of_order.json")
            payload = json.loads(path.read_text(encoding="utf-8"))
            return parse_dart_payload(payload)

        key = api_key if api_key is not None else os.environ.get("OPENDART_API_KEY", "").strip()
        if not key:
            failure = "OPENDART_API_KEY is not configured"
            raise RuntimeError(failure)

        today = official_today()
        yesterday = today - dt.timedelta(days=1)
        list_url = build_dart_query_url(api_key=key, bgn_de=yesterday.strftime("%Y%m%d"), end_de=today.strftime("%Y%m%d"))
        resp = fetch_url(
            list_url,
            timeout=timeout,
            fetcher=fetcher,
            cache_path=http_cache_path(list_url, cache_path),
            source_id="dart",
            attempts=3,
        )
        if resp.not_modified:
            return None
        blocked = resp.error or resp.status != 200
        failure = f"OpenDART HTTP {resp.status}" if blocked else "Invalid OpenDART list response"
        payload = json.loads(resp.text)
        if not isinstance(payload, dict):
            raise ValueError(failure)
        # The HTTP gate also marks a JSON 020 response as blocked, even on HTTP 200.
        status, message = _dart_diagnostic(payload.get("status"), payload.get("message"))
        if status not in (None, "000", "013"):
            failure = f"OpenDART API error status={status}: {message}"
        elif blocked:
            status = message = None
            raise RuntimeError(failure)
        items = parse_dart_payload(payload)
        _attach_live_details(items, api_key=key, fetcher=fetcher, timeout=timeout, cache_path=cache_path)
        return items

    receipt = run_with_receipt("dart", _run)
    if not offline:
        if receipt.error:
            receipt.error = f"{receipt.error.partition(':')[0]}: {failure}"
            if status == "000":
                status = message = None
        receipt.dart_status, receipt.dart_message = status, message
        receipt.metrics.update(dart_status=status, dart_message=message)
    return receipt
