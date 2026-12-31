"""Offline company dossiers. Golden rows fill OpenDART shapes; no network on the read path."""

from __future__ import annotations

import copy
from typing import Any


def _golden(
    corp_code: str,
    corp_name: str,
    stock_code: str,
    segments: list[tuple[str, int]],
    products: list[str],
    customers: list[str],
    competitors: list[str],
    suppliers: list[str],
    backlog_note: str,
    latest_change: str,
) -> dict[str, Any]:
    return {
        "corp_code": corp_code,
        "corp_name": corp_name,
        "stock_code": stock_code,
        "segments": [{"name": name, "share_pct": share} for name, share in segments],
        "products": list(products),
        "value_chain": {
            "customers": list(customers),
            "competitors": list(competitors),
            "suppliers": list(suppliers),
        },
        "backlog_note": backlog_note,
        "latest_change": latest_change,
        "source": "golden",
    }


GOLDEN_DOSSIERS: list[dict[str, Any]] = [
    _golden(
        "00126380",
        "한빛반도체",
        "005939",
        [("후공정 패키지", 62), ("테스트", 24), ("기타", 14)],
        ["플립칩 패키지", "팬아웃 패키지"],
        ["국내 팹리스", "북미 세트 업체"],
        ["글로벌 OSAT"],
        ["기판·특수가스"],
        "수주잔고는 2026년 사업보고서에 정량 수치가 없어 공시된 증설 투자 1,450억원만 확정 사실로 둔다",
        "2026-12-20 기재정정으로 평택 패키지 증설 투자금액이 1,200억원에서 1,450억원으로 바뀌었다",
    ),
    _golden(
        "00413046",
        "청솔배터리소재",
        "099812",
        [("전구체", 71), ("리사이클", 19), ("기타", 10)],
        ["하이니켈 전구체"],
        ["양극재 업체"],
        ["국내 전구체 2사"],
        ["니켈·리튬 원료"],
        "320억원 공급계약이며 품질 인증 통과가 전제다",
        "2026-12-19 단일판매·공급계약 320억원, 품질 인증 조건이 붙었다",
    ),
]

_COMPANY_FIELDS = ("corp_code", "corp_name", "stock_code", "ceo_nm", "adres", "hm_url")
_BUSINESS_FIELDS = ("segments", "products", "value_chain", "backlog_note", "latest_change", "source")
_FNLTT_FIELDS = ("account_nm", "thstrm_amount", "bsns_year", "reprt_code")


def get_dossier(corp: str) -> dict[str, Any] | None:
    """Match corp_code or corp_name. Offline only — this function never opens a socket."""
    key = corp.strip()
    if not key:
        return None
    for row in GOLDEN_DOSSIERS:
        if row["corp_code"] == key or row["corp_name"] == key:
            return copy.deepcopy(row)
    return None


def map_company_json(payload: dict[str, Any]) -> dict[str, Any]:
    """Map OpenDART company.json identity fields and fill missing business fields from the golden dossier."""
    out: dict[str, Any] = {field: str(payload.get(field) or "").strip() for field in _COMPANY_FIELDS}
    golden = get_dossier(out["corp_code"]) or (get_dossier(out["corp_name"]) if out["corp_name"] else None)
    if golden is None:
        block = map_business_block(payload)
        out.update(block)
        out["latest_change"] = str(payload.get("latest_change") or "")
        out["source"] = str(payload.get("source") or "company.json")
        return out
    for field in ("corp_code", "corp_name", "stock_code"):
        if not out[field]:
            out[field] = golden[field]
    for field in _BUSINESS_FIELDS:
        if payload.get(field) in (None, "", [], {}):
            out[field] = copy.deepcopy(golden[field])
        else:
            out[field] = copy.deepcopy(payload[field])
    return out


def map_fnltt_singl_acnt(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Map fnlttSinglAcnt.json rows. Amounts absent from the payload are omitted, never invented."""
    financials: list[dict[str, Any]] = []
    for row in payload.get("list") or []:
        if not isinstance(row, dict):
            continue
        item: dict[str, Any] = {}
        for field in _FNLTT_FIELDS:
            if field in row and row[field] not in (None, ""):
                item[field] = row[field]
        financials.append(item)
    return financials


def map_business_block(block: dict[str, Any]) -> dict[str, Any]:
    """Read an offline 사업의 내용 block into dossier business fields."""
    chain = block.get("value_chain") if isinstance(block.get("value_chain"), dict) else {}
    return {
        "segments": list(block.get("segments") or []),
        "products": list(block.get("products") or []),
        "value_chain": {
            "customers": list(chain.get("customers") or []),
            "competitors": list(chain.get("competitors") or []),
            "suppliers": list(chain.get("suppliers") or []),
        },
        "backlog_note": str(block.get("backlog_note") or ""),
    }
