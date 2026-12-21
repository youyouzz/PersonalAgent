"""Bounded read-only client for tencentmusic/qqmusic-skills. No browser cookies or redirects."""

import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .links import playlist_id

VERSION = "0.0.4"
PATHS = {"search": "/discover/search", "playlist": "/playlists/detail", "report": "/me/report",
         "daily": "/discover/daily-mix", "radio": "/discover/radio", "ai-playlists": "/discover/ai-playlists"}
TYPES = {"song": "0", "album": "1", "playlist": "2", "singer": "5"}
PERIODS = {"day": "d", "week": "w", "month": "m"}
MAX_PAGES = 100
MAX_BYTES = 4_000_000
MAX_SECONDS = 90
DELAY = 0.55
LOCAL_NOTE = "只检查环境变量或钥匙串启用标记，不读取钥匙串内容或验证账号"
KEY_NAME = "QQMUSIC_API_KEY"
KEYCHAIN_SERVICE = "com.personalagent.qqmusic"
_last_call = None


def available():
    # Planning stays offline and never prompts to unlock the user's Keychain.
    if KEY_NAME in os.environ:
        return bool(os.environ[KEY_NAME].strip())
    return sys.platform == "darwin" and (Path.home() / ".config/personal-agent/qqmusic-keychain").is_file()


def _credential():
    if KEY_NAME in os.environ:
        return os.environ[KEY_NAME].strip()
    if not available():
        return ""
    try:
        result = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", KEY_NAME, "-w"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        return result.stdout.decode("ascii").strip() if result.returncode == 0 else ""
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return ""


def _request(action, params, timeout, credential):
    payload = json.dumps({"params": params, "comm": {"skill_version": VERSION}}).encode()
    connection = http.client.HTTPSConnection("a.y.qq.com", timeout=timeout)
    try:
        connection.request("POST", PATHS[action], body=payload,
                           headers={"Content-Type": "application/json", "Authorization": "Bearer " + credential})
        reply = connection.getresponse()
        if reply.status != 200:
            code = {401: "NEED_LOGIN", 403: "ACCESS_RESTRICTED", 429: "RATE_LIMITED",
                    408: "TIMEOUT", 504: "TIMEOUT"}.get(reply.status, "TOOL_ERROR")
            return {"error": code}
        raw = reply.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return {"error": "TOOL_ERROR"}
        result = json.loads(raw.decode("utf-8"))
        return result if isinstance(result, dict) else {"error": "TOOL_ERROR"}
    except TimeoutError:
        return {"error": "TIMEOUT"}
    except (http.client.HTTPException, OSError, ValueError, RecursionError):
        return {"error": "TOOL_ERROR"}
    finally:
        connection.close()


def failure(data):
    if not isinstance(data, dict):
        return "TOOL_ERROR"
    err = data.get("error")
    if isinstance(err, dict):
        err = err.get("code", "TOOL_ERROR")
    if err:
        return err if isinstance(err, str) and err in {
            "NEED_LOGIN", "ACCESS_RESTRICTED", "CAPTCHA", "RATE_LIMITED", "QUOTA_EXCEEDED", "TIMEOUT",
            "TOOL_UNAVAILABLE", "TOOL_ERROR", "NOT_FOUND", "NO_CONTENT", "SOURCE_STOPPED", "NO_ROUTE",
            "SKIPPED", "POLICY_DENIED", "BAD_INPUT"} else "TOOL_ERROR"
    if data.get("ok") is False or any(data.get(k) not in (None, 0, "0") for k in ("ret", "sub_ret")):
        msg = str(data.get("msg", ""))[:500]
        if re.search(r"限流|频繁|频率|rate.limit|qps", msg, re.I):
            return "RATE_LIMITED"
        if re.search(r"登录|密钥|api.?key|token|auth", msg, re.I):
            return "NEED_LOGIN"
        if re.search(r"验证|verify|captcha", msg, re.I):
            return "CAPTCHA"
        if re.search(r"权限|受限|风控|forbidden|denied", msg, re.I):
            return "ACCESS_RESTRICTED"
        if str(data.get("sub_ret")) == "10006" and "vcheck" in msg.lower():
            return "ACCESS_RESTRICTED"
        return "TOOL_ERROR"
    return None


def rows_key(action, params):
    if action == "search":
        return params["kind"] + "s"
    return {"playlist": "trackList", "daily": "songlist", "radio": "songlist",
            "ai-playlists": "playlists"}[action]


def _call(action, body, deadline, credential):
    global _last_call
    if _last_call is not None:
        wait = DELAY - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"error": "TIMEOUT"}
    _last_call = time.monotonic()
    return _request(action, body, min(12, remaining), credential)


def fetch_request(action, params):
    """Only called with validated action parameters. Keep successful pages on interruption."""
    credential = _credential()
    if not credential:
        return {"error": "TOOL_UNAVAILABLE"}
    if not re.fullmatch(r"qmk-[!-~]{1,512}", credential):
        return {"error": "NEED_LOGIN"}
    deadline = time.monotonic() + MAX_SECONDS
    if action == "report":
        return _call(action, {"timeKey": PERIODS[params["period"]]}, deadline, credential)
    if action in ("daily", "radio", "ai-playlists"):
        return _call(action, {"reqType": "all"} if action == "ai-playlists" else {}, deadline, credential)
    if action == "playlist":
        body = {"dissId": int(playlist_id(params["target"]))}
    else:
        body = {"keyword": params["query"], "type": TYPES[params["kind"]]}
    pages, count, seen = [], 0, set()
    for page in range(MAX_PAGES):
        data = _call(action, {**body, "page": page}, deadline, credential)
        # Store the requested index independently of any page field returned by the service.
        if failure(data):
            if not pages:
                return data
            return {"pages": pages, "interruption": failure(data)}
        rows = data.get(rows_key(action, params))
        if not isinstance(rows, list):
            return {"pages": pages, "interruption": "TOOL_ERROR"} if pages else {"error": "TOOL_ERROR"}
        if action == "playlist" and str(data.get("dissId")) != str(body["dissId"]):
            return {"pages": pages, "interruption": "TOOL_ERROR"} if pages else {"error": "TOOL_ERROR"}
        key = "songMid" if action == "playlist" else {"playlist": "dissId"}.get(params["kind"], params["kind"] + "Mid")
        signature = tuple(str(row.get(key)) for row in rows if isinstance(row, dict))
        if signature in seen or (len(pages) and not rows and data.get("hasMore") is True):
            return {"pages": pages, "interruption": "TOOL_ERROR"}
        seen.add(signature)
        pages.append({"page": page, "data": data})
        count += len(rows)
        if data.get("hasMore") is not True or count >= params["limit"] or not rows:
            break
    return {"pages": pages}
