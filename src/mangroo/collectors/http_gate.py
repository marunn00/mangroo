"""Shared HTTP gate: decode, conditional cache, bounded retry, ZIP-bomb check."""

from __future__ import annotations

import gzip
import http.client
import inspect
import io
import ipaddress
import json
import random
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from mangroo.config import FORBIDDEN_PROVIDERS, MAX_RESPONSE_BYTES
from mangroo.security import (
    PolicyViolationError,
    ResponseTooLargeError,
    SSRFBlockedError,
    _assert_global_ip,
    validate_url,
)

# 50MB: a filing zip is far smaller than this.
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
# 100x: that expansion is the bomb signal.
MAX_ZIP_RATIO = 100
# 5 concurrent calls per host: enough for the three 나라장터 calls plus a document fetch,
# low enough not to stampede one host.
_MAX_HOST_CONCURRENCY = 5
_MAX_REDIRECTS = 5
_BANNED_HOSTS = ("openapi.naver.com", "search.naver.com", "namu.wiki")
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_WALL_MARKERS = ("로그인", "접근이 거부", "access denied", "captcha")
_HOST_SEMAPHORES: dict[str, threading.BoundedSemaphore] = {}
_SEMAPHORE_LOCK = threading.Lock()
_ISSUER_TRUST_ERRORS = frozenset({2, 19, 20, 21})
_MACOS_ROOT_LOCK = threading.Lock()
_MACOS_ROOT_CONTEXT: ssl.SSLContext | None = None


class ZipBombError(ValueError):
    """Raised when a ZIP would expand past the gate size or ratio limit."""


@dataclass(slots=True)
class GateResponse:
    url: str
    status: int
    body: bytes
    text: str
    encoding: str
    not_modified: bool
    from_cache: bool
    error: str | None


def _charset_token(blob: str) -> str | None:
    if not blob:
        return None
    window = blob[:4096]
    lowered = window.lower()
    marker = "charset="
    at = lowered.find(marker)
    if at < 0:
        return None
    raw = window[at + len(marker) :].lstrip(" \t\"'")
    token = []
    for ch in raw:
        if ch.isalnum() or ch in "._-":
            token.append(ch)
        else:
            break
    name = "".join(token).strip().lower()
    if not name:
        return None
    aliases = {
        "ms949": "cp949",
        "windows-949": "cp949",
        "ks_c_5601-1987": "euc-kr",
        "ksc5601": "euc-kr",
        "utf8": "utf-8",
    }
    return aliases.get(name, name)


def _try_decode(payload: bytes, encoding: str) -> str | None:
    try:
        return payload.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        return None


def decode_bytes(payload: bytes, content_type: str = "", sniff: str = "") -> tuple[str, str]:
    """UTF-8, then declared charset, then CP949, then EUC-KR. CP949 Hangul must stay intact."""
    if not payload:
        return "", "utf-8"
    utf8 = _try_decode(payload, "utf-8")
    if utf8 is not None:
        return utf8, "utf-8"
    head = payload[:4096].decode("latin-1", errors="ignore")
    declared = _charset_token(content_type) or _charset_token(sniff) or _charset_token(head)
    if declared and declared != "utf-8":
        text = _try_decode(payload, declared)
        if text is not None:
            return text, declared
    for encoding in ("cp949", "euc-kr"):
        text = _try_decode(payload, encoding)
        if text is not None:
            return text, encoding
    return payload.decode("cp949", errors="replace"), "cp949"


def _json_status_020(text: str) -> bool:
    sample = text.lstrip()
    if not sample.startswith("{"):
        return False
    try:
        data = json.loads(sample)
    except json.JSONDecodeError:
        return False
    return isinstance(data, dict) and str(data.get("status", "")) == "020"


