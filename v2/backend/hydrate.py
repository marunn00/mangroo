import ipaddress
import json
import os
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import trafilatura
import urllib3
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "v2/runtime"
BANNED = ("naver.com", "namu.wiki")
SAMPLES = ("https://www.yna.co.kr/view/AKR20261228061100003",
           "https://www.aitimes.com/news/articleView.html?idxno=218906",
           "https://www.yna.co.kr/view/AKR20261226048700002")
_pool = ThreadPoolExecutor(4)


def _keys():
    values = dotenv_values(ROOT / ".env", interpolate=False)
    return {k: os.getenv(k) or values.get(k) for k in ("GEMINI_API_KEY", "OPENDART_API_KEY", "EXA_API_KEY")}


KEYS = _keys()


def domain(url):
    host = (urlsplit(url).hostname or "").encode("idna").decode().lower().rstrip(".")
    return re.sub(r"^(?:(?:www|m)\.)+", "", host)


def belongs(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


def tier(url):
    host = domain(url)
    if belongs(host, ("fss.or.kr", "bok.or.kr", "easylaw.go.kr", "go.kr")):
        return "T1"
    if belongs(host, ("openai.com", "deepmind.google", "deepmind.com", "huggingface.co")):
        return "T2"
    return "T4" if not host or belongs(host, ("wikipedia.org",)) else "T3"


class Rejected(ValueError):
    def __init__(self, code="unsafe_url", message="공개된 기사 주소만 사용할 수 있습니다."):
        self.code = code
        super().__init__(message)


def validate(url):
    try:
        p = urlsplit(url)
        host = domain(url)
        if belongs(host, ("naver.com",)):
            raise Rejected("naver_paste_guide", "네이버 뉴스는 직접 가져오지 않습니다. 기사 본문을 복사해 붙여 넣어 주세요.")
        if (not host or belongs(host, BANNED) or p.scheme not in ("http", "https")
                or p.username is not None or p.port not in (None, 80, 443)
                or re.search(r"[\\%\s]", p.netloc) or any(ord(c) < 32 for c in url)):
            raise Rejected()
        return p
    except Rejected:
        raise
    except ValueError:
        raise Rejected() from None


def _get(url, end):
    for _ in range(6):
        p = validate(url)
        host = p.hostname.encode("idna").decode().rstrip(".")
        tls = p.scheme == "https"
        port = p.port or (443 if tls else 80)
        try:
            addrs = [ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
        except (socket.gaierror, ValueError):
            raise Rejected("paste_guide", "기사 주소를 확인할 수 없습니다. 본문을 붙여 넣어 주세요.") from None
        if not addrs or any(not a.is_global or a.is_multicast or a.is_reserved for a in addrs):
            raise Rejected()
        # Pin the checked IP through connect; retain the original TLS identity.
        ip = str(addrs[0])
        pool = (urllib3.HTTPSConnectionPool(ip, port, server_hostname=host, assert_hostname=host)
                if tls else urllib3.HTTPConnectionPool(ip, port))
        with pool:
            r = pool.urlopen("GET", p._replace(scheme="", netloc="", fragment="").geturl() or "/",
                             headers={"Host": host, "User-Agent": "Mangroo/2.0 news reader"},
                             redirect=False, retries=False, preload_content=False,
                             timeout=urllib3.Timeout(total=end-time.monotonic()))
            with r:
                if r.get_redirect_location():
                    url = urljoin(url, r.headers["Location"])
                    continue
                if r.status in (401, 403, 429):
                    raise Rejected("paste_guide", "원문 접근이 제한되어 있습니다. 읽을 수 있는 본문을 붙여 넣어 주세요.")
                if r.status >= 400:
                    raise OSError()
                return url, r.read(3_000_000)
    raise Rejected()


def source(url, title, text, date="", kind="article"):
    return dict(url=url, domain=domain(url) or "직접 입력", title=title, text=text,
                published_at=date or "", tier=tier(url), kind=kind)


def _extract(url, end):
    title = date = text = ""
    try:
        url, raw = _get(url, end - 2)
        doc = trafilatura.bare_extraction(raw, url=url, favor_precision=True, include_comments=False,
                                         include_tables=True, deduplicate=True, with_metadata=True)
        if doc:
            title, date, text = doc.title or "", doc.date or "", doc.text or ""
        if len(text) >= 120:
            return dict(source(url, title or text[:70], text[:16000], date), via="trafilatura",
                        author=doc.author or "", date=date, sitename=doc.sitename or "", tags=doc.tags or [])
    except Rejected:
        raise
    except (OSError, urllib3.exceptions.HTTPError, ValueError, TypeError):
        pass
    _, raw = _get("https://r.jina.ai/" + url, end)
    header, _, body = raw.decode(errors="replace").partition("Markdown Content:")
    title = title or header.split("\n")[0].removeprefix("Title: ").strip()
    match = re.search(r"Published Time: ([^\n]+)", header)
    if len(body.strip()) >= 120 and "Warning: Target URL returned error" not in header:
        return dict(source(url, title, body.strip()[:16000], date or (match[1] if match else "")), via="Jina")
    raise OSError()


def hydrate(value):
    if not re.match(r"^\w+://", value):
        return dict(source("", value.splitlines()[0][:80], value), via="본문 입력")
    validate(value)
    job = _pool.submit(_extract, value, time.monotonic() + 5)
    try:
        return job.result(timeout=5)
    except (OSError, urllib3.exceptions.HTTPError, ValueError) as exc:
        job.cancel()
        if isinstance(exc, Rejected) and exc.code != "paste_guide":
            raise
        if value in SAMPLES[:2]:
            for item in json.loads((ROOT / "assets/live_snapshot.json").read_text())["sample_analyses"]:
                if item["input"].get("url") == value:
                    info = item["analysis"]["input"]
                    return dict(source(value, info["title"], item["input"]["text"], info["published_at"]), via="저장 발췌")
        if value == SAMPLES[2]:
            title = '한은 "내년 물가·성장·금융안정 종합 고려해 기준금리 결정"'
            return dict(source(value, title, title, "2026-12-26"), via="저장 제목")
        raise Rejected("paste_guide", "원문을 읽지 못했습니다. 기사 본문을 붙여 넣어 주세요.") from None
