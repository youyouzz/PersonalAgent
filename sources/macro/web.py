"""Small, run-scoped HTTP client for the public statistical feeds."""
from functools import lru_cache
import gzip
import socket
from http.client import RemoteDisconnected
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def official(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in ("https", "http") or not host.endswith(".gov.cn") or parts.username:
        raise ValueError("来源超出官方公开站点范围")
    return url


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, official(newurl))


class Client:
    """Reuse one page when several indicators share a publication. No persistent raw files."""
    def __init__(self):
        self.requests = 0
        self._read = lru_cache(maxsize=32)(self._read)

    def __call__(self, url, data=None, encoding=None):
        if isinstance(data, dict):
            data = urlencode(data).encode()
        return self._read(url, data, encoding)

    def _read(self, url, data, encoding):
        # Retry a dropped connection once, never a verification page or HTTP refusal.
        try:
            return self._download(url, data, encoding)
        except (socket.timeout, RemoteDisconnected):
            pass
        except URLError as exc:
            if not isinstance(exc.reason, (socket.timeout, ConnectionResetError)):
                raise
        return self._download(url, data, encoding)

    def _download(self, url, data, encoding):
        req = Request(official(url), data=data, headers={"User-Agent": "Mozilla/5.0 (compatible; PersonalAgent/1.0)",
                                                         "Accept-Encoding": "gzip"})
        self.requests += 1
        with build_opener(_Redirect).open(req, timeout=15) as response:
            raw = response.read(16_000_001)
            if len(raw) > 16_000_000:
                raise ValueError("官方页面过大")
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            if encoding == "bytes":
                return raw
            if encoding:
                return raw.decode(encoding)
            try:
                return raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                return raw.decode("gb18030")
