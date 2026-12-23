"""``shared/safe_http.py``: the SSRF guard every outbound fetch of a
user-supplied URL goes through (thumbnail tiles, the media embedding lane).

No network: the resolver (``_getaddrinfo``) and the connection factory
(``_open``) are replaced. Pins

- the address rule (``is_public_address``): private / loopback /
  link-local (the cloud metadata endpoint) / shared / reserved /
  multicast / unspecified / documentation ranges and the IPv6 forms that
  embed one of them are refused; public v4 and v6 pass;
- ``resolve_public_addresses``: one internal answer among public ones
  refuses the whole host; DNS failures and local hostnames refuse;
- ``safe_get``: http(s) only; the connection is pinned to a validated
  address with the real hostname in ``Host``; a redirect to a host that
  resolves privately is refused; more than ``max_redirects`` hops is
  refused; a declared or streamed body above the cap is refused; a 4xx is
  returned, not raised; an unreachable first address falls through to the
  next.
"""

from __future__ import annotations

import http.client
import os
import socket
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from shared import safe_http  # noqa: E402


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.1", "172.16.5.4", "192.168.1.1",       # private
        "127.0.0.1", "127.1.2.3",                       # loopback
        "169.254.169.254", "169.254.1.1",               # link-local / cloud metadata
        "100.64.0.1", "100.100.100.200",                # shared address space (Alibaba IMDS)
        "0.0.0.0", "255.255.255.255", "240.0.0.1",      # unspecified / broadcast / reserved
        "224.0.0.1",                                    # multicast
        "192.0.2.1", "198.18.0.1", "203.0.113.9",       # documentation / benchmarking
        "::1", "::", "fd00::1", "fc00::1", "fe80::1",   # v6 loopback / unspecified / ULA / link-local
        "fd00:ec2::254",                                # AWS IMDS v6
        "::ffff:127.0.0.1", "::ffff:10.0.0.1",          # IPv4-mapped private
        "64:ff9b::7f00:1",                              # NAT64 of 127.0.0.1
        "2002:7f00:1::1",                               # 6to4 of 127.0.0.1
        "ff02::1",                                      # v6 multicast
        "not-an-address", "", "1.2.3",
    ],
)
def test_non_public_addresses_are_refused(address):
    assert safe_http.is_public_address(address) is False


@pytest.mark.parametrize("address", ["8.8.8.8", "93.184.216.34", "2606:4700::1111", "::ffff:8.8.8.8", " 1.1.1.1 "])
def test_public_addresses_pass(address):
    assert safe_http.is_public_address(address) is True


def _infos(*addresses):
    return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 80)) for a in addresses]


def test_resolution_refuses_a_single_internal_answer(monkeypatch):
    monkeypatch.setattr(safe_http, "_getaddrinfo", lambda host, port: _infos("93.184.216.34", "10.0.0.7"))
    with pytest.raises(safe_http.UnsafeUrl, match="non-public"):
        safe_http.resolve_public_addresses("mixed.example")
    monkeypatch.setattr(safe_http, "_getaddrinfo", lambda host, port: _infos("93.184.216.34", "93.184.216.34", "2606:2800::1%eth0"))
    assert safe_http.resolve_public_addresses("ok.example") == ["93.184.216.34", "2606:2800::1"]


def test_resolution_failures_and_local_names_refuse(monkeypatch):
    def _fail(host, port):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(safe_http, "_getaddrinfo", _fail)
    with pytest.raises(safe_http.UnsafeUrl, match="DNS"):
        safe_http.resolve_public_addresses("nxdomain.example")
    monkeypatch.setattr(safe_http, "_getaddrinfo", lambda host, port: _infos("8.8.8.8"))
    with pytest.raises(safe_http.UnsafeUrl, match="local hostname"):
        safe_http.resolve_public_addresses("localhost")
    monkeypatch.setattr(safe_http, "_getaddrinfo", lambda host, port: [])
    with pytest.raises(safe_http.UnsafeUrl):
        safe_http.resolve_public_addresses("empty.example")


