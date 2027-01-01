"""Centralized stability, feel, and safety constants with explicit rationales."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from urllib.parse import urlsplit

# 감각·응답 시간 상수
INSTANT_FEEDBACK_MS = 100  # 100ms 초과 시 사용자가 피드백 클릭이 씹혔다고 느낌
FETCH_TIMEOUT_SEC = 5  # 느린 1차 출처 1곳이 전체 수집 파이프라인을 막지 않도록 5초 절단
MAX_RETRIES = 2  # 일시적 네트워크 흔들림만 2회 흡수하고 즉시 우아한 저하로 전환
MAX_FIRE_HOPS = 2  # FIRE 근거 재조사의 무한 루프와 토큰 폭주를 막기 위한 최대 홉 상한
SQLITE_BUSY_TIMEOUT_MS = 5000  # WAL 단일 쓰기 직렬화 대기 상한(교착 없이 순차 완료 보장)

# 수집·파싱 안전 상한
KONEPS_CHUNK_DAYS = 7  # 나라장터 API 조회 기간 제한과 응답 누락을 피하기 위한 7일 청크 분할
MAX_HWPX_BYTES = 10 * 1024 * 1024  # 비정상 대용량 첨부파일 메모리 고갈 방지를 위한 10MB 압축 상한
MAX_HWPX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024  # ZIP 폭탄(압축 해제 팽창) 차단을 위한 20MB 해제 상한
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 외부 HTTP 응답 스트림 메모리 고갈 방지를 위한 2MB 바이트 캡
RSS_SUMMARY_MAX_CHARS = 320  # 저작권 준수(원문 전재 금지)를 위해 RSS 요약은 짧은 발췌만 보관

# 렌즈·LLM·검증 가드레일
MAX_LENS_TOKENS = 300  # 렌즈 카트리지 프롬프트 비대화와 토큰 낭비를 막기 위한 300토큰 상한
MAX_PROMPT_BODY_CHARS = 4000  # 80쪽 .hwpx·실공시 본문을 그대로 넣으면 토큰 폭주와 메모리 고갈이 나므로 앞 2,500자와 뒤 1,500자만 보존
PROMPT_HEAD_CHARS = 2500  # 공시 서두의 핵심 사실과 주요 수치를 우선 보존
PROMPT_TAIL_CHARS = MAX_PROMPT_BODY_CHARS - PROMPT_HEAD_CHARS  # 남은 1,500자는 말미의 조건과 정정 내역에 배정
SNAPSHOT_MAX_EVENTS = 50  # 공개 브리핑은 최근 사건 50건만 담는다.
XRAY_TIMEOUT_SEC = 5  # 붙여 넣은 URL 한 건이 워크벤치를 붙잡지 않도록 원문 수집과 같은 5초에서 끊음
DAILY_LLM_CALL_CAP = 40  # 일일 LLM 호출 비용 폭주 방지를 위한 40회 하드 상한
CONFIDENCE_CAP_PCT = 95  # 단일 자동 검증이 100% 확정을 주장하지 못하도록 95% 상한 적용

# 저장·검색·감쇠 상수
SHADOW_IDLE_DAYS = 90  # 90일 이상 변동 없는 사건을 shadow 동면으로 내려 활성 노이즈 억제
DECAY_LAMBDA_ONGOING = 0.40  # 단발성·진행형 보도는 빠른 망각률(반감기 약 1.7일) 적용
DECAY_LAMBDA_EVENT = 0.05  # 공시·원칙 기반 사건은 느린 망각률(반감기 약 13.9일) 적용
RRF_K = 60  # BM25와 벡터 순위 결합 시 상위 편향을 완화하는 표준 RRF 상수
VECTOR_DIM = 128  # 외부 임베딩 없이 stdlib만으로 빠른 코사인 계산을 위한 경량 차원
GEMINI_EMBEDDING_DIM = 768  # Gemini MRL 권장 축소 차원으로 벡터 저장 비용 절감
FASTEMBED_DIM = 384  # 다국어 MiniLM ONNX 모델의 고정 출력 차원
MERGE_COSINE_THRESHOLD = 0.42  # 동일 보도 재탕 5건을 병합하되 별개 사건 오병합을 막는 유사도 임계값

# 정책 배제 목록 (네이버 검색 API 2026-09 특약 및 나무위키 크롤링 금지 — 초기 요청·리다이렉트 전 홉 차단)
FORBIDDEN_PROVIDERS = ("naver_search", "naver.com", "namu.wiki")

APP_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LENSES_DIR = APP_ROOT / "lenses"
DEFAULT_FIXTURES_DIR = APP_ROOT / "fixtures"
DEFAULT_DB_PATH = APP_ROOT / "runtime" / "mangroo.sqlite3"
# 근거가 같은 경우에만 공식 원문을 기관·보도·비공식 출처보다 우선한다.
CLAIM_AUTHORITY = {"T1": 1.0, "T2": 0.8, "T3": 0.5, "T4": 0.2}


def load_live_keys() -> None:
    path = APP_ROOT / ".env"
    if not path.is_file() or path.is_symlink():
        return
    allowed = {
        "OPENDART_API_KEY", "KONEPS_SERVICE_KEY", "EXA_API_KEY", "GROQ_API_KEY",
        "GEMINI_API_KEY", "LLM_API_KEY", "LLM_API_BASE", "LLM_MODEL",
        "MANGROO_FAST_MODEL", "MANGROO_SYNTH_MODEL", "MANGROO_EMBED_MODEL",
    }
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.partition("=")
        key = re.sub(r"^export\s+", "", name.strip())
        if not sep or key not in allowed or key in os.environ:
            continue
        try:
            parts = shlex.split(value, comments=True)
        except ValueError:
            continue
        if len(parts) == 1 and parts[0].strip() and "\x00" not in parts[0]:
            os.environ.setdefault(key, parts[0].strip())


def live_readiness() -> dict[str, bool]:
    """Check local credential shapes, not provider authorization or remaining quota."""
    def matches(name: str, pattern: str) -> bool:
        return re.fullmatch(pattern, os.environ.get(name, "").strip()) is not None

    groq = r"gsk_[A-Za-z0-9_-]{20,}"
    gemini = r"(?:AIza[A-Za-z0-9_-]{35}|AQ\.[A-Za-z0-9_.-]{30,})"
    providers = {
        "api.openai.com": r"sk-[A-Za-z0-9_-]{20,}",
        "api.groq.com": groq,
        "generativelanguage.googleapis.com": gemini,
    }
    try:
        base = urlsplit(os.environ.get("LLM_API_BASE", "https://api.openai.com/v1"))
        pattern = providers.get(base.hostname) if base.scheme == "https" else None
    except ValueError:
        pattern = None
    return {
        "llm_ready": (
            (pattern is not None and matches("LLM_API_KEY", pattern))
            or matches("GROQ_API_KEY", groq)
            or matches("GEMINI_API_KEY", gemini)
        ),
        "dart_ready": matches("OPENDART_API_KEY", r"[A-Za-z0-9]{40}"),
        "exa_ready": matches("EXA_API_KEY", r"[A-Za-z0-9_-]{32,}"),
    }