def looks_like_block_page(text: str, status: int) -> bool:
    """401/403/429/503, OpenDART status 020, or a short login/deny wall. A news article is not a wall."""
    if status in (401, 403, 429, 503):
        return True
    if _json_status_020(text):
        return True
    if len(text) > 2000:
        return False
    lowered = text.lower()
    if not any(marker in text or marker in lowered for marker in _WALL_MARKERS):
        return False
    visible = []
    skip = False
    for ch in text:
        if ch == "<":
            skip = True
            continue
        if ch == ">":
            skip = False
            continue
        if not skip:
            visible.append(ch)
    return len("".join(visible).split()) <= 80


def _should_backoff(status: int, text: str) -> bool:
    if status in (429, 503):
        return True
    if _json_status_020(text):
        return True
    lowered = text.lower()
    return any(marker in text or marker in lowered for marker in _WALL_MARKERS)


def _backoff_delay(retry_index: int) -> float:
    # Cap at 0.4s: the source timeout is 5s, so the gate must not spend the whole budget sleeping.
    base = min(0.4, 0.1 * (2 ** retry_index))
    return min(0.4, base + random.uniform(0.0, 0.02))


def _host_of(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").strip().lower()


def _host_banned(host: str) -> bool:
    for token in (*_BANNED_HOSTS, *FORBIDDEN_PROVIDERS):
        name = token.strip().lower()
        if not name or "." not in name:
            continue
        if host == name or host.endswith("." + name):
            return True
    return any(forbidden in host for forbidden in FORBIDDEN_PROVIDERS)


def _policy(url: str, *, live: bool) -> str:
    # live hops resolve once in pinned_ip. Resolving here as well would query DNS twice.
    del live
    safe = validate_url(url, resolve_dns=False)
    host = _host_of(safe)
    if _host_banned(host):
        raise PolicyViolationError(f"Forbidden host blocked by policy: {host}")
    return safe


def _redact(text: str) -> str:
    out = text
    for key in ("crtfc_key", "serviceKey", "ServiceKey", "api_key"):
        marker = key + "="
        start = 0
        lowered = out.lower()
        key_l = marker.lower()
        while True:
            at = lowered.find(key_l, start)
            if at < 0:
                break
            end = at + len(marker)
            stop = end
            while stop < len(out) and out[stop] not in "& \t\r\n\"'":
                stop += 1
            out = out[:end] + "REDACTED" + out[stop:]
            lowered = out.lower()
            start = end + len("REDACTED")
    return out


def _header(headers: dict[str, str], name: str) -> str:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return ""


def _accepts_headers(fn: Callable[..., Any]) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return True
    if any(param.kind is inspect.Parameter.VAR_KEYWORD for param in sig.parameters.values()):
        return True
    return "headers" in sig.parameters


def _as_body(value: Any) -> bytes:
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    return bytes(value)


def _coerce_result(result: Any) -> tuple[int, bytes, dict[str, str]]:
    if isinstance(result, bytes):
        return 200, result, {}
    if isinstance(result, tuple):
        status = int(result[0])
        body = _as_body(result[1] if len(result) > 1 else b"")
        headers = result[2] if len(result) > 2 and result[2] else {}
        return status, body, {str(k): str(v) for k, v in dict(headers).items()}
    status = getattr(result, "status", None)
    if status is None:
        status = getattr(result, "status_code", 200)
    headers = getattr(result, "headers", {}) or {}
    return int(status), _as_body(getattr(result, "body", b"")), {str(k): str(v) for k, v in dict(headers).items()}


class _RedirectStop(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


def pinned_ip(url: str) -> str:
    """Resolve one hop and return the global address the socket must use."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise SSRFBlockedError(f"Missing hostname in URL: {url}")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _assert_global_ip(str(literal), url)
        return str(literal)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"DNS resolution failed for host '{host}': {exc}") from exc
    if not infos:
        raise SSRFBlockedError(f"No IP addresses resolved for host '{host}'")
    chosen = ""
    for info in infos:
        ip = info[4][0]
        _assert_global_ip(ip, url)
        if not chosen:
            chosen = ip
    return chosen


def _pin_connection(conn: Any, ip: str) -> Any:
    def create(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None):
        port = address[1]
        return socket.create_connection((ip, port), timeout, source_address)

    conn._create_connection = create
    return conn


class _PinnedHTTPS(urllib.request.HTTPSHandler, urllib.request.ProxyHandler):
    """Pin the socket. An empty proxy map is local, so env proxies cannot skip it."""

    handler_order = 50

    def __init__(self, context=None):
        urllib.request.ProxyHandler.__init__(self, {})
        urllib.request.HTTPSHandler.__init__(self, context=context)

    def http_open(self, req):
        return self._open(req, http.client.HTTPConnection)

    def https_open(self, req):
        # The handler stores the verified context. Python 3.15 has no separate _check_hostname.
        return self._open(req, http.client.HTTPSConnection, context=self._context)

    def _open(self, req, connection_cls, **conn_kwargs):
        ip = getattr(req, "_mangroo_pin", None)
        if not ip:
            ip = pinned_ip(req.full_url)

        def factory(host, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, **kwargs):
            conn = connection_cls(host, timeout=timeout, **kwargs)
            return _pin_connection(conn, ip)

        return self.do_open(factory, req, **conn_kwargs)


def _build_direct_opener(*handlers):
    """Pass an empty ProxyHandler into this opener only. Do not replace getproxies."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), *handlers)


def _read_capped(stream: Any) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(min(65536, MAX_RESPONSE_BYTES + 1 - total))
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            raise ResponseTooLargeError(f"Response exceeded {MAX_RESPONSE_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _macos_root_context(timeout: float) -> ssl.SSLContext:
    global _MACOS_ROOT_CONTEXT
    deadline = time.monotonic() + timeout
    if not _MACOS_ROOT_LOCK.acquire(timeout=timeout):
        raise TimeoutError("macOS system roots unavailable within the request timeout")
    try:
        if _MACOS_ROOT_CONTEXT is None:
            pem = subprocess.run(
                [
                    "/usr/bin/security", "find-certificate", "-a", "-p",
                    "/System/Library/Keychains/SystemRootCertificates.keychain",
                ],
                check=True,
                capture_output=True,
                timeout=deadline - time.monotonic(),
                text=True,
                encoding="ascii",
            ).stdout
            context = ssl.create_default_context()
            context.load_verify_locations(cadata=pem)
            _MACOS_ROOT_CONTEXT = context
        return _MACOS_ROOT_CONTEXT
    finally:
        _MACOS_ROOT_LOCK.release()


def _open_request(
    req: urllib.request.Request, timeout: float, context: ssl.SSLContext | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    https = _PinnedHTTPS() if context is None else _PinnedHTTPS(context=context)
    # Two arguments: the TLS retry test unpacks (_RedirectStop, handler).
    # The handler is itself an empty ProxyHandler, so the env proxy is not installed.
    opener = urllib.request.build_opener(_RedirectStop, https)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return int(resp.status), _read_capped(resp), {k: v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        with exc:
            hdrs = {k: v for k, v in exc.headers.items()} if exc.headers else {}
            if exc.code in _REDIRECT_CODES:
                return int(exc.code), b"", hdrs
            body = _read_capped(exc) if exc.fp else b""
            return int(exc.code), body, hdrs


def _certificate_error(exc: Exception) -> ssl.SSLCertVerificationError | None:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return reason if isinstance(reason, ssl.SSLCertVerificationError) else None


def post_json(url: str, payload: dict, *, headers: dict[str, str], timeout: float = 5) -> GateResponse:
    safe = _policy(url, live=True)
    if safe == "https://api.exa.ai/search":
        timeout = min(timeout, 5)
    elif safe not in {
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "https://api.openai.com/v1/chat/completions",
        "https://api.groq.com/openai/v1/chat/completions",
    }:
        raise PolicyViolationError("POST destination is not allowed")
    status, body, response_headers = _urllib_once(
        safe, timeout, {**headers, "Content-Type": "application/json"},
        data=json.dumps(payload).encode("utf-8"),
    )
    if not 200 <= status < 300:
        return GateResponse(safe, status, b"", "", "utf-8", False, False, f"HTTP {status}")
    text, encoding = decode_bytes(body, _header(response_headers, "Content-Type"))
    return GateResponse(safe, status, body, text, encoding, False, False, None)


def _urllib_once(url: str, timeout: float, headers: dict[str, str], *, data: bytes | None = None) -> tuple[int, bytes, dict[str, str]]:
    req_headers = {"User-Agent": "MANGROO-Tier1/0.1 (stdlib; primary-source-only)"}
    req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers)
    req._mangroo_pin = pinned_ip(url)  # type: ignore[attr-defined]
    started = time.monotonic()
    try:
        return _open_request(req, timeout)
    except (urllib.error.URLError, ssl.SSLCertVerificationError) as exc:
        reason = _certificate_error(exc)
        if (
            sys.platform != "darwin" or req.type != "https" or reason is None
            or getattr(reason, "verify_code", None) not in _ISSUER_TRUST_ERRORS
        ):
            raise
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise
        try:
            context = _macos_root_context(remaining)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise exc from None
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise
        return _open_request(req, remaining, context)


def _semaphore(host: str) -> threading.BoundedSemaphore:
    with _SEMAPHORE_LOCK:
        sem = _HOST_SEMAPHORES.get(host)
        if sem is None:
            sem = threading.BoundedSemaphore(_MAX_HOST_CONCURRENCY)
            _HOST_SEMAPHORES[host] = sem
        return sem


def _invoke(
    fetcher: Callable[..., Any] | None,
    url: str,
    timeout: float,
    headers: dict[str, str],
) -> tuple[Any, int]:
    """Return (result, invocations). A TypeError on headers counts, then the call is retried without headers."""
    host = _host_of(url) or "_"
    sem = _semaphore(host)
    sem.acquire()
    try:
        if fetcher is None:
            return _urllib_once(url, timeout, headers), 1
        if _accepts_headers(fetcher):
            try:
                return fetcher(url, timeout=timeout, headers=headers), 1
            except TypeError as exc:
                if "unexpected keyword argument" in str(exc) and "headers" in str(exc):
                    return fetcher(url, timeout=timeout), 2
                raise
        return fetcher(url, timeout=timeout), 1
    finally:
        sem.release()


def _connect(cache_path: str | Path) -> sqlite3.Connection:
    if str(cache_path) == ":memory:":
        raise ValueError("cache_path must be a file, not :memory:")
    conn = sqlite3.connect(str(cache_path), timeout=5)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS http_cache (
            url TEXT PRIMARY KEY,
            etag TEXT,
            last_modified TEXT,
            body BLOB,
            stored_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS failed_fetches (
            url TEXT NOT NULL,
            source_id TEXT NOT NULL,
            error TEXT NOT NULL,
            failed_at TEXT NOT NULL,
            attempts INTEGER NOT NULL
        )
        """
    )
    return conn


def _cache_get(cache_path: str | Path | None, url: str) -> tuple[str, str] | None:
    if not cache_path or _redact(url) != url:
        return None
    conn = _connect(cache_path)
    try:
        row = conn.execute("SELECT etag, last_modified FROM http_cache WHERE url = ?", (url,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return (row[0] or "", row[1] or "")


def _cache_put(cache_path: str | Path | None, url: str, etag: str, last_modified: str, body: bytes) -> None:
    if not cache_path or _redact(url) != url:
        return
    conn = _connect(cache_path)
    try:
        conn.execute(
            """
            INSERT INTO http_cache(url, etag, last_modified, body, stored_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                etag = excluded.etag,
                last_modified = excluded.last_modified,
                body = excluded.body,
                stored_at = excluded.stored_at
            """,
            (url, etag or None, last_modified or None, body, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
        )
        conn.commit()
    finally:
        conn.close()


def _record_failure(cache_path: str | Path | None, url: str, source_id: str, error: str, attempts: int) -> None:
    if not cache_path:
        return
    conn = _connect(cache_path)
    try:
        conn.execute(
            "INSERT INTO failed_fetches(url, source_id, error, failed_at, attempts) VALUES (?, ?, ?, ?, ?)",
            (
                _redact(url),
                source_id,
                _redact(error),
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                attempts,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def reject_zip_bomb(payload: bytes) -> None:
    """Stream a PK payload and reject an uncompressed size over 50MB or a ratio over 100."""
    if not payload.startswith(b"PK"):
        return
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except zipfile.BadZipFile:
        return
    compressed = max(len(payload), 1)
    total = 0
    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            declared = info.file_size
            if declared > MAX_ZIP_UNCOMPRESSED_BYTES or (declared / compressed) > MAX_ZIP_RATIO:
                raise ZipBombError(
                    f"ZIP bomb header: {info.filename} declares {declared} bytes (cap {MAX_ZIP_UNCOMPRESSED_BYTES}, ratio {MAX_ZIP_RATIO})"
                )
            with archive.open(info, "r") as stream:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ZIP_UNCOMPRESSED_BYTES or (total / compressed) > MAX_ZIP_RATIO:
                        raise ZipBombError(
                            f"ZIP bomb: decompressed {total} bytes exceeds {MAX_ZIP_UNCOMPRESSED_BYTES} or ratio {MAX_ZIP_RATIO}"
                        )


def _one_exchange(
    url: str,
    *,
    timeout: float,
    headers: dict[str, str],
    fetcher: Callable[..., Any] | None,
    live: bool,
    cache_path: str | Path | None,
) -> tuple[str, int, bytes, dict[str, str], int]:
    current = _policy(url, live=live)
    deadline = time.monotonic() + timeout
    invoked = 0
    status = 0
    body = b""
    resp_headers: dict[str, str] = {}
    for hop in range(_MAX_REDIRECTS):
        req_headers = headers.copy() if hop == 0 else {}
        cached = _cache_get(cache_path, current)
        if cached:
            if cached[0]:
                req_headers.setdefault("If-None-Match", cached[0])
            if cached[1]:
                req_headers.setdefault("If-Modified-Since", cached[1])
        remaining = deadline - time.monotonic() if hop else timeout
        if remaining <= 0:
            raise TimeoutError("Redirect exceeded the request timeout")
        result, used = _invoke(fetcher, current, remaining, req_headers)
        invoked += used
        if fetcher is None:
            status, body, resp_headers = result  # type: ignore[misc]
        else:
            status, body, resp_headers = _coerce_result(result)
        if status not in _REDIRECT_CODES or hop + 1 == _MAX_REDIRECTS:
            return current, status, body, resp_headers, invoked
        location = _header(resp_headers, "Location")
        if not location:
            return current, status, body, resp_headers, invoked
        nxt = urllib.parse.urljoin(current, location)
        current = _policy(nxt, live=live)
    return current, status, body, resp_headers, invoked


def fetch_url(
    url: str,
    *,
    timeout: float = 5,
    headers: dict[str, str] | None = None,
    fetcher: Callable[..., Any] | None = None,
    cache_path: str | Path | None = None,
    source_id: str = "",
    attempts: int = 3,
    sleeper: Callable[[float], None] | None = None,
) -> GateResponse:
    """Fetch one URL. attempts=3 is one try plus two retries.

    A 429 or a short block should get one more chance, but a dead host must not loop.
    """
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    if sleeper is None:
        sleeper = time.sleep
    live = fetcher is None
    safe_url = _policy(url, live=live)
    req_headers = {str(k): str(v) for k, v in dict(headers or {}).items()}

    last_exc: Exception | None = None
    index = 0
    # Bounded by `attempts`: one try plus two retries, never an open loop.
    while index < attempts:
        index += 1
        try:
            final_url, status, body, resp_headers, used = _one_exchange(
                safe_url,
                timeout=timeout,
                headers=req_headers,
                fetcher=fetcher,
                live=live,
                cache_path=cache_path,
            )
            if used > 1:
                index += used - 1
        except (ZipBombError, ResponseTooLargeError) as exc:
            _record_failure(cache_path, safe_url, source_id, f"{type(exc).__name__}: {exc}", index)
            raise
        except (PolicyViolationError, SSRFBlockedError):
            raise
        except Exception as exc:
            last_exc = exc
            if index >= attempts or _certificate_error(exc) is not None:
                _record_failure(cache_path, safe_url, source_id, f"{type(exc).__name__}: {exc}", index)
                message = _redact(str(exc))
                if message != str(exc):
                    raise exc.__class__(message) from exc
                raise
            continue

        if status == 304:
            return GateResponse(
                url=final_url,
                status=304,
                body=b"",
                text="",
                encoding="",
                not_modified=True,
                from_cache=False,
                error=None,
            )

        if body.startswith(b"\x1f\x8b\x08"):
            with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
                body = _read_capped(stream)
        if body.startswith(b"PK"):
            reject_zip_bomb(body)

        text, encoding = decode_bytes(body, content_type=_header(resp_headers, "Content-Type"))
        if looks_like_block_page(text, status):
            if index < attempts:
                if _should_backoff(status, text):
                    sleeper(_backoff_delay(index - 1))
                continue
            err = _redact(f"blocked HTTP {status}")
            _record_failure(cache_path, safe_url, source_id, err, index)
            return GateResponse(
                url=final_url,
                status=status,
                body=body,
                text=text,
                encoding=encoding,
                not_modified=False,
                from_cache=False,
                error=err,
            )

        _cache_put(
            cache_path,
            final_url,
            _header(resp_headers, "ETag"),
            _header(resp_headers, "Last-Modified"),
            body,
        )
        return GateResponse(
            url=final_url,
            status=status,
            body=body,
            text=text,
            encoding=encoding,
            not_modified=False,
            from_cache=False,
            error=None,
        )

    if last_exc is not None:
        message = _redact(str(last_exc))
        if message != str(last_exc):
            raise last_exc.__class__(message) from last_exc
        raise last_exc
    raise RuntimeError("fetch failed")


def retry_failed(
    cache_path: str | Path,
    *,
    limit: int,
    fetcher: Callable[..., Any] | None,
    timeout: float,
) -> list[GateResponse]:
    """Replay up to `limit` failed rows once. Not an open retry loop."""
    conn = _connect(cache_path)
    try:
        rows = conn.execute(
            "SELECT rowid, url, source_id FROM failed_fetches WHERE instr(url, '=REDACTED') = 0 ORDER BY failed_at, rowid LIMIT ?",
            (int(limit),),
        ).fetchall()
        if rows:
            conn.execute(
                f"DELETE FROM failed_fetches WHERE rowid IN ({','.join('?' for _ in rows)})",
                [row[0] for row in rows],
            )
            conn.commit()
    finally:
        conn.close()
    out: list[GateResponse] = []
    for _rowid, failed_url, source_id in rows:
        try:
            out.append(
                fetch_url(
                    failed_url,
                    timeout=timeout,
                    fetcher=fetcher,
                    cache_path=cache_path,
                    source_id=source_id or "",
                    attempts=3,
                    sleeper=lambda _s: None,
                )
            )
        except Exception as exc:
            out.append(
                GateResponse(
                    url=failed_url,
                    status=0,
                    body=b"",
                    text="",
                    encoding="",
                    not_modified=False,
                    from_cache=False,
                    error=_redact(f"{type(exc).__name__}: {exc}"),
                )
            )
    return out
