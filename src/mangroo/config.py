"""Centralized stability, feel, and safety constants with explicit rationales."""

from __future__ import annotations

from pathlib import Path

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
SNAPSHOT_MAX_EVENTS = 30  # 공개 스냅샷은 브리핑에 필요한 최근 사건만 담아 정적 페이지 크기와 유출면을 같이 제한
XRAY_TIMEOUT_SEC = 5  # 붙여 넣은 URL 한 건이 워크벤치를 붙잡지 않도록 원문 수집과 같은 5초에서 끊음
DAILY_LLM_CALL_CAP = 40  # 일일 LLM 호출 비용 폭주 방지를 위한 40회 하드 상한
CONFIDENCE_CAP_PCT = 95  # 단일 자동 검증이 100% 확정을 주장하지 못하도록 95% 상한 적용

# 저장·검색·감쇠 상수
SHADOW_IDLE_DAYS = 90  # 90일 이상 변동 없는 사건을 shadow 동면으로 내려 활성 노이즈 억제
DECAY_LAMBDA_ONGOING = 0.40  # 단발성·진행형 보도는 빠른 망각률(반감기 약 1.7일) 적용
DECAY_LAMBDA_EVENT = 0.05  # 공시·원칙 기반 사건은 느린 망각률(반감기 약 13.9일) 적용
RRF_K = 60  # BM25와 벡터 순위 결합 시 상위 편향을 완화하는 표준 RRF 상수
VECTOR_DIM = 128  # 외부 임베딩 없이 stdlib만으로 빠른 코사인 계산을 위한 경량 차원
MERGE_COSINE_THRESHOLD = 0.42  # 동일 보도 재탕 5건을 병합하되 별개 사건 오병합을 막는 유사도 임계값

# 정책 배제 목록 (2026-09 특약 개정: AI 요약·DB 축적 금지)
FORBIDDEN_PROVIDERS = ("naver_search", "openapi.naver.com")

APP_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LENSES_DIR = APP_ROOT / "lenses"
DEFAULT_FIXTURES_DIR = APP_ROOT / "fixtures"
DEFAULT_DB_PATH = APP_ROOT / "runtime" / "mangroo.sqlite3"
