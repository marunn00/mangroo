"""SSRF protection, bounded HTTP fetch, and untrusted text fencing."""

from __future__ import annotations

import ipaddress
import re
import socket
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from typing import Mapping

from mangroo.config import FETCH_TIMEOUT_SEC, FORBIDDEN_PROVIDERS, MAX_RESPONSE_BYTES

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_BLOCKED_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal"})
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")
_FENCE_TAG_RE = re.compile(r"</?UNTRUSTED_DOC\b[^>]*>", re.IGNORECASE)


class SecurityError(ValueError):
    """Base error for security policy violations."""


class SSRFBlockedError(SecurityError):
    """Raised when a URL targets a disallowed scheme, host, or non-global IP."""


class PolicyViolationError(SecurityError):
    """Raised when a forbidden provider (such as Naver Search API) is referenced."""


class ResponseTooLargeError(SecurityError):
    """Raised when a fetched HTTP response exceeds the byte cap."""


def _assert_global_ip(raw_ip: str, url: str) -> None:
    ip = ipaddress.ip_address(raw_ip)
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        raise SSRFBlockedError(f"Blocked non-global IP {ip} for URL: {url}")


def validate_url(url: str, *, resolve_dns: bool = True, _reader_target: bool = False) -> str:
    """Validate URL scheme, host policy, and non-private IP targets."""
    if not isinstance(url, str) or not url.strip():
        raise SSRFBlockedError("Empty URL is not allowed")

    parsed = urllib.parse.urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise SSRFBlockedError(f"Disallowed URL scheme '{scheme}': only http/https allowed")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or parsed.username is not None or "\\" in url or "%" in host or any(c.isspace() for c in parsed.netloc):
        raise SSRFBlockedError("Invalid URL authority")
    try:
        host = host.encode("idna").decode("ascii").rstrip(".")
        parsed.port
    except (UnicodeError, ValueError) as exc:
        raise SSRFBlockedError("Invalid URL authority") from exc
    if ":" not in host:
        try:
            host = socket.inet_ntoa(socket.inet_aton(host))
        except OSError:
            pass

    for forbidden in FORBIDDEN_PROVIDERS:
        rule = forbidden.strip().lower().rstrip(".")
        if host == rule or host.endswith("." + rule) or ("." not in rule and rule in host):
            raise PolicyViolationError(f"Forbidden provider blocked by policy: {host}")

    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise SSRFBlockedError(f"Blocked internal hostname '{host}'")

    if host == "r.jina.ai":
        if _reader_target:
            raise SSRFBlockedError("Nested reader URL")
        validate_url(urllib.parse.unquote(parsed.path[1:]), resolve_dns=resolve_dns, _reader_target=True)

    # Check literal IP first (supports IPv4 and IPv6).
    literal_ip = None
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None:
        _assert_global_ip(str(literal_ip), url)
        return url.strip()

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise SSRFBlockedError(f"DNS resolution failed for host '{host}': {exc}") from exc
        if not infos:
            raise SSRFBlockedError(f"No IP addresses resolved for host '{host}'")
        for info in infos:
            _assert_global_ip(info[4][0], url)

    return url.strip()


def sanitize_untrusted_text(text: str) -> str:
    """Strip Cc/Cf control and zero-width characters and neutralize fence breakouts."""
    if not text:
        return ""
    cleaned_chars: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat == "Cf":
            continue
        if cat == "Cc" and ch not in ("\n", "\t"):
            continue
        cleaned_chars.append(ch)
    cleaned = "".join(cleaned_chars)
    cleaned = _FENCE_TAG_RE.sub("[ESCAPED_TAG]", cleaned)
    return cleaned.strip()


def fence_untrusted_doc(text: str, *, source: str = "external") -> str:
    """Wrap sanitized external text inside explicit <UNTRUSTED_DOC> delimiters."""
    safe_source = re.sub(r"[^a-zA-Z0-9_.:-]", "_", source or "external")[:64]
    safe_body = sanitize_untrusted_text(text)
    return f'<UNTRUSTED_DOC source="{safe_source}">\n{safe_body}\n</UNTRUSTED_DOC>'


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, *, resolve_dns: bool = True) -> None:
        super().__init__()
        self._resolve_dns = resolve_dns

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        validate_url(newurl, resolve_dns=self._resolve_dns)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def safe_fetch_bytes(
    url: str,
    *,
    timeout: float = FETCH_TIMEOUT_SEC,
    max_bytes: int = MAX_RESPONSE_BYTES,
    headers: Mapping[str, str] | None = None,
    data: bytes | None = None,
    method: str | None = None,
    resolve_dns: bool = True,
    opener: urllib.request.OpenerDirector | None = None,
) -> bytes:
    """Fetch HTTP(S) content with SSRF checks, redirect validation, timeout, and byte cap."""
    safe_url = validate_url(url, resolve_dns=resolve_dns and opener is not None)
    req_headers = {"User-Agent": "MANGROO-Tier1/0.1 (stdlib; primary-source-only)"}
    if headers:
        req_headers.update(dict(headers))
    req = urllib.request.Request(safe_url, data=data, method=method, headers=req_headers)
    if opener is None:
        from mangroo.collectors.http_gate import _PinnedHTTPS, _build_direct_opener
        opener = _build_direct_opener(_SafeRedirectHandler(resolve_dns=False), _PinnedHTTPS())

    chunks: list[bytes] = []
    total = 0
    with opener.open(req, timeout=timeout) as resp:
        while True:
            chunk = resp.read(16384)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ResponseTooLargeError(f"Response exceeded {max_bytes} bytes cap for {safe_url}")
            chunks.append(chunk)
    return b"".join(chunks)
