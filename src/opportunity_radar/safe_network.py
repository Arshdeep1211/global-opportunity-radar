"""Bounded HTTPS reads for public provider and career-page data."""
import ipaddress
import http.client
import json
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, *, pinned_ip, **kwargs):
        super().__init__(host, **kwargs)
        self.pinned_ip = pinned_ip

    def connect(self):
        # Keep the original hostname for SNI/certificate verification, but never
        # resolve it again after the public-address check.
        raw = socket.create_connection((self.pinned_ip, self.port), self.timeout,
                                       self.source_address)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, pinned_ip):
        super().__init__()
        self.pinned_ip = pinned_ip

    def https_open(self, request):
        return self.do_open(lambda host, **kwargs: _PinnedHTTPSConnection(
            host, pinned_ip=self.pinned_ip, **kwargs), request,
            context=self._context, check_hostname=self._check_hostname)


def _validate(url, allowed_domains=None):
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Provider URL must be public HTTPS without credentials")
    if parsed.port not in (None, 443):
        raise ValueError("Provider URL must use the standard HTTPS port")
    host = parsed.hostname.lower().rstrip(".")
    if allowed_domains is not None and not any(host == domain or host.endswith("." + domain) for domain in allowed_domains):
        raise ValueError("Provider URL is outside its allowed domain")
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(info[4][0]).is_global for info in addresses):
        raise ValueError("Provider URL resolves to a private or nonpublic address")
    return addresses[0][4][0]


def _open_with_retry(opener, request, timeout):
    # One deterministic retry for gateway faults. Do not retry rate limits or
    # service-unavailable responses; those can signal an upstream capacity limit.
    try:
        return opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code not in {502, 504}:
            raise
        exc.close()
        time.sleep(0.5)
        return opener.open(request, timeout=timeout)


def fetch_bytes(request, *, timeout=25, max_bytes=5_000_000, allowed_domains=None):
    url = request.full_url if isinstance(request, urllib.request.Request) else request
    pinned_ip = _validate(url, allowed_domains)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect,
                                       _PinnedHTTPSHandler(pinned_ip))
    with _open_with_retry(opener, request, timeout) as response:
        if int(response.headers.get("Content-Length", 0)) > max_bytes:
            raise ValueError("Provider response is too large")
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes: raise ValueError("Provider response is too large")
        return body


def fetch_json(request, *, timeout=25, max_bytes=5_000_000, allowed_domains=None):
    return json.loads(fetch_bytes(request, timeout=timeout, max_bytes=max_bytes, allowed_domains=allowed_domains))


def fetch_to_file(request, path, *, timeout=120, max_bytes=600_000_000, allowed_domains=None):
    """Stream a bounded HTTPS response into a caller-owned temporary file."""
    url = request.full_url if isinstance(request, urllib.request.Request) else request
    pinned_ip = _validate(url, allowed_domains)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect,
                                       _PinnedHTTPSHandler(pinned_ip))
    with _open_with_retry(opener, request, timeout) as response:
        if int(response.headers.get("Content-Length", 0)) > max_bytes:
            raise ValueError("Provider response is too large")
        total = 0
        with open(path, "wb") as destination:
            while True:
                chunk = response.read(1_048_576)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError("Provider response is too large")
                destination.write(chunk)
        return response.headers.get("Last-Modified", "")
