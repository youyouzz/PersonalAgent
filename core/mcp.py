"""Bounded, anonymous Streamable HTTP reads. Endpoints and tools come from adapters only."""

import http.client
import json
import re
import socket
import ssl
import time
from urllib.parse import urlsplit

PROTOCOL = "2025-06-18"
MAX_BYTES = 4_000_000
TIMEOUT = 20
HTTP_ERRORS = {400: "BAD_INPUT", 401: "NEED_LOGIN", 402: "QUOTA_EXCEEDED", 403: "ACCESS_RESTRICTED",
               408: "TIMEOUT", 429: "RATE_LIMITED", 504: "TIMEOUT"}


def failure(data):
    """Classify explicit RPC and MCP errors, never matching snippets from a successful search."""
    if not isinstance(data, dict):
        return None
    if not data.get("error") and not data.get("isError") and isinstance(data.get("result"), dict):
        data = data["result"]
    error = data.get("error")
    if not error and not data.get("isError"):
        return None
    error = error or data
    code = str(error.get("code", "")) if isinstance(error, dict) else str(error)
    if code in ("TOOL_ERROR", "TOOL_UNAVAILABLE", "NO_CONTENT", "QUOTA_EXCEEDED"):
        return code
    if re.fullmatch("[0-9]{3}", code) and int(code) in HTTP_ERRORS:
        return HTTP_ERRORS[int(code)]
    detail = str(error)[:4096]
    for pattern, reason in ((r"rate.limit|too many requests|限流", "RATE_LIMITED"),
                            (r"quota|insufficient credits|payment required|额度不足", "QUOTA_EXCEEDED"),
                            (r"captcha|验证码", "CAPTCHA"),
                            (r"unauthorized|auth.required|need.login", "NEED_LOGIN"),
                            (r"forbidden|access.denied|access.restricted", "ACCESS_RESTRICTED"),
                            (r"time.?out|timed out", "TIMEOUT"),
                            (r"invalid.params|invalid.argument|bad.input", "BAD_INPUT")):
        if re.search(pattern, detail, re.I):
            return reason
    return "BAD_INPUT" if code == "-32602" else "TOOL_ERROR"


def text_blocks(data):
    """Extract only successful text content. Never load resources or follow links."""
    if not isinstance(data, dict) or failure(data):
        return []
    result = data.get("result", data)
    content = result.get("content") if isinstance(result, dict) else None
    if not isinstance(content, list):
        return []
    return [block["text"] for block in content if isinstance(block, dict)
            and block.get("type") == "text" and isinstance(block.get("text"), str)]


def _event_reply(response, limit):
    """Read one JSON-RPC response without waiting for a server to close its event stream."""
    deadline = time.monotonic() + TIMEOUT
    data = []
    while limit:
        if time.monotonic() >= deadline:
            raise TimeoutError
        line = response.readline(limit + 1)
        if not line or len(line) > limit:
            raise ValueError
        limit -= len(line)
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            data.append(line[5:].lstrip(b" "))
        if line or not data:
            continue
        raw = b"\n".join(data)
        data.clear()
        if not raw.strip():
            continue
        event = json.loads(raw.decode("utf-8"))
        if isinstance(event, dict) and "id" not in event and "method" in event:
            continue  # Server notification, e.g. a progress update.
        return event
    raise ValueError


class Reader:
    LOCAL_NOTE = "仅检查 Python 标准库的 HTTPS 支持，未验证网络连接、服务状态或匿名额度"

    def __init__(self, url, tools, headers=None, *, protocol=PROTOCOL, max_bytes=MAX_BYTES):
        endpoint = urlsplit(url)
        if (endpoint.scheme != "https" or not re.fullmatch(r"[a-zA-Z0-9.-]+", endpoint.netloc)
                or endpoint.query or endpoint.fragment or not endpoint.path.startswith("/")):
            raise ValueError("MCP 必须使用固定的匿名 HTTPS 地址")
        self.host, self.path = endpoint.netloc, endpoint.path
        self.tools = frozenset(tools)
        self.protocol, self.max_bytes = protocol, max_bytes
        self.headers = dict(headers or {})
        for key, value in self.headers.items():
            if (key.lower() not in ("x-anysearch-client", "user-agent")
                    or not re.fullmatch(r"[ -~]{1,256}", value)):
                raise ValueError("只接受匿名客户端标识")

    @staticmethod
    def available():
        return hasattr(http.client, "HTTPSConnection")

    def _post(self, conn, headers, message):
        body = json.dumps({"jsonrpc": "2.0", **message}, allow_nan=False).encode()
        if conn.sock is None:
            try:
                conn.connect()
            except ssl.SSLEOFError:
                # Retry the TLS handshake once, before any HTTP request has been sent.
                conn.close()
                conn.connect()
        conn.request("POST", self.path, body=body, headers=dict(headers))
        response = conn.getresponse()
        if response.status not in (200, 202, 204):
            return {"error": HTTP_ERRORS.get(response.status, "TOOL_ERROR")}
        mime = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
        if "id" in message and mime == "text/event-stream":
            reply = _event_reply(response, self.max_bytes)
            if not response.isclosed():
                conn.close()  # Unconsumed events cannot be reused by the following request.
        else:
            raw = response.read(self.max_bytes + 1)
            if len(raw) > self.max_bytes:
                raise ValueError
            if "id" not in message:
                if raw.strip():
                    raise ValueError
                return {}
            reply = json.loads(raw.decode("utf-8"))
        if (not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0"
                or type(reply.get("id")) is not int or reply["id"] != message["id"]):
            raise ValueError
        reason = failure(reply)
        if reason:
            return {"error": reason}
        result = reply.get("result")
        if not isinstance(result, dict):
            raise ValueError
        if message["method"] == "initialize":
            session = response.getheader("Mcp-Session-Id")
            if session is not None:
                if not re.fullmatch(r"[!-~]{1,1024}", session):
                    raise ValueError
                headers["Mcp-Session-Id"] = session
        return result

    def fetch_call(self, tool, arguments):
        """Perform exactly one adapter-generated read, with a fresh per-call session."""
        if not isinstance(tool, str) or tool not in self.tools or not isinstance(arguments, dict):
            raise ValueError("只允许已登记的 MCP 只读查询")
        if not self.available():
            return {"error": "TOOL_UNAVAILABLE"}
        headers = {**self.headers, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": self.protocol}
        conn = http.client.HTTPSConnection(self.host, timeout=TIMEOUT)
        try:
            init = self._post(conn, headers, {"id": 1, "method": "initialize", "params": {
                "protocolVersion": self.protocol, "capabilities": {},
                "clientInfo": {"name": "PersonalAgent", "version": "1.0"}}})
            if "error" in init:
                return init
            if init.get("protocolVersion") != self.protocol:
                return {"error": "TOOL_UNAVAILABLE"}
            notice = self._post(conn, headers, {"method": "notifications/initialized"})
            if "error" in notice:
                return notice
            return self._post(conn, headers, {"id": 2, "method": "tools/call",
                                             "params": {"name": tool, "arguments": arguments}})
        except (TimeoutError, socket.timeout):
            return {"error": "TIMEOUT"}
        except (http.client.HTTPException, OSError, ValueError, TypeError, RecursionError):
            return {"error": "TOOL_ERROR"}
        finally:
            conn.close()
