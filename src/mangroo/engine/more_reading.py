"""Offline wiki, YouTube search, and filing-guide cards. No model calls."""

from __future__ import annotations

import json
import urllib.parse
import zlib
from typing import Any

from mangroo.config import FETCH_TIMEOUT_SEC
from mangroo.security import safe_fetch_bytes

# 입문: a newcomer needs a concept page before a filing guide
_INTRO_WEIGHTS = {"wiki": 0.50, "youtube": 0.35, "blog": 0.15}
# 실무: a practitioner needs the filing guide first
_WORK_WEIGHTS = {"blog": 0.50, "wiki": 0.20, "youtube": 0.30}

_SEO_TOKENS = ("최고의", "TOP", "총정리", "클릭", "대박")
_FILING_TOKENS = ("공시", "실무", "수치", "사례")

_LENS_TOPICS = {
    "semi_sales": "반도체",
    "battery_job": "이차전지",
    "risk_auditor": "위험관리",
    "bio_research": "바이오산업",
}

_OFFLINE_SUMMARIES = {
    "반도체": (
        "반도체는 전기 흐름을 조절하는 재료로, 계산과 저장을 맡는 칩의 바탕입니다. "
        "매출 이야기를 읽을 때는 설계, 제조, 후공정 중 어디인지 먼저 가릅니다. "
        "수주와 증설은 바로 이익이 아니라, 언제 출하로 바뀌는지까지 봐야 합니다."
    ),
    "이차전지": (
        "이차전지는 다시 충전해서 쓰는 전지입니다. 소재, 셀, 팩이 서로 다른 사업입니다. "
        "공시에서는 고객사와 공장 일정이 판매 수량보다 먼저 흔들리는 경우가 많습니다. "
        "증설 발표는 가동 시점과 수율을 같이 봐야 크기가 보입니다."
    ),
    "위험관리": (
        "위험관리 문서는 좋아 보이는 숫자 옆의 조건과 기한을 적습니다. "
        "소송, 지연, 하향이 있으면 그 문장이 본문보다 중요할 수 있습니다. "
        "같은 사건의 정정 공시가 있는지도 함께 확인합니다."
    ),
    "바이오산업": (
        "바이오 매출은 연구 단계와 판매 단계가 멀리 떨어져 있습니다. "
        "계약 발표만으로 매출 시점을 정하지 않고, 허가와 공급 조건을 먼저 봅니다. "
        "숫자보다 단계 이름이 바뀌었는지가 핵심인 경우가 많습니다."
    ),
    "기업 공시": (
        "공시는 회사가 투자자에게 알리는 공식 문서입니다. "
        "제목의 정정 표시와 본문의 금액, 기한을 같이 봅니다. "
        "홍보 문장보다 접수번호가 있는 문단을 먼저 읽습니다."
    ),
}

_BLOG_CATALOG = (
    {
        "title": "OpenDART 이용안내",
        "url": "https://opendart.fss.or.kr/guide/main.do",
        "blurb": "공시 조회 절차와 실무에서 보는 수치 항목, 정정 사례를 안내하는 공식 페이지",
    },
    {
        "title": "전자공시시스템",
        "url": "https://dart.fss.or.kr/",
        "blurb": "회사 공시 원문과 접수 이력을 여는 전자공시 첫 화면",
    },
    {
        "title": "나라장터",
        "url": "https://www.g2b.go.kr/",
        "blurb": "공공 입찰 공고와 낙찰 결과를 확인하는 조달청 화면",
    },
)


def frontier_rank_score(title: str, blurb: str) -> float:
    """Downrank SEO wording and uprank filing-style wording."""
    text = f"{title}\n{blurb}"
    folded = text.lower()
    score = 1.0
    for token in _SEO_TOKENS:
        if token.lower() in folded:
            score -= 0.25
    for token in _FILING_TOKENS:
        if token in text:
            score += 0.25
    return score


def _topic(lens: str) -> str:
    return _LENS_TOPICS.get(lens, "기업 공시")


def _wiki_card(topic: str, *, live: bool) -> dict[str, Any]:
    summary = _OFFLINE_SUMMARIES.get(topic) or _OFFLINE_SUMMARIES["기업 공시"]
    page = "https://ko.wikipedia.org/wiki/" + urllib.parse.quote(topic)
    offline = {
        "title": topic,
        "summary": summary,
        "url": page,
        "reason_ko": "인터넷에 나가지 않고도 개념을 짧게 읽도록 붙인 설명입니다.",
        "offline": True,
    }
    if not live:
        return offline
    api = "https://ko.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(topic)
    try:
        # FETCH_TIMEOUT_SEC is 5 so a slow summary cannot stall the reading card.
        raw = safe_fetch_bytes(api, timeout=FETCH_TIMEOUT_SEC)
        payload = json.loads(raw.decode("utf-8"))
        extract = str(payload.get("extract") or "").strip()
        if not extract:
            return offline
        desktop = (payload.get("content_urls") or {}).get("desktop") or {}
        return {
            "title": str(payload.get("title") or topic),
            "summary": extract,
            "url": str(desktop.get("page") or page),
            "reason_ko": "개념을 먼저 잡도록 위키 요약을 골랐습니다.",
            "offline": False,
        }
    except Exception:
        return offline


def _youtube_card(topic: str, depth: str) -> dict[str, Any]:
    if depth == "입문":
        query = f"{topic} 개념 설명"
        reason = "입문이라 용어를 먼저 풀어 주는 검색을 골랐습니다."
    else:
        query = f"{topic} 공시 읽는 법"
        reason = "실무라 공시를 어떤 순서로 읽는지 보여주는 검색을 골랐습니다."
    return {
        "title": query,
        "url": "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query),
        "query": query,
        "depth": depth,
        "reason_ko": reason,
    }


def _blog_card() -> dict[str, Any]:
    best = _BLOG_CATALOG[0]
    best_score = frontier_rank_score(best["title"], best["blurb"])
    for row in _BLOG_CATALOG[1:]:
        score = frontier_rank_score(row["title"], row["blurb"])
        if score > best_score:
            best = row
            best_score = score
    return {
        "title": best["title"],
        "url": best["url"],
        "score": best_score,
        "reason_ko": "공시와 실무 표현이 더 많아 이 안내 페이지를 골랐습니다.",
    }


def recommend(event: dict[str, Any], *, lens: str, depth: str = "실무", live: bool = False) -> dict[str, Any]:
    """Return wiki, YouTube, and blog cards. live=True is the only network path."""
    chosen = depth if depth in ("입문", "실무") else "실무"
    weights = dict(_INTRO_WEIGHTS if chosen == "입문" else _WORK_WEIGHTS)
    topic = _topic(lens)
    event_id = str(event.get("event_id") or "")
    # 15: often enough to leave the filter bubble, rare enough that the main pick stays stable.
    epsilon_pick = zlib.crc32(event_id.encode()) % 100 < 15
    ranked = sorted(weights, key=lambda name: weights[name], reverse=True)
    highlight = ranked[1] if epsilon_pick else ranked[0]
    return {
        "wiki": _wiki_card(topic, live=live),
        "youtube": _youtube_card(topic, chosen),
        "blog": _blog_card(),
        "highlight": highlight,
        "epsilon_pick": epsilon_pick,
        "weights": weights,
    }
