"""KONEPS (나라장터) collector with 7-day chunk splitting and 3-API canonical join."""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from mangroo.collectors.base import SourceReceipt, run_with_receipt
from mangroo.config import DEFAULT_FIXTURES_DIR, FETCH_TIMEOUT_SEC, KONEPS_CHUNK_DAYS, MAX_RETRIES
from mangroo.security import safe_fetch_bytes, sanitize_untrusted_text

KONEPS_API_ENDPOINTS = {
    "pre_spec": "https://apis.data.go.kr/1230000/HrcspSsstndrdInfoService/getPublicPrcureThngInfoThng",
    "bid_notice": "https://apis.data.go.kr/1230000/BidPublicInfoService04/getBidPblancListInfoThng",
    "award": "https://apis.data.go.kr/1230000/ScsbidInfoService/getScsbidListSttusThng",
}


def _to_date(value: dt.date | str) -> dt.date:
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(value[:10])


def split_date_chunks(
    start: dt.date | str,
    end: dt.date | str,
    *,
    days: int = KONEPS_CHUNK_DAYS,
) -> list[tuple[dt.date, dt.date]]:
    """Split an inclusive [start, end] date range into consecutive chunks of at most `days` days."""
    if days < 1:
        raise ValueError("days must be >= 1")
    s = _to_date(start)
    e = _to_date(end)
    if s > e:
        raise ValueError(f"start ({s}) must be <= end ({e})")
    chunks: list[tuple[dt.date, dt.date]] = []
    cur = s
    step = dt.timedelta(days=days - 1)
    while cur <= e:
        chunk_end = min(cur + step, e)
        chunks.append((cur, chunk_end))
        cur = chunk_end + dt.timedelta(days=1)
    return chunks