@pytest.mark.parametrize("url", ["ftp://x.example/a", "file:///etc/passwd", "gopher://x", "http:///nohost", "mailto:a@b"])
def test_only_http_schemes_with_a_host_are_fetched(monkeypatch, url):
    monkeypatch.setattr(safe_http, "_getaddrinfo", lambda host, port: pytest.fail("resolved before the scheme check"))
    with pytest.raises(safe_http.UnsafeUrl):
        safe_http.safe_get(url)


# ─────────────────────────────────────────────────────────────────────
# A fake HTTP layer: hosts → address; (host, path) → response
# ─────────────────────────────────────────────────────────────────────


class _Response:
    def __init__(self, status=200, headers=None, body=b"", chunk=65536):
        self.status = status
        self.headers = http.client.HTTPMessage()
        for k, v in (headers or {}).items():
            self.headers[k] = v
        self._body = body
        self._pos = 0

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def read(self, amt=None):
        if amt is None:
            amt = len(self._body) - self._pos
        piece = self._body[self._pos:self._pos + amt]
        self._pos += len(piece)
        return piece


class _Connection:
    def __init__(self, world, scheme, host, port, address, timeout):
        self.world = world
        self.scheme, self.host, self.port, self.address, self.timeout = scheme, host, port, address, timeout
        self.requests = []

    def request(self, method, path, headers=None):
        self.world.calls.append({
            "scheme": self.scheme, "host": self.host, "port": self.port, "address": self.address,
            "path": path, "headers": dict(headers or {}), "timeout": self.timeout,
        })
        spec = self.world.routes.get((self.host, path))
        if spec is None:
            self._response = _Response(404)
            return
        if isinstance(spec, Exception):
            raise spec
        if self.address in self.world.unreachable:
            raise ConnectionRefusedError("refused")
        self._response = spec

    def getresponse(self):
        return self._response

    def close(self):
        pass


class _World:
    def __init__(self, monkeypatch):
        self.dns = {}
        self.routes = {}
        self.calls = []
        self.unreachable = set()
        monkeypatch.setattr(safe_http, "_getaddrinfo", self._getaddrinfo)
        monkeypatch.setattr(safe_http, "_open", lambda scheme, host, port, address, timeout: _Connection(self, scheme, host, port, address, timeout))
        monkeypatch.setattr(safe_http, "_proxies_for", lambda url: None)

    def _getaddrinfo(self, host, port):
        if host not in self.dns:
            raise socket.gaierror(f"unknown host {host}")
        return _infos(*self.dns[host])


@pytest.fixture()
def world(monkeypatch):
    return _World(monkeypatch)


def test_get_is_pinned_to_the_validated_address_with_the_real_host_header(world):
    world.dns["img.example"] = ["93.184.216.34"]
    world.routes[("img.example", "/a.png?x=1")] = _Response(200, {"Content-Type": "image/png", "Content-Length": "4"}, b"\x89PNG")
    status, headers, body = safe_http.safe_get("https://img.example/a.png?x=1", timeout=7, max_bytes=100)
    assert (status, body) == (200, b"\x89PNG")
    assert headers.get("content-type") == "image/png"  # case-insensitive mapping
    call = world.calls[0]
    assert call["address"] == "93.184.216.34" and call["scheme"] == "https" and call["port"] == 443
    assert call["headers"]["Host"] == "img.example" and call["timeout"] == 7
    assert call["headers"]["Accept-Encoding"] == "identity"


def test_non_default_port_and_spaces_in_the_path(world):
    world.dns["img.example"] = ["93.184.216.34"]
    world.routes[("img.example", "/my%20file.png")] = _Response(200, {}, b"ok")
    status, _headers, body = safe_http.safe_get("http://img.example:8080/my file.png")
    assert status == 200 and body == b"ok"
    assert world.calls[0]["headers"]["Host"] == "img.example:8080" and world.calls[0]["port"] == 8080


