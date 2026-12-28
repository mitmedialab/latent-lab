"""Outbound HTTP for URLs that arrive in user data.

A CSV cell, a push payload or a live source can name any URL, and the
workers that fetch it (thumbnail tiles, the media embedding lane) run
inside the deployment's network — so a fetch must never reach the
object store, the database, a cloud metadata endpoint or anything else
that is only reachable from there (SSRF). This module is the one guard
every such fetch goes through; it is modelled on the Generate door's
``generate_worker/collectors/web_fetch.py`` and shares its address rule:

- http / https only;
- EVERY address the hostname resolves to must be globally routable —
  private, loopback, link-local (169.254.169.254 included), shared
  address space, reserved, multicast, unspecified, documentation and
  benchmarking ranges are refused, as are the IPv6 forms that embed an
  IPv4 address (IPv4-mapped, NAT64, 6to4, Teredo) when the embedded
  address is one of those;
- the connection is PINNED to a validated address (the socket connects
  to the IP literal; the ``Host`` header, TLS SNI and the certificate
  check carry the real hostname), so a TTL-0 DNS rebind between the
  check and the connect cannot swap in an internal address;
- redirects are followed by hand, at most ``MAX_REDIRECTS`` hops, and
  every hop is checked and pinned like the first;
- the body is capped: a ``Content-Length`` above the cap is refused
  before a byte is read, and a stream that passes it is cut.

Stdlib only (``http.client`` + ``ssl``); ``certifi`` is used for the CA
bundle when it is importable (the desktop app's Python finds no system
store), ``REQUESTS_CA_BUNDLE`` / ``SSL_CERT_FILE`` win over it. When the
environment names an HTTP proxy for the URL (``HTTPS_PROXY`` …, honoured
through ``urllib.request.getproxies`` as ``requests`` does) the request
goes through the proxy with ``requests``: the proxy makes the connection,
so pinning does not apply and only the static checks (scheme, a literal
or obviously local host) run — the proxy's own egress policy governs the
rest, as it does for every other client behind it.
"""

from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import ssl
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

__all__ = [
    "DEFAULT_MAX_BYTES",
    "DEFAULT_TIMEOUT",
    "MAX_REDIRECTS",
    "ResponseTooLarge",
    "SafeHttpError",
    "TooManyRedirects",
    "UnsafeUrl",
    "check_url",
    "is_public_address",
    "resolve_public_addresses",
    "safe_get",
]

USER_AGENT = "LatentLab/1.0 (+https://github.com/mitmedialab/latent-lab)"
DEFAULT_TIMEOUT = 15.0
DEFAULT_MAX_BYTES = 20 * 1024 * 1024
MAX_REDIRECTS = 5
_READ_CHUNK = 64 * 1024
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)

# Cloud instance-metadata services. 169.254.169.254 (AWS, GCP, Azure,
# OpenStack, DigitalOcean) is link-local and 100.100.100.200 (Alibaba) is
# shared address space, so the generic rules already refuse them; the
# IPv6 IMDS address is listed because it is a plain unique-local address
# only by convention.
_METADATA_ADDRESSES = frozenset(
    ipaddress.ip_address(a) for a in ("169.254.169.254", "fd00:ec2::254", "100.100.100.200")
)
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_LOCAL_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"})


class SafeHttpError(Exception):
    """Base class: the fetch was refused or cut by this module (never a
    remote error — a 4xx / 5xx comes back as a status)."""


class UnsafeUrl(SafeHttpError):
    """Scheme, host or a resolved address the guard refuses, or a DNS
    failure (an unresolvable host cannot be checked)."""


class ResponseTooLarge(SafeHttpError):
    """The body (declared or streamed) exceeds the caller's byte cap."""


class TooManyRedirects(SafeHttpError):
    """More redirect hops than ``max_redirects``."""


# ─────────────────────────────────────────────────────────────────────
# Address classification
# ─────────────────────────────────────────────────────────────────────


def _embedded_ipv4(addr: ipaddress.IPv6Address) -> List[ipaddress.IPv4Address]:
    """The IPv4 addresses a (non-mapped) IPv6 address carries: NAT64,
    6to4 and Teredo forms. Each must be public for the IPv6 address to
    count as public."""
    found: List[ipaddress.IPv4Address] = []
    if addr in _NAT64:
        found.append(ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF))
    if addr.sixtofour is not None:
        found.append(addr.sixtofour)
    if addr.teredo is not None:
        found.extend(addr.teredo)
    return found


def is_public_address(ip: Any) -> bool:
    """True when ``ip`` (a string or an ``ipaddress`` address) is globally
    routable and not a cloud metadata endpoint. Anything that does not
    parse as an address is not public."""
    try:
        addr = ipaddress.ip_address(str(ip).strip().split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped  # ::ffff:a.b.c.d IS a.b.c.d (::ffff:127.0.0.1 is loopback)
        else:
            for inner in _embedded_ipv4(addr):
                if not is_public_address(inner):
                    return False
    if addr in _METADATA_ADDRESSES:
        return False
    # The explicit negatives are kept beside ``is_global`` on purpose:
    # ``is_global`` alone differs between Python versions for a few ranges
    # and the list documents what is refused.
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
        or not addr.is_global
    ):
        return False
    return True


