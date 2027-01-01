import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import trafilatura
import urllib3

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "v2/runtime"
BANNED = ("naver.com", "namu.wiki")
SAMPLES = ("https://www.yna.co.kr/view/AKR20261228061100003",
           "https://www.aitimes.com/news/articleView.html?idxno=218906",
           "https://www.yna.co.kr/view/AKR20261226048700002")
_pool = ThreadPoolExecutor(4)


KEYS = {k: os.getenv(k) for k in ("GEMINI_API_KEY", "OPENDART_API_KEY", "EXA_API_KEY")}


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


def _system_roots():
    if sys.platform != "darwin" or "SSL_CERT_FILE" in os.environ or "SSL_CERT_DIR" in os.environ:
        return None
    paths = ssl.get_default_verify_paths()
    if not paths.cafile and not paths.capath and Path("/etc/ssl/cert.pem").is_file():
        return "/etc/ssl/cert.pem"
    return None


def _get(url, end):
    from .research import mirror
    for _ in range(6):
        p = validate(url)
        if mirror(url):
            raise Rejected("mirror", "원 언론사의 주소를 입력해 주세요.")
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
        pool = (urllib3.HTTPSConnectionPool(ip, port, server_hostname=host, assert_hostname=host,
                                          ca_certs=_system_roots(), cert_reqs=ssl.CERT_REQUIRED)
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
                if p.path.lower().endswith(".hwpx"):
                    from .unified_bridge import MAX_HWPX_BYTES
                    return url, r.read(MAX_HWPX_BYTES + 1)
                return url, r.read(3_000_000)
    raise Rejected()


def source(url, title, text, date="", kind="article"):
    return dict(url=url, domain=domain(url) or "직접 입력", title=title, text=text,
                published_at=date or "", tier=tier(url), kind=kind)


def _extract(url, end):
    title = date = text = ""
    try:
        url, raw = _get(url, end - 2)
        if urlsplit(url).path.lower().endswith(".hwpx"):
            from .unified_bridge import hwpx
            return hwpx(url, raw)
        from .media import extract as read_media
        pack = read_media(raw, url)
        title, date, text = pack["title"], pack["date"], pack["text"]
        if len(text) >= 120:
            photo = pack["photos"][0]["url"] if pack["photos"] else ""
            credit = pack["photos"][0]["credit"] if pack["photos"] else ""
            return dict(source(url, title or text[:70], text[:16000], date), via="trafilatura",
                        author=pack["author"], date=date, sitename=pack["sitename"], tags=pack["tags"],
                        photos=pack["photos"], tables=pack["tables"], image=photo, credit=credit)
    except Rejected:
        raise
    except (OSError, urllib3.exceptions.HTTPError, ValueError, TypeError):
        if urlsplit(url).path.lower().endswith(".hwpx"):
            raise Rejected("hwpx", "문서를 읽을 수 없습니다.") from None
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
        if value in SAMPLES:
            try:
                saved = json.loads((ROOT / "v2/web/public/snapshot_v2.json").read_text())["analyses"]
                for item in saved:
                    article = item["article"]
                    if article["url"] == value and article.get("text"):
                        return dict(article, via="저장 발췌")
            except (OSError, ValueError, KeyError, TypeError):
                pass
        raise Rejected("paste_guide", "원문을 읽지 못했습니다. 기사 본문을 붙여 넣어 주세요.") from None