def test_a_redirect_to_a_private_host_is_refused(world):
    world.dns["public.example"] = ["93.184.216.34"]
    world.dns["internal.example"] = ["10.0.0.5"]
    world.routes[("public.example", "/go")] = _Response(302, {"Location": "http://internal.example/admin"})
    world.routes[("internal.example", "/admin")] = _Response(200, {}, b"secret")
    with pytest.raises(safe_http.UnsafeUrl, match="non-public"):
        safe_http.safe_get("http://public.example/go")
    # The first hop was made; the private one never was.
    assert [c["host"] for c in world.calls] == ["public.example"]


def test_a_redirect_to_a_literal_metadata_address_is_refused(world):
    world.dns["public.example"] = ["93.184.216.34"]
    world.dns["169.254.169.254"] = ["169.254.169.254"]
    world.routes[("public.example", "/go")] = _Response(301, {"Location": "http://169.254.169.254/latest/meta-data/"})
    with pytest.raises(safe_http.UnsafeUrl):
        safe_http.safe_get("http://public.example/go")


def test_redirects_are_followed_with_every_hop_checked_and_capped(world):
    world.dns["a.example"] = ["93.184.216.34"]
    world.dns["b.example"] = ["93.184.216.35"]
    world.routes[("a.example", "/x")] = _Response(301, {"Location": "https://b.example/y"})
    world.routes[("b.example", "/y")] = _Response(307, {"Location": "/z"})
    world.routes[("b.example", "/z")] = _Response(200, {"Content-Type": "text/plain"}, b"done")
    status, _h, body = safe_http.safe_get("https://a.example/x")
    assert (status, body) == (200, b"done")
    assert [(c["host"], c["address"]) for c in world.calls] == [
        ("a.example", "93.184.216.34"), ("b.example", "93.184.216.35"), ("b.example", "93.184.216.35"),
    ]
    # A loop runs out of hops.
    world.routes[("a.example", "/loop")] = _Response(302, {"Location": "/loop"})
    with pytest.raises(safe_http.TooManyRedirects):
        safe_http.safe_get("https://a.example/loop", max_redirects=3)
    # A redirect without a Location is refused rather than returned.
    world.routes[("a.example", "/broken")] = _Response(302, {})
    with pytest.raises(safe_http.UnsafeUrl):
        safe_http.safe_get("https://a.example/broken")


def test_body_caps_declared_and_streamed(world):
    world.dns["big.example"] = ["93.184.216.34"]
    world.routes[("big.example", "/declared")] = _Response(200, {"Content-Length": "5000"}, b"x" * 10)
    with pytest.raises(safe_http.ResponseTooLarge):
        safe_http.safe_get("http://big.example/declared", max_bytes=100)
    world.routes[("big.example", "/streamed")] = _Response(200, {}, b"x" * 300)
    with pytest.raises(safe_http.ResponseTooLarge):
        safe_http.safe_get("http://big.example/streamed", max_bytes=100)
    world.routes[("big.example", "/fits")] = _Response(200, {}, b"x" * 100)
    assert safe_http.safe_get("http://big.example/fits", max_bytes=100)[2] == b"x" * 100


def test_errors_statuses_and_address_fallthrough(world):
    world.dns["err.example"] = ["93.184.216.34"]
    world.routes[("err.example", "/missing")] = _Response(404, {}, b"nope")
    assert safe_http.safe_get("http://err.example/missing")[0] == 404  # returned, not raised
    world.dns["dual.example"] = ["2606:2800::1", "93.184.216.34"]
    world.unreachable.add("2606:2800::1")
    world.routes[("dual.example", "/")] = _Response(200, {}, b"reached")
    assert safe_http.safe_get("http://dual.example/")[2] == b"reached"
    assert [c["address"] for c in world.calls if c["host"] == "dual.example"] == ["2606:2800::1", "93.184.216.34"]
    world.unreachable.add("93.184.216.34")
    with pytest.raises(OSError):
        safe_http.safe_get("http://dual.example/")


def test_check_url_resolves_the_host_only_after_the_scheme_check(world):
    world.dns["ok.example"] = ["93.184.216.34"]
    assert safe_http.check_url("https://ok.example/a") == ["93.184.216.34"]
    with pytest.raises(safe_http.UnsafeUrl):
        safe_http.check_url("https://nxdomain.example/a")