def _getaddrinfo(host: str, port: int) -> list:
    """Seam: the resolver. Tests monkeypatch."""
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


def resolve_public_addresses(host: str, port: int = 80) -> List[str]:
    """Every address ``host`` resolves to (resolver order, deduplicated,
    IPv6 zone ids stripped). Raises ``UnsafeUrl`` when the name does not
    resolve or when ANY answer is non-public — a record with one internal
    address among public ones is an SSRF vector, not a partial target."""
    host = (host or "").strip().strip("[]")
    if not host:
        raise UnsafeUrl("URL has no host")
    if host.lower() in _LOCAL_HOSTNAMES:
        raise UnsafeUrl(f"{host!r} is a local hostname — refusing (SSRF guard)")
    try:
        infos = _getaddrinfo(host, port)
    except socket.gaierror as exc:
        raise UnsafeUrl(f"DNS resolution failed for {host!r}: {exc}") from exc
    if not infos:
        raise UnsafeUrl(f"DNS returned no addresses for {host!r}")
    addresses: List[str] = []
    for info in infos:
        raw = str(info[4][0]).split("%", 1)[0]
        if not is_public_address(raw):
            raise UnsafeUrl(f"{host!r} resolves to non-public address {raw} — refusing (SSRF guard)")
        if raw not in addresses:
            addresses.append(raw)
    return addresses


def _split(url: str):
    parts = urlsplit(str(url or "").strip())
    if parts.scheme not in ("http", "https"):
        raise UnsafeUrl(f"unsupported URL scheme {parts.scheme!r}")
    if not parts.hostname:
        raise UnsafeUrl("URL has no host")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrl(f"invalid port in URL: {exc}") from exc
    return parts, port or (443 if parts.scheme == "https" else 80)


def check_url(url: str) -> List[str]:
    """Validate ``url`` (scheme, host, every resolved address) and return
    the addresses a connection may be pinned to. Raises ``UnsafeUrl``."""
    parts, port = _split(url)
    return resolve_public_addresses(parts.hostname, port)


# ─────────────────────────────────────────────────────────────────────
# Pinned connections
# ─────────────────────────────────────────────────────────────────────


def _ssl_context() -> ssl.SSLContext:
    cafile = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE") or None
    if not cafile:
        try:
            import certifi

            cafile = certifi.where()
        except Exception:  # noqa: BLE001 — fall back to the system store
            cafile = None
    return ssl.create_default_context(cafile=cafile)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """TCP to a validated IP literal; TLS (SNI and the certificate's
    hostname check) for the real hostname."""

    def __init__(self, address: str, port: int, *, server_hostname: str, timeout: float, context: ssl.SSLContext):
        super().__init__(address, port, timeout=timeout, context=context)
        self._server_hostname = server_hostname

    def connect(self):  # noqa: D401 — http.client API
        sock = socket.create_connection((self.host, self.port), self.timeout, self.source_address)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self.sock = self._context.wrap_socket(sock, server_hostname=self._server_hostname)


def _open(scheme: str, host: str, port: int, address: str, timeout: float) -> http.client.HTTPConnection:
    """Seam: a connection to ``address`` for ``scheme://host:port``. Tests
    monkeypatch."""
    if scheme == "https":
        return _PinnedHTTPSConnection(
            address, port, server_hostname=host, timeout=timeout, context=_ssl_context()
        )
    return http.client.HTTPConnection(address, port, timeout=timeout)


def _requote(target: str) -> str:
    """Percent-encode what ``http.client`` refuses in a request target
    (spaces, control characters, non-ASCII) while leaving existing
    ``%XX`` escapes and the reserved characters alone — what ``requests``
    does to a URL before sending it."""
    return quote(target, safe="!#$%&'()*+,/:;=?@[]~")


def _read_capped(resp: Any, max_bytes: int) -> bytes:
    declared = resp.getheader("Content-Length")
    if declared and str(declared).strip().isdigit() and int(declared) > max_bytes:
        raise ResponseTooLarge(f"declared {declared} bytes > {max_bytes}")
    chunks: List[bytes] = []
    total = 0
    while True:
        piece = resp.read(min(_READ_CHUNK, max_bytes - total + 1))
        if not piece:
            break
        total += len(piece)
        if total > max_bytes:
            raise ResponseTooLarge(f"body exceeds {max_bytes} bytes")
        chunks.append(piece)
    return b"".join(chunks)


