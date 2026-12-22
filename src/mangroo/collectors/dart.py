"""OpenDART primary-source collector (last_reprt_at=N, 14-digit rcept_no, correction detection)."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt, run_with_receipt
from mangroo.config import DEFAULT_FIXTURES_DIR, FETCH_TIMEOUT_SEC, MAX_RETRIES
from mangroo.security import safe_fetch_bytes, sanitize_untrusted_text

OPENDART_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
DART_VIEWER_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcept_no={rcept_no}"
_RCEPT_RE = re.compile(r"^\d{14}$")
_CORRECTION_PREFIX_RE = re.compile(r"^(?:\[기재정정\]|\[첨부정정\]|\[첨부추가\]|\[정정\])\s*")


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

    return {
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


def parse_dart_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    status = str(payload.get("status") or "000")
    if status not in ("000", "013"):
        raise RuntimeError(f"OpenDART API error status={status}: {payload.get('message')}")
    items = payload.get("list") or []
    return [_normalize_dart_item(item) for item in items]


def collect_dart(
    *,
    offline: bool = True,
    fixture_path: Path | None = None,
    api_key: str | None = None,
    fetcher: Callable[..., bytes] | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    """Collect OpenDART disclosures with offline fixture support and bounded live retries."""

    def _run() -> list[dict[str, Any]]:
        if offline:
            path = fixture_path or (DEFAULT_FIXTURES_DIR / "dart_out_of_order.json")
            payload = json.loads(path.read_text(encoding="utf-8"))
            return parse_dart_payload(payload)

        key = api_key if api_key is not None else os.environ.get("OPENDART_API_KEY", "").strip()
        if not key:
            raise RuntimeError("OPENDART_API_KEY is not configured")

        url = build_dart_query_url(api_key=key)
        fetch_fn = fetcher or safe_fetch_bytes
        last_err: Exception | None = None
        for _ in range(MAX_RETRIES + 1):
            try:
                raw = fetch_fn(url, timeout=timeout)
                payload = json.loads(raw.decode("utf-8"))
                return parse_dart_payload(payload)
            except Exception as exc:
                last_err = exc
        assert last_err is not None
        raise last_err

    return run_with_receipt("dart", _run)
