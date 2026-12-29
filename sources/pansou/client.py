"""Bounded reads from one PanSou instance: a search and a link check. Standard library only.

urllib follows the system proxy. Only the configured instance is contacted, and a refusal is never
retried against another one.
"""

import http.client
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlsplit

from core.errors import refusal
from core.receipts import ReadAttempts

ENV, PUBLIC = "PERSONAL_AGENT_PANSOU", "https://so.252035.xyz"
MAX_BYTES, TIMEOUT = 8_000_000, 40
MAX_DIAGNOSTIC_BYTES = 512
# Every read makes at most two requests. A new keyword is answered from Telegram first while the
# plugins fill the cache, and the public instance answers the same keyword from caches filled
# differently. So a search with fewer than FEW links is asked once more and both answers are kept.
FEW, RETRY_AFTER = 5, 6
# A server error or dropped connection is asked once more. A refusal never is.
TRANSIENT, PAUSE = ("TOOL_ERROR", "TOOL_UNAVAILABLE"), 2
HTTP_ERRORS = {401: "NEED_LOGIN", 402: "QUOTA_EXCEEDED", 403: "ACCESS_RESTRICTED",
               407: "ACCESS_RESTRICTED", 429: "RATE_LIMITED"}
ERROR_CODES = {"AUTH_TOKEN_MISSING": "NEED_LOGIN", "AUTH_TOKEN_INVALID": "NEED_LOGIN",
               **{str(status): code for status, code in HTTP_ERRORS.items()}}
TRANSIENT_HTTP = {500, 502, 503, 504}
_SHARED = ipaddress.ip_network("100.64.0.0/10")  # Carrier-grade NAT, used by mesh VPNs for home servers.


def _nearby(host):
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address in _SHARED


def base_url():
    """The configured instance without a trailing slash, or None when the setting is unusable.

    Plain http is accepted only for this machine and the local network, so a keyword never
    crosses the internet unencrypted.
    """
    value = os.environ.get(ENV, PUBLIC).strip()
    try:
        parts = urlsplit(value)
        host = parts.hostname
        parts.port  # Raises on a malformed port.
    except ValueError:
        return None
    if (not value.isprintable() or not host or parts.username or parts.password or parts.query
            or parts.fragment or parts.scheme not in ("http", "https")
            or parts.scheme == "http" and not _nearby(host)):
        return None
    return value.rstrip("/")


def _read_json(response):
    raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("响应过大")
    return json.loads(raw)


def _error_body(response):
    """Only a short, explicitly plain-text HTTP error may supply a free-form diagnostic."""
    headers = response.headers or {}
    media = (headers.get("Content-Type") or headers.get("content-type") or "").partition(";")[0].strip().lower()
    if media in ("text/html", "application/xhtml+xml"):
        return None
    if media != "text/plain":
        return _read_json(response)
    raw = response.read(MAX_DIAGNOSTIC_BYTES + 1)
    if len(raw) > MAX_DIAGNOSTIC_BYTES:
        return None
    message = raw.decode("utf-8-sig").strip()
    if message.startswith(("{", "[")):
        return json.loads(message)  # Inspect only JSON error fields, even if mislabeled.
    if message.isprintable() and not re.search(r"[<>{}]", message):
        return {"error": message}
    return None


def _http_failure(status, response=None):
    """A body can establish a refusal, never turn an HTTP failure into success."""
    code = HTTP_ERRORS.get(status)
    if not code and response is not None:
        try:
            code = refusal(_error_body(response), ERROR_CODES, http_error=True)
        except (ValueError, RecursionError, OSError, http.client.HTTPException):
            pass
    if code or status in TRANSIENT_HTTP:
        return None, code or "TOOL_ERROR"
    return {"error": "TOOL_ERROR"}, None


def _call(url, body=None):
    """Return (decoded JSON, None) or (None, error code). No response text leaves this module."""
    headers = {"User-Agent": "PersonalAgent", "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        request = urllib.request.Request(url, data=body, headers=headers)
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return _read_json(response), None
    except urllib.error.HTTPError as error:
        with error:
            return _http_failure(error.code, error)
    except (OSError, http.client.HTTPException) as error:
        reason = error.reason if isinstance(error, urllib.error.URLError) else error
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return None, "TIMEOUT"
        # CONNECT refusals reach urllib as an OSError, without an HTTPError object.
        tunnel = re.match(r"Tunnel connection failed:\s*([0-9]{3})\b", str(reason), re.I)
        if tunnel:
            return _http_failure(int(tunnel[1]))
        return None, "TOOL_UNAVAILABLE"
    except (ValueError, RecursionError):  # Invalid redirects and malformed responses are not transient.
        return {"error": "TOOL_ERROR"}, None


def search_groups(data):
    """Only a valid success envelope can trigger another read or prove an empty search."""
    if (not isinstance(data, dict) or type(data.get("code")) is not int or data["code"] != 0
            or data.get("error") or data.get("ok") is False or data.get("isError") is True
            or data.get("Code") or not isinstance(data.get("data"), dict)):
        return None
    payload = data["data"]
    total, merged = payload.get("total"), payload.get("merged_by_type")
    if "total" in payload and (type(total) is not int or total < 0):
        return None
    if merged is None and total == 0:
        return {}
    if not isinstance(merged, dict) or not all(isinstance(rows, list) for rows in merged.values()):
        return None
    # Some instances omit total when links exist. A zero needs independent confirmation.
    if not any(merged.values()):
        return {} if total == 0 else None
    if total == 0:
        return None
    return merged


class Instance:
    LOCAL_NOTE = "仅检查实例地址格式和 HTTPS 支持，未连接实例"

    @staticmethod
    def available():
        return base_url() is not None and hasattr(urllib.request, "HTTPSHandler")

    @staticmethod
    def fetch_request(action, params):
        base = base_url()
        if base is None:
            return {"error": "TOOL_UNAVAILABLE"}
        if action == "check":
            link = {"disk_type": params["disk"], "url": params["target"], "password": params.get("code", "")}
            url, body = base + "/api/check/links", json.dumps({"items": [link]}).encode()
        else:
            url, body = base + "/api/search?" + urlencode({"kw": params["query"], "res": "merge", "src": "all",
                                                           "cloud_types": params["cloud_types"]}), None
        data, error = _call(url, body)
        first = {"error": error} if error else data
        groups = search_groups(first) if action == "search" else None
        if error in TRANSIENT:
            time.sleep(PAUSE)
        elif groups is not None and sum(map(len, groups.values())) < FEW:
            time.sleep(RETRY_AFTER)
        else:
            return ReadAttempts((first,))
        second, error = _call(url, body)
        return ReadAttempts((first, {"error": error} if error else second))