def _request_pinned(
    url: str, addresses: List[str], timeout: float, headers: Mapping[str, str], max_bytes: int
) -> Tuple[int, Any, Optional[bytes]]:
    """One GET of ``url`` over the first validated address that accepts a
    connection. ``(status, headers, body)``; the body is None for a
    redirect status (the caller follows it)."""
    parts, port = _split(url)
    host = parts.hostname
    default_port = 443 if parts.scheme == "https" else 80
    host_literal = f"[{host}]" if ":" in host else host
    host_header = host_literal if port == default_port else f"{host_literal}:{port}"
    path = _requote(urlunsplit(("", "", parts.path or "/", parts.query, "")))
    request_headers: Dict[str, str] = {
        "Host": host_header,
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    request_headers.update({str(k): str(v) for k, v in (headers or {}).items()})

    last_exc: Optional[BaseException] = None
    for index, address in enumerate(addresses):
        conn = _open(parts.scheme, host, port, address, timeout)
        try:
            conn.request("GET", path, headers=request_headers)
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as exc:  # refused, unreachable, timeout, TLS, protocol
            conn.close()
            last_exc = exc
            if index + 1 < len(addresses):
                continue  # a host whose first answer is unreachable (an IPv6 address on a v4-only network)
            raise
        try:
            status = int(resp.status)
            if status in _REDIRECT_STATUSES:
                return status, resp.headers, None
            return status, resp.headers, _read_capped(resp, max_bytes)
        finally:
            conn.close()
    raise last_exc if last_exc is not None else UnsafeUrl("no address to connect to")


# ─────────────────────────────────────────────────────────────────────
# Proxies (the proxy connects; the static checks still run)
# ─────────────────────────────────────────────────────────────────────


def _proxies_for(url: str) -> Optional[Dict[str, str]]:
    """The proxy mapping ``requests`` would use for ``url``, or None when
    the environment names no proxy for its scheme / host."""
    from urllib.request import getproxies, proxy_bypass

    parts, _port = _split(url)
    proxies = {k.lower(): v for k, v in getproxies().items()}
    if not proxies.get(parts.scheme):
        return None
    try:
        if proxy_bypass(parts.hostname):
            return None
    except Exception:  # noqa: BLE001 — a broken no_proxy entry means "use the proxy"
        pass
    return proxies


def _request_via_proxy(
    url: str, proxies: Dict[str, str], timeout: float, headers: Mapping[str, str], max_bytes: int
) -> Tuple[int, Any, Optional[bytes]]:
    import requests

    request_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    request_headers.update({str(k): str(v) for k, v in (headers or {}).items()})
    with requests.get(
        url, headers=request_headers, timeout=timeout, allow_redirects=False, stream=True, proxies=proxies
    ) as resp:
        status = int(resp.status_code)
        if status in _REDIRECT_STATUSES:
            return status, resp.headers, None
        declared = resp.headers.get("Content-Length")
        if declared and str(declared).strip().isdigit() and int(declared) > max_bytes:
            raise ResponseTooLarge(f"declared {declared} bytes > {max_bytes}")
        buf = bytearray()
        for piece in resp.iter_content(chunk_size=_READ_CHUNK):
            if not piece:
                continue
            buf.extend(piece)
            if len(buf) > max_bytes:
                raise ResponseTooLarge(f"body exceeds {max_bytes} bytes")
        return status, resp.headers, bytes(buf)


def _static_host_check(url: str) -> None:
    """What can be checked without resolving: the scheme, and a host that
    is a literal address or a local name."""
    parts, _port = _split(url)
    host = parts.hostname
    if host.lower() in _LOCAL_HOSTNAMES:
        raise UnsafeUrl(f"{host!r} is a local hostname — refusing (SSRF guard)")
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return
    if not is_public_address(literal):
        raise UnsafeUrl(f"{host!r} is a non-public address — refusing (SSRF guard)")


# ─────────────────────────────────────────────────────────────────────
# safe_get
# ─────────────────────────────────────────────────────────────────────


def safe_get(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    headers: Optional[Mapping[str, str]] = None,
    max_redirects: int = MAX_REDIRECTS,
) -> Tuple[int, Any, bytes]:
    """GET ``url`` with the guard above → ``(status, headers, body)``.

    ``headers`` in the result is a case-insensitive mapping (``.get`` the
    way ``requests`` / ``http.client`` allow). Redirects are followed up to
    ``max_redirects`` hops, every hop re-checked; a 4xx / 5xx is returned,
    not raised. Raises ``UnsafeUrl`` (scheme / host / address / DNS),
    ``ResponseTooLarge`` (declared or streamed body over ``max_bytes``),
    ``TooManyRedirects``, or the socket / TLS / protocol error of the last
    address tried.
    """
    timeout = float(timeout) if timeout and float(timeout) > 0 else DEFAULT_TIMEOUT
    max_bytes = int(max_bytes) if max_bytes and int(max_bytes) > 0 else DEFAULT_MAX_BYTES
    current = str(url or "").strip()
    for _hop in range(max(0, int(max_redirects)) + 1):
        proxies = _proxies_for(current)
        if proxies:
            _static_host_check(current)
            status, resp_headers, body = _request_via_proxy(current, proxies, timeout, headers or {}, max_bytes)
        else:
            addresses = check_url(current)
            status, resp_headers, body = _request_pinned(current, addresses, timeout, headers or {}, max_bytes)
        if status in _REDIRECT_STATUSES:
            location = resp_headers.get("Location") if resp_headers is not None else None
            if not location:
                raise UnsafeUrl(f"HTTP {status} without a Location header")
            current = urljoin(current, str(location).strip())
            continue
        return status, resp_headers, body if body is not None else b""
    raise TooManyRedirects(f"more than {max_redirects} redirects")
