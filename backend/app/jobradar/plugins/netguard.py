"""The one outbound HTTP path for plugin, paste-a-link and check-links requests (FLOW-SPEC 4.8).

Every hop is checked: scheme, port, allowed host, and every resolved address must be public. The request then goes
to the checked IP (Host header and TLS server name keep the original host), so a second DNS answer cannot redirect it.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable

import httpx

from ..sources.base import SourceError

# httpx logs every request URL at INFO, and some URLs hold a key (Jooble, Adzuna, secret webhook links).
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

MAX_BYTES = 25_000_000
TOTAL_TIMEOUT = 60.0
TEST_IP = "93.184.216.34"  # what an injected test transport "resolves" to unless a fake resolver is given
NAT64 = ipaddress.ip_network("64:ff9b::/96")
IPV4_COMPATIBLE = ipaddress.ip_network("::/96")
GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")

Resolver = Callable[[str, int], Awaitable[list[str]]]


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [i[4][0] for i in infos]


async def _test_resolver(host: str, port: int) -> list[str]:
    return [TEST_IP]


def public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6:
        inner = ip.ipv4_mapped or ip.sixtofour
        if inner is None and (ip in NAT64 or (ip in IPV4_COMPATIBLE and int(ip) > 1)):  # not :: or ::1
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            ip = inner
        elif ip not in GLOBAL_UNICAST:  # site-local, IPv4-translated and other special ranges
            return False
    return ip.is_global and not ip.is_multicast


def host_allowed(host: str, allowed: Iterable[str]) -> bool:
    for a in allowed:
        a = a.lower()
        if host == a or (a.startswith("*.") and host.endswith(a[1:])):
            return True
    return False


# Names that never mean a public server.
INTERNAL_SUFFIXES = (".localhost", ".localdomain", ".local", ".internal", ".home.arpa")


def host_problem(host: str) -> str | None:
    """What is wrong with a host by its text alone (no DNS): a private address or a known internal name."""
    host = host.lower().rstrip(".").split("%")[0]
    try:
        address = str(ipaddress.ip_address(host))
    except ValueError:
        address = ""
        if re.fullmatch(r"\d[0-9a-fx.]*", host):  # 127.1, 2130706433 and 0x7f000001 are addresses too
            try:
                address = socket.inet_ntoa(socket.inet_aton(host))
            except OSError:
                pass
    if address:
        return None if public_ip(address) else f"{host} is a private or local network address"
    if host in ("localhost", "metadata", "ip6-localhost") or f".{host}".endswith(INTERNAL_SUFFIXES):
        return f"{host} is a local or internal name"
    return None


def _blocked(text: str) -> SourceError:
    return SourceError("blocked", text)


async def _body(res: httpx.Response, max_bytes: int) -> AsyncIterator[bytes]:
    """The decompressed body in pieces, never more than max_bytes + 1 in all, so a small compressed answer cannot
    fill the memory. We ask for no compression; one gzip or deflate layer is still accepted."""
    codings = [c.strip().lower() for c in res.headers.get("content-encoding", "").split(",")]
    codings = [c for c in codings if c not in ("", "identity")]
    if len(codings) > 1 or (codings and codings[0] not in ("gzip", "x-gzip", "deflate")):
        raise _blocked("the response uses a compression that is not accepted")
    unzip = None
    size = 0
    # res.stream is the raw body; unlike aiter_raw() it also works for an already-loaded test response.
    async for chunk in res.stream:
        if codings:
            if unzip is None:
                if not chunk:
                    continue
                if codings[0] != "deflate":
                    wbits = 16 + zlib.MAX_WBITS
                else:  # "deflate" is sent both with and without the zlib header
                    wbits = zlib.MAX_WBITS if chunk[0] & 0x0F == 8 else -zlib.MAX_WBITS
                unzip = zlib.decompressobj(wbits)
            try:
                chunk = unzip.decompress(chunk, max_bytes + 1 - size)
            except zlib.error:
                raise SourceError("network", "the response could not be decompressed") from None
        size += len(chunk)
        if size > max_bytes:
            raise SourceError("too_large", f"response is larger than {max_bytes // 1_000_000} MB")
        yield chunk
        if unzip is not None and unzip.eof:
            return


class SafeHttp:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, resolver: Resolver | None = None,
                 allow_private: bool = False, allow_http: bool = False):
        self.transport = transport
        self.resolver = resolver or (_test_resolver if transport is not None else system_resolver)
        self.allow_private, self.allow_http = allow_private, allow_http

    async def _check(self, url: httpx.URL, allowed_hosts, deny_hosts) -> str:
        """Raises unless the URL may be opened; returns the IP address to connect to."""
        if url.scheme != "https" and not (url.scheme == "http" and self.allow_http):
            raise _blocked("only https links are allowed")
        if url.userinfo:
            raise _blocked("a link must not contain a user name or password")
        host = url.host.lower().rstrip(".")
        if not host:
            raise _blocked("the link has no host")
        port = url.port or (443 if url.scheme == "https" else 80)
        if not self.allow_private and port != (443 if url.scheme == "https" else 80):
            raise _blocked(f"port {port} is not allowed")
        if allowed_hosts is not None and not host_allowed(host, allowed_hosts):
            raise _blocked(f"{host} is not an allowed host for this plugin")
        if any(host == d or host.endswith("." + d) for d in deny_hosts):
            raise _blocked(f"{host} pages are never opened")
        try:
            ipaddress.ip_address(host.split("%")[0])
            addresses = [host]
        except ValueError:
            try:
                addresses = await self.resolver(host, port)
            except (OSError, UnicodeError):
                raise SourceError("network", f"could not resolve {host}") from None
        if not addresses:
            raise SourceError("network", f"could not resolve {host}")
        if not self.allow_private and not all(public_ip(a) for a in addresses):
            raise _blocked(f"{host} points to a private or local network address")
        return addresses[0]

    async def request(
        self, method: str, url: str, *, allowed_hosts: Iterable[str] | None, headers: dict | None = None,
        params: dict | None = None, json=None, data=None, timeout: float = 20.0, max_bytes: int = MAX_BYTES,
        max_redirects: int = 3, secret_headers: Iterable[str] = (), secret_payload: bool = False,
        deny_hosts: Iterable[str] = (), until: Callable[[bytes], bool] | None = None,
    ) -> httpx.Response:
        """One request with checked redirects. `secret_payload`: the URL or body holds a secret, so it may not move to
        another host. `until` is given each new piece of the body and stops reading early by returning True (event
        streams). Raises SourceError or httpx errors."""
        try:
            return await asyncio.wait_for(self._request(
                method, url, allowed_hosts, headers, params, json, data, timeout, max_bytes, max_redirects,
                secret_headers, secret_payload, deny_hosts, until), TOTAL_TIMEOUT)
        except TimeoutError:
            raise SourceError("timeout", "request timed out") from None

    async def _request(self, method, url, allowed_hosts, headers, params, json, data, timeout, max_bytes,
                       max_redirects, secret_headers, secret_payload, deny_hosts, until) -> httpx.Response:
        try:
            current = httpx.URL(url)
            if params:
                current = current.copy_merge_params(params)
        except (httpx.InvalidURL, ValueError, TypeError):
            raise _blocked("the link is not a valid URL") from None
        head = {k: v for k, v in (headers or {}).items() if k.lower() != "accept-encoding"}
        head["Accept-Encoding"] = "identity"
        allowed_hosts = None if allowed_hosts is None else list(allowed_hosts)
        for hop in range(max_redirects + 1):
            ip = await self._check(current, allowed_hosts, deny_hosts)
            host_header = current.netloc.decode("ascii")
            target, extensions = current, {}
            if self.transport is None:
                target = current.copy_with(host=ip)
                extensions = {"sni_hostname": current.host}
            async with httpx.AsyncClient(transport=self.transport, timeout=timeout, trust_env=False) as client:
                req = client.build_request(method, target, headers={**head, "Host": host_header}, json=json, data=data,
                                           extensions=extensions)
                res = await client.send(req, stream=True, follow_redirects=False)
                try:
                    location = res.headers.get("location")
                    if res.status_code in (301, 302, 303, 307, 308) and location and method == "GET":
                        if hop == max_redirects:
                            raise SourceError("network", "too many redirects")
                        nxt = current.join(location)
                        if nxt.host != current.host:
                            if secret_payload:
                                raise _blocked("refused a redirect to another host: the request holds a secret")
                            drop = {"authorization", *(h.lower() for h in secret_headers)}
                            head = {k: v for k, v in head.items() if k.lower() not in drop}
                        current = nxt
                        continue
                    body = bytearray()
                    async for chunk in _body(res, max_bytes):
                        body += chunk
                        if until is not None and until(chunk):
                            break
                    kept = [(k, v) for k, v in res.headers.multi_items()
                            if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")]
                    return httpx.Response(res.status_code, headers=kept, content=bytes(body), request=req)
                finally:
                    await res.aclose()
        raise SourceError("network", "too many redirects")  # pragma: no cover