def _to_iso_utc(raw: Any, fallback: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return fallback
    if "T" in text and (text.endswith("Z") or "+" in text[10:]):
        return text
    if len(text) == 19 and text[10] == " ":
        return f"{text[:10]}T{text[11:]}Z"
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return f"{text}T00:00:00Z"
    return text


def _format_krw(raw_amount: Any) -> str:
    try:
        val = int(float(str(raw_amount).replace(",", "")))
        if val >= 100_000_000:
            return f"{val / 100_000_000:.2f}억원"
        return f"{val:,}원"
    except Exception:
        return str(raw_amount or "")


def join_koneps_3stage(
    pre_specs: list[dict[str, Any]],
    bid_notices: list[dict[str, Any]],
    awards: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Join KONEPS pre-spec, bid-notice, and award responses via bidNtceNo + bidNtceOrd."""
    spec_to_key: dict[str, tuple[str, str]] = {}
    for row in bid_notices:
        no = str(row.get("bidNtceNo") or "").strip()
        ord_no = str(row.get("bidNtceOrd") or "00").zfill(2)
        bf = str(row.get("bfSpecRgstNo") or "").strip()
        if no and bf:
            spec_to_key[bf] = (no, ord_no)

    canonical_docs: list[dict[str, Any]] = []

    def _make_key(row: dict[str, Any]) -> tuple[str, str]:
        no = str(row.get("bidNtceNo") or "").strip()
        ord_no = str(row.get("bidNtceOrd") or "00").zfill(2)
        if not no:
            bf = str(row.get("bfSpecRgstNo") or "").strip()
            if bf in spec_to_key:
                return spec_to_key[bf]
            no = f"SPEC-{bf or 'unknown'}"
        return no, ord_no

    for row in pre_specs:
        no, ord_no = _make_key(row)
        event_id = f"koneps:{no}-{ord_no}"
        amount = _format_krw(row.get("asignBdgtAmt"))
        title = sanitize_untrusted_text(str(row.get("prdctClsfcNoNm") or f"사전규격 {no}"))
        inst = sanitize_untrusted_text(str(row.get("orderInsttNm") or ""))
        body = sanitize_untrusted_text(
            f"[사전규격] {inst} {title}. 배정예산 {amount}. 의견마감 {row.get('opninRgstClseDt', '')}. "
            f"{row.get('specSummary', '')}"
        )
        canonical_docs.append(
            {
                "doc_id": f"koneps:{no}:{ord_no}:1_pre_spec",
                "source": "koneps",
                "external_id": f"{no}-{ord_no}",
                "rcept_no": None,
                "event_id": event_id,
                "event_seq": f"{no}:{ord_no}:1_pre_spec",
                "title": f"{title} (사전규격)",
                "summary": body[:280],
                "raw_text": body,
                "url": f"https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo={no}&bidPbancOrd={ord_no}",
                "is_correction": False,
                "published_at": _to_iso_utc(row.get("rgstDt"), "2026-12-15T00:00:00Z"),
                "facts": {
                    "subject": f"{inst} {title}".strip(),
                    "amount": amount,
                    "deadline": str(row.get("opninRgstClseDt") or ""),
                    "source_doc": f"KONEPS 사전규격 {no}-{ord_no}",
                    "condition": "사전규격 의견 수렴 단계",
                },
                "meta": {"bidNtceNo": no, "bidNtceOrd": ord_no, "stage": "pre_spec", "stage_num": 1},
            }
        )

    for row in bid_notices:
        no, ord_no = _make_key(row)
        event_id = f"koneps:{no}-{ord_no}"
        amount = _format_krw(row.get("presmptPrce"))
        title = sanitize_untrusted_text(str(row.get("bidNtceNm") or f"입찰공고 {no}"))
        inst = sanitize_untrusted_text(str(row.get("ntceInsttNm") or ""))
        method = sanitize_untrusted_text(str(row.get("bidMethdNm") or ""))
        body = sanitize_untrusted_text(
            f"[입찰공고] {inst} {title}. 추정가격 {amount}. 입찰마감 {row.get('bidClseDt', '')}. 방식: {method}."
        )
        canonical_docs.append(
            {
                "doc_id": f"koneps:{no}:{ord_no}:2_bid_notice",
                "source": "koneps",
                "external_id": f"{no}-{ord_no}",
                "rcept_no": None,
                "event_id": event_id,
                "event_seq": f"{no}:{ord_no}:2_bid_notice",
                "title": f"{title} (입찰공고)",
                "summary": body[:280],
                "raw_text": body,
                "url": f"https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo={no}&bidPbancOrd={ord_no}",
                "is_correction": True,
                "published_at": _to_iso_utc(row.get("bidNtceDt"), "2026-12-18T00:00:00Z"),
                "facts": {
                    "subject": f"{inst} {title}".strip(),
                    "amount": amount,
                    "deadline": str(row.get("bidClseDt") or ""),
                    "source_doc": f"KONEPS 입찰공고 {no}-{ord_no}",
                    "condition": method or "입찰공고 진행",
                },
                "meta": {"bidNtceNo": no, "bidNtceOrd": ord_no, "stage": "bid_notice", "stage_num": 2},
            }
        )

    for row in awards:
        no, ord_no = _make_key(row)
        event_id = f"koneps:{no}-{ord_no}"
        amount = _format_krw(row.get("sucsfbidAmt"))
        title = sanitize_untrusted_text(str(row.get("bidNtceNm") or f"낙찰결과 {no}"))
        inst = sanitize_untrusted_text(str(row.get("dminsttNm") or ""))
        winner = sanitize_untrusted_text(str(row.get("sucsfbidCorpNm") or ""))
        body = sanitize_untrusted_text(
            f"[낙찰] {inst} {title}. 낙찰업체 {winner}, 낙찰금액 {amount}. 계약예정일 {row.get('cntrctCnclsDt', '')}."
        )
        canonical_docs.append(
            {
                "doc_id": f"koneps:{no}:{ord_no}:3_award",
                "source": "koneps",
                "external_id": f"{no}-{ord_no}",
                "rcept_no": None,
                "event_id": event_id,
                "event_seq": f"{no}:{ord_no}:3_award",
                "title": f"{title} (낙찰: {winner})",
                "summary": body[:280],
                "raw_text": body,
                "url": f"https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo={no}&bidPbancOrd={ord_no}",
                "is_correction": True,
                "published_at": _to_iso_utc(row.get("rlOpengDt"), "2026-12-21T00:00:00Z"),
                "facts": {
                    "subject": f"{inst} {title}".strip(),
                    "amount": amount,
                    "deadline": str(row.get("cntrctCnclsDt") or ""),
                    "source_doc": f"KONEPS 낙찰 {no}-{ord_no}",
                    "condition": f"낙찰자 {winner} 확정",
                },
                "meta": {
                    "bidNtceNo": no,
                    "bidNtceOrd": ord_no,
                    "stage": "award",
                    "stage_num": 3,
                    "winner": winner,
                },
            }
        )

    return canonical_docs


def collect_koneps(
    *,
    offline: bool = True,
    fixture_path: Path | None = None,
    service_key: str | None = None,
    start_date: dt.date | str = "2026-12-15",
    end_date: dt.date | str = "2026-12-22",
    fetcher: Callable[..., bytes] | None = None,
    timeout: float = FETCH_TIMEOUT_SEC,
) -> SourceReceipt:
    """Collect 3-stage KONEPS procurement data using 7-day chunk splitting."""

    def _run() -> list[dict[str, Any]]:
        if offline:
            path = fixture_path or (DEFAULT_FIXTURES_DIR / "koneps_3stage.json")
            data = json.loads(path.read_text(encoding="utf-8"))
            return join_koneps_3stage(
                data.get("pre_spec") or [],
                data.get("bid_notice") or [],
                data.get("award") or [],
            )

        key = service_key if service_key is not None else os.environ.get("KONEPS_SERVICE_KEY", "").strip()
        if not key:
            raise RuntimeError("KONEPS_SERVICE_KEY is not configured")

        fetch_fn = fetcher or safe_fetch_bytes
        buckets: dict[str, list[dict[str, Any]]] = {"pre_spec": [], "bid_notice": [], "award": []}
        for chunk_start, chunk_end in split_date_chunks(start_date, end_date, days=KONEPS_CHUNK_DAYS):
            params = urllib.parse.urlencode(
                {
                    "serviceKey": key,
                    "type": "json",
                    "inqryDiv": "1",
                    "inqryBgnDt": chunk_start.strftime("%Y%m%d0000"),
                    "inqryEndDt": chunk_end.strftime("%Y%m%d2359"),
                    "numOfRows": "50",
                    "pageNo": "1",
                }
            )
            for stage, endpoint in KONEPS_API_ENDPOINTS.items():
                url = f"{endpoint}?{params}"
                last_err: Exception | None = None
                for _ in range(MAX_RETRIES + 1):
                    try:
                        raw = fetch_fn(url, timeout=timeout)
                        parsed = json.loads(raw.decode("utf-8"))
                        items = parsed.get("response", {}).get("body", {}).get("items", [])
                        if isinstance(items, dict):
                            items = items.get("item", items)
                        if isinstance(items, dict):
                            items = [items]
                        elif not isinstance(items, list):
                            items = []
                        buckets[stage].extend(items)
                        last_err = None
                        break
                    except Exception as exc:
                        last_err = exc
                if last_err is not None:
                    raise last_err
        return join_koneps_3stage(buckets["pre_spec"], buckets["bid_notice"], buckets["award"])

    return run_with_receipt("koneps", _run)
