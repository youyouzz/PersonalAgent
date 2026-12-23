"""One bounded, read-only MCP exchange with Trip.com's hosted JSON endpoint."""

import http.client
import json
import re
import socket

from .queries import TOOLS

PROTOCOL = "2025-03-26"
MAX_BYTES = 4_000_000
LOCAL_NOTE = "仅检查 Python 标准库的 HTTPS 支持，未验证 Trip.com 网络连接或服务状态"
HTTP_ERRORS = {400: "BAD_INPUT", 401: "NEED_LOGIN", 403: "ACCESS_RESTRICTED",
               408: "TIMEOUT", 429: "RATE_LIMITED", 504: "TIMEOUT"}


def available():
    return hasattr(http.client, "HTTPSConnection")


def failure(data):
    """Recognize explicit RPC and MCP tool errors without returning their text."""
    if not isinstance(data, dict):
        return None
    if not data.get("error") and isinstance(data.get("result"), dict):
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
                            (r"captcha|验证码", "CAPTCHA"),
                            (r"unauthorized|auth.required|need.login", "NEED_LOGIN"),
                            (r"forbidden|access.denied|access.restricted", "ACCESS_RESTRICTED"),
                            (r"time.?out|timed out", "TIMEOUT"),
                            (r"invalid.params|invalid.argument|bad.input", "BAD_INPUT")):
        if re.search(pattern, detail, re.I):
            return reason
    return "BAD_INPUT" if code == "-32602" else "TOOL_ERROR"


def _post(conn, headers, message):
    body = json.dumps({"jsonrpc": "2.0", **message}, allow_nan=False).encode()
    conn.request("POST", "/mcp", body=body, headers=dict(headers))
    response = conn.getresponse()
    if response.status not in (200, 202, 204):
        return {"error": HTTP_ERRORS.get(response.status, "TOOL_ERROR")}
    raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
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


def fetch_call(tool, arguments):
    """Only called with the tool and arguments constructed by queries.routes."""
    if tool not in TOOLS.values() or not isinstance(arguments, dict):
        raise ValueError("只允许已登记的 Trip.com 只读查询")
    if not available():
        return {"error": "TOOL_UNAVAILABLE"}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": PROTOCOL}
    conn = http.client.HTTPSConnection("ext-agent-api.trip.com", timeout=20)
    try:
        init = _post(conn, headers, {"id": 1, "method": "initialize", "params": {
            "protocolVersion": PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "PersonalAgent", "version": "1.0"}}})
        if "error" in init:
            return init
        if init.get("protocolVersion") != PROTOCOL:
            return {"error": "TOOL_UNAVAILABLE"}
        notice = _post(conn, headers, {"method": "notifications/initialized"})
        if "error" in notice:
            return notice
        return _post(conn, headers, {"id": 2, "method": "tools/call",
                                     "params": {"name": tool, "arguments": arguments}})
    except (TimeoutError, socket.timeout):
        return {"error": "TIMEOUT"}
    except (http.client.HTTPException, OSError, ValueError, TypeError, RecursionError):
        return {"error": "TOOL_ERROR"}
    finally:
        conn.close()
