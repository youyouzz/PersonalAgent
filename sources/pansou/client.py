"""Bounded reads from one PanSou instance: a search and a link check. Standard library only.

urllib follows the system proxy. Only the configured instance is contacted, and a refusal is never
retried against another one.
"""

import ipaddress
import json
import os
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlsplit

ENV, PUBLIC = "PERSONAL_AGENT_PANSOU", "https://so.252035.xyz"
MAX_BYTES, TIMEOUT = 8_000_000, 40
# Every read makes at most two requests. A new keyword is answered from Telegram first while the
# plugins fill the cache, and the public instance answers the same keyword from caches filled
# differently. So a search with fewer than FEW links is asked once more and both answers are kept.
FEW, RETRY_AFTER = 5, 6
# A server error or dropped connection is asked once more. A refusal never is.
TRANSIENT, PAUSE = ("TOOL_ERROR", "TOOL_UNAVAILABLE"), 2
HTTP_ERRORS = {401: "NEED_LOGIN", 403: "ACCESS_RESTRICTED", 429: "RATE_LIMITED"}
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


def _call(url, body=None):
    """Return (decoded JSON, None) or (None, error code). No response text leaves this module."""
    headers = {"User-Agent": "PersonalAgent", "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        error.close()
        return None, HTTP_ERRORS.get(error.code, "TOOL_ERROR")
    except urllib.error.URLError as error:
        timed_out = isinstance(error.reason, (TimeoutError, socket.timeout))
        return None, "TIMEOUT" if timed_out else "TOOL_UNAVAILABLE"
    except (TimeoutError, socket.timeout):
        return None, "TIMEOUT"
    except OSError:
        return None, "TOOL_UNAVAILABLE"
    if len(raw) > MAX_BYTES:
        return None, "TOOL_ERROR"
    try:
        return json.loads(raw), None
    except ValueError:  # A challenge or error page instead of the API.
        return None, "TOOL_ERROR"


def _groups(data):
    """Links by drive from a successful search answer, or None."""
    if isinstance(data, dict) and data.get("code") == 0 and isinstance(data.get("data"), dict):
        merged = data["data"].get("merged_by_type") or {}
        if isinstance(merged, dict) and all(isinstance(rows, list) for rows in merged.values()):
            return merged
    return None


def _union(first, second):
    """Both answers in one, the first one's links first. The adapter removes duplicates."""
    a, b = _groups(first), _groups(second)
    if a is None or b is None:
        return first
    merged = {disk: [*a.get(disk, ()), *b.get(disk, ())] for disk in {**a, **b}}
    return {"code": 0, "message": "success",
            "data": {"total": sum(map(len, merged.values())), "merged_by_type": merged}}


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
        if error in TRANSIENT:
            time.sleep(PAUSE)
            data, error = _call(url, body)
        elif not error and action == "search" and sum(map(len, (_groups(data) or {}).values())) < FEW:
            time.sleep(RETRY_AFTER)
            again, failed = _call(url)
            data = data if failed else _union(data, again)
        return {"error": error} if error else data
