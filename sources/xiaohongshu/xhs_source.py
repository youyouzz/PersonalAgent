"""Xiaohongshu source layer: note IDs, read-only tool routes and source-result/1 receipts.

Python 3.9 standard library only. Nothing here opens a connection or runs a tool. The host
executes the commands that `route` prints, then passes the output back for checking.
Receipts say what was read and how. They carry no rental fields. Tool routes, the read-only
allowlist and OpenCLI conversion live in xhs_tools.py next to this file.
"""

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

SCHEMA = "source-result/1"
SOURCE = "xiaohongshu"
KEY_PREFIX = "xiaohongshu:note:"
CHINA = timezone(timedelta(hours=8))
EARLIEST = date(2013, 1, 1)
CLOCK_SKEW = timedelta(minutes=10)
MAX_EXCERPT = 140
MAX_QUERY = 60
MAX_ATTEMPTS = 4
MAX_ITEMS = {"search": 50, "read": 20}
DEFAULT_LIMIT, MAX_COMMENT_LIMIT = 20, 50
MAX_INPUT = 1_000_000

ACTIONS = ("search", "read")
WRITE_ACTIONS = frozenset((
    "comment", "reply", "like", "unlike", "favorite", "collect", "follow", "unfollow", "publish",
    "post", "delete", "message", "send", "share", "upload", "edit", "download", "login"))
VIAS = ("host.browser", "host.vision", "manual", "opencli", "mcp", "agent-reach")
# Paths in one group share a failure: Agent Reach drives OpenCLI, vision reads the host page.
GROUP = {"host.browser": "host", "host.vision": "host", "manual": "manual",
         "opencli": "opencli", "agent-reach": "opencli", "mcp": "mcp"}
STATUSES = ("ok", "partial", "empty", "blocked", "failed", "not_attempted")
RESULTS = ("ok", "partial", "empty", "blocked", "failed")
PARTS = {"search": ("results",), "read": ("body", "author_replies", "images", "share_link")}
SCOPES = {"search": {"card": "results"},
          "read": {"body": "body", "author_reply": "author_replies", "image": "images"}}
SORTS = ("latest", "comprehensive")

BLOCK = frozenset(("NEED_LOGIN", "CAPTCHA", "RATE_LIMITED", "ACCESS_RESTRICTED"))
FALLBACK = frozenset(("TIMEOUT", "TOOL_ERROR", "TOOL_UNAVAILABLE", "NO_CONTENT", "BUSY"))
FINAL = frozenset(("NOT_FOUND", "BAD_INPUT", "POLICY_DENIED"))
NOT_RUN = frozenset(("NO_ROUTE", "SKIPPED", "SOURCE_STOPPED", "POLICY_DENIED"))
CODES = BLOCK | FALLBACK | FINAL | NOT_RUN

TOP_KEYS = ("schema", "source", "action", "input", "via", "status", "attempts", "items",
            "missing", "error", "coverage")
OPTIONAL_KEYS = ("input", "coverage")
# A read receipt counts excerpts, never a whole note or thread, so its window stays unknown.
# A search may stop at the requested limit, or the host may state that it cut the list short.
STOP_REASONS = {"search": ("unknown", "user_limit", "host_cutoff"), "read": ("unknown",)}
ITEM_KEYS = ("key", "observed_at", "source_time", "scope", "excerpt")
SENSITIVE_KEY = re.compile(
    r"(?i)author|nick|user|uid|profile|avatar|url|link|href|token|cookie|session|phone|mobile|"
    r"tel|wechat|weixin|contact|addr|ip|location|geo|raw|html|screenshot|base64|passw|image_data")

_NOTE_PATH = re.compile(
    r"/(?:explore|search_result|discovery/item|user/profile/[0-9a-fA-F]{24})/([0-9a-fA-F]{24})/?")
_KEY = re.compile(re.escape(KEY_PREFIX) + r"[0-9a-f]{24}")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3}|\.\d{6})?(?:Z|[+-]\d{2}:\d{2})")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TOKEN = re.compile(r"[A-Za-z0-9_\-+/=%]{8,512}")
# Phone, ID and account numbers. Price ranges such as 6000-6500 stay readable.
_DIGIT_RUN = re.compile(r"\d{8,}|1\d{2}[ \-.]?\d{4}[ \-.]?\d{4}|\d{3,4}[ \-]\d{7,8}")
_CONTROL = re.compile("[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2028\u2029\u2060-\u2064\ufeff]")
_SENSITIVE_TEXT = (
    (re.compile(r"(?i)https?:|\bwww\.|xhslink|\.(?:com|cn|net)(?![A-Za-z])"), "链接"),
    (re.compile(r"(?i)xsec|token|cookie|session|passw|密码\s*[:：是为]\s*\w"), "令牌或凭据"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}"), "邮箱"),
    (re.compile(r"@\S"), "账号提及"),
    (re.compile(r"(?i)(?:微信|v信|vx|wx|weixin|wechat|威信|薇信|qq|扣扣|电话|手机|tel|phone)"
                r"\s*号?\s*[:：]?\s*[A-Za-z0-9_-]{5,}"), "联系方式"),
    (re.compile(r"(?:\d+|[A-Za-z])\s*(?:栋|座|幢|号楼|单元)\s*-?\s*\d{3,4}|\d{3,4}\s*(?:室|号房)"
                r"|\d+-\d+-\d{3,4}"), "门牌号"),
    (_CONTROL, "控制或隐藏字符"),
    (_DIGIT_RUN, "长串号码"),
)
_REDACT = (
    re.compile(r"(?i)(?:https?://|www\.)[\x21-\x7e]+"
               r"|[\x21-\x7e]*(?:xhslink|\.com|\.cn|\.net)(?![A-Za-z])[\x21-\x7e]*"),
    re.compile(r"(?i)[\x21-\x7e]*(?:xsec|token|cookie|session|passw)[\x21-\x7e]*"
               r"|密码\s*[:：是为]\s*\S+"),
    re.compile(r"@\S+"),
) + tuple(pattern for pattern, _ in _SENSITIVE_TEXT[2:-2]) + (_DIGIT_RUN,)


# ── identifiers and text ──────────────────────────────────────────────────────

def note_id(url):
    """Return the 24-hex lowercase note ID of an opened note's path or xiaohongshu.com URL."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise ValueError("笔记链接须为非空字符串")
    if not re.fullmatch(r"[\x21-\x7e]+", url) or "\\" in url:
        raise ValueError("笔记链接含空白、反斜杠或非 ASCII 字符")
    parts = urlsplit(url)
    if url.startswith("/"):
        if url.startswith("//") or parts.scheme or parts.netloc:
            raise ValueError("只接受小红书站内笔记路径")
    elif not (parts.scheme == "https" and parts.netloc.lower() in
              ("www.xiaohongshu.com", "xiaohongshu.com")):
        if (parts.hostname or "").endswith("xhslink.com"):
            raise ValueError("短链需先在浏览器打开，再用跳转后的完整笔记地址")
        raise ValueError("只接受小红书站内笔记路径或 https 链接，不能带账号或端口")
    match = _NOTE_PATH.fullmatch(parts.path)
    if not match:
        raise ValueError("需要打开笔记后的完整路径，不能用搜索页、主页或短链代替")
    return match[1].lower()


def note_key(value):
    """Accept a note link, path or `xiaohongshu:note:<id>` key and return the key."""
    if isinstance(value, str) and value.startswith(KEY_PREFIX):
        if not _KEY.fullmatch(value):
            raise ValueError("key 须为 xiaohongshu:note: 加 24 位小写十六进制")
        return value
    return KEY_PREFIX + note_id(value)


def signed_url(url):
    """Rebuild a note link that keeps only xsec_token and xsec_source, or None if unsigned."""
    note_id(url)
    parts = urlsplit(url)
    if url.startswith("/"):
        return None
    kept = {}
    for pair in filter(None, parts.query.split("&")):
        name, _, value = pair.partition("=")
        if name in ("xsec_token", "xsec_source"):
            if name in kept:
                raise ValueError("链接含重复的 " + name)
            kept[name] = value
    token = kept.get("xsec_token")
    if not token:
        return None
    if not _TOKEN.fullmatch(token) or not re.fullmatch(r"[a-z_]{0,32}", kept.get("xsec_source", "")):
        raise ValueError("xsec 参数格式异常")
    path = parts.path.rstrip("/")
    query = "xsec_token=" + token
    if kept.get("xsec_source"):
        query += "&xsec_source=" + kept["xsec_source"]
    return "https://www.xiaohongshu.com" + path + "?" + query


def sensitive_reason(text):
    """Name the first kind of personal or transport detail found in text, else None."""
    for pattern, label in _SENSITIVE_TEXT:
        if pattern.search(text):
            return label
    return None


def redact(text, limit=MAX_EXCERPT):
    """Collapse whitespace, mask personal details and clip. For tool output, not for receipts."""
    text = re.sub(r"\s+", " ", _CONTROL.sub(" ", str(text))).strip()
    for pattern in _REDACT:
        text = pattern.sub("＊", text)
    return text[:limit].strip()


def _excerpt(value, where="excerpt"):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(where + " 须为非空字符串")
    if value != value.strip():
        raise ValueError(where + " 首尾不能有空白")
    if len(value) > MAX_EXCERPT:
        raise ValueError(f"{where} 超过 {MAX_EXCERPT} 字，只摘必要短句")
    reason = sensitive_reason(value)
    if reason:
        raise ValueError(f"{where} 含{reason}，请先脱敏")
    return value


def _query(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("query 须为首尾无空白的非空字符串")
    if len(value) > MAX_QUERY or value.startswith("-"):
        raise ValueError(f"query 不超过 {MAX_QUERY} 字且不能以 - 开头")
    reason = sensitive_reason(value)
    if reason:
        raise ValueError(f"query 含{reason}")
    return value


# ── time ──────────────────────────────────────────────────────────────────────

def parse_time(value, where="observed_at"):
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ValueError(where + " 须为带时区的 ISO 时间，例如 2026-12-18T10:00:00+08:00")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        raise ValueError(where + " 时间或时区不存在") from None


def parse_day(value, where="source_time"):
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise ValueError(where + " 须为 YYYY-MM-DD 或 null")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(where + " 日期不存在") from None


def _now(now):
    if now is None:
        return datetime.now(CHINA)
    if now.tzinfo is None:
        raise ValueError("now 须带时区")
    return now


def page_date(text, observed_at):
    """Turn a date shown on a note or comment into YYYY-MM-DD, or None when unclear."""
    if not isinstance(text, str):
        return None
    base = parse_time(observed_at).astimezone(CHINA)
    text = re.sub(r"^\s*(?:编辑于|发布于)\s*", "", text.strip())
    found = None
    try:
        if _TIME.match(text):
            found = parse_time(_TIME.match(text)[0], "date").astimezone(CHINA).date()
        elif re.match(r"\d{4}-\d{1,2}-\d{1,2}(?!\d)", text):
            found = date(*map(int, re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", text).groups()))
        elif re.match(r"\d{1,2}-\d{1,2}(?!\d)", text):
            month, day = map(int, re.match(r"(\d{1,2})-(\d{1,2})", text).groups())
            found = date(base.year, month, day)
            if found > base.date():
                found = date(base.year - 1, month, day)
        else:
            ago = re.match(r"(\d+)\s*(天|小时|分钟|秒)前|(昨天|前天|今天|刚刚)", text)
            if ago and ago[3]:
                found = base.date() - timedelta(days={"昨天": 1, "前天": 2}.get(ago[3], 0))
            elif ago:
                unit = {"天": "days", "小时": "hours", "分钟": "minutes", "秒": "seconds"}[ago[2]]
                found = (base - timedelta(**{unit: int(ago[1])})).date()
    except (ValueError, OverflowError):
        return None
    if found is None or not EARLIEST <= found <= base.date():
        return None
    return found.isoformat()


# ── receipts ──────────────────────────────────────────────────────────────────

def _fields(obj, allowed, required, where):
    if not isinstance(obj, dict):
        raise ValueError(where + " 须为 JSON 对象")
    extra = sorted(map(str, set(obj) - set(allowed)))
    if extra:
        sensitive = [str(k) for k in extra if SENSITIVE_KEY.search(str(k))]
        if sensitive:
            raise ValueError(f"{where} 不得包含敏感字段 {', '.join(sensitive)}")
        raise ValueError(f"{where} 有未知字段 {', '.join(extra)}")
    absent = [k for k in required if k not in obj]
    if absent:
        raise ValueError(f"{where} 缺少字段 {', '.join(absent)}")


def _action(value):
    if value in ACTIONS:
        return value
    if isinstance(value, str) and (value.lower() in WRITE_ACTIONS or "-" in value and
                                   value.lower().split("-")[0] in WRITE_ACTIONS):
        raise ValueError(f"写操作 {value} 不在允许范围，只开放 search 和 read")
    raise ValueError("action 只能是 search 或 read")


def _string_list(value, allowed, where, empty=True):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(where + " 须为字符串数组")
    if len(set(value)) != len(value):
        raise ValueError(where + " 不能重复")
    unknown = [v for v in value if v not in allowed]
    if unknown:
        raise ValueError(f"{where} 不认识 {', '.join(unknown)}")
    if not empty and not value:
        raise ValueError(where + " 不能为空")
    return list(value)


def _code(value, where="code"):
    if not isinstance(value, str) or value not in CODES:
        raise ValueError(f"{where} 须为已知错误码，例如 NEED_LOGIN、TIMEOUT")
    return value


def _attempt(raw):
    _fields(raw, ("via", "result", "code"), ("via", "result"), "attempts 条目")
    if raw["via"] not in VIAS:
        raise ValueError("attempts.via 不在允许的访问路径中")
    if raw["result"] not in RESULTS:
        raise ValueError("attempts.result 须为 " + "/".join(RESULTS))
    row = {"via": raw["via"], "result": raw["result"]}
    code = raw.get("code")
    if row["result"] in ("blocked", "failed"):
        code = _code(code, "失败或受阻的 attempts.code")
        if (code in BLOCK) != (row["result"] == "blocked") or code in NOT_RUN - FINAL:
            raise ValueError(f"attempts 结果 {row['result']} 与错误码 {code} 不符")
    elif code is not None:
        if row["result"] != "partial" or _code(code) not in BLOCK | FALLBACK:
            raise ValueError("只有失败、受阻或中途中断的部分结果可以带 code")
    if code is not None:
        row["code"] = code
    return row


def _check_attempts(attempts, action):
    if len(attempts) > MAX_ATTEMPTS:
        raise ValueError(f"单个动作最多记录 {MAX_ATTEMPTS} 次尝试")
    replaced, failed_groups = 0, set()
    for i, attempt in enumerate(attempts):
        code, last = attempt.get("code"), i == len(attempts) - 1
        if GROUP[attempt["via"]] in failed_groups:
            raise ValueError("失败过的路径或共用底层工具的路径不能在本动作中再用")
        if i and "code" in attempts[i - 1]:
            replaced += 1
            if replaced > 1:
                raise ValueError("临时故障后最多只能换一次路径")
        if code:
            failed_groups.add(GROUP[attempt["via"]])
        if not last and (code in BLOCK or code in FINAL):
            raise ValueError("登录、验证、限流或不可恢复错误之后不能继续尝试")
        if not last and attempt["result"] == "empty":
            raise ValueError("确认零结果后不应再尝试其他路径")
        if attempt["result"] == "empty" and action != "search":
            raise ValueError("只有 search 可以确认零结果")


def _item(raw, action, now):
    _fields(raw, ITEM_KEYS, ITEM_KEYS, "items 条目")
    key = raw["key"]
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError("key 须为 xiaohongshu:note: 加 24 位小写十六进制")
    if not isinstance(raw["scope"], str) or raw["scope"] not in SCOPES[action]:
        raise ValueError(f"{action} 的 scope 只能是 {'/'.join(SCOPES[action])}")
    seen = parse_time(raw["observed_at"])
    if seen > now + CLOCK_SKEW or seen.date() < EARLIEST:
        raise ValueError("observed_at 晚于当前时间或早于平台出现，检查时区")
    if raw["source_time"] is not None:
        day = parse_day(raw["source_time"])
        if not EARLIEST <= day <= seen.astimezone(CHINA).date() + timedelta(days=1):
            raise ValueError("source_time 不能晚于观察时间")
    _excerpt(raw["excerpt"])
    return {k: raw[k] for k in ITEM_KEYS}


def _input(raw, action, items):
    keys = {item["key"] for item in items}
    if action == "read":
        if raw is None:
            if len(keys) != 1:
                raise ValueError("read 回执须带 input.key，或至少有一条摘录")
            raw = {"key": keys.pop()}
        _fields(raw, ("key",), ("key",), "input")
        if not isinstance(raw["key"], str) or not _KEY.fullmatch(raw["key"]):
            raise ValueError("input.key 须为 xiaohongshu:note: 加 24 位小写十六进制")
        if keys - {raw["key"]}:
            raise ValueError("一次 read 只对应一篇笔记")
        return {"key": raw["key"]}
    if raw is None:
        raise ValueError("search 回执须带 input.query")
    _fields(raw, ("query", "sort", "limit"), ("query",), "input")
    sort, limit = raw.get("sort"), raw.get("limit")
    if sort is not None and sort not in SORTS:
        raise ValueError("input.sort 只能是 latest 或 comprehensive")
    if limit is not None and (type(limit) is not int or not 1 <= limit <= MAX_ITEMS["search"]):
        raise ValueError(f"input.limit 须为 1 到 {MAX_ITEMS['search']} 的整数")
    return {"query": _query(raw["query"]), "sort": sort, "limit": limit}


def validate_result(data, *, now=None):
    """Check a source-result/1 receipt strictly and return its canonical form.

    Valid key, scope, source_time, observed_at and excerpt values come back unchanged.
    Raises ValueError for unknown or sensitive fields, write actions, timestamps without a
    zone, impossible retry chains and statuses that contradict items, missing or error.
    `coverage` is optional so older receipts still pass. When present it must agree with
    the checked receipt and may not claim more than Xiaohongshu material can show.
    """
    now = _now(now)
    _fields(data, TOP_KEYS, [k for k in TOP_KEYS if k not in OPTIONAL_KEYS], "回执")
    if data["schema"] != SCHEMA or data["source"] != SOURCE:
        raise ValueError(f"只接受 {SCHEMA} 的 {SOURCE} 回执")
    action = _action(data["action"])
    status = data["status"]
    if status not in STATUSES:
        raise ValueError("status 须为 " + "/".join(STATUSES))
    if not isinstance(data["attempts"], list) or not isinstance(data["items"], list):
        raise ValueError("attempts 和 items 须为数组")
    attempts = [_attempt(a) for a in data["attempts"]]
    _check_attempts(attempts, action)
    items = [_item(i, action, now) for i in data["items"]]
    if len(items) > MAX_ITEMS[action]:
        raise ValueError(f"{action} 回执最多 {MAX_ITEMS[action]} 条摘录")
    if len({tuple(i.values()) for i in items}) != len(items):
        raise ValueError("items 有完全重复的条目")
    if action == "search" and len({i["key"] for i in items}) != len(items):
        raise ValueError("search 中同一笔记只应出现一次")
    inputs = _input(data.get("input"), action, items)
    via = _string_list(data["via"], VIAS, "via")
    used = {a["via"] for a in attempts}
    if set(via) != used | ({"opencli"} if "agent-reach" in used else set()):
        raise ValueError("via 须列出全部尝试过的路径，经 Agent Reach 时还要注明 opencli")
    missing = _string_list(data["missing"], PARTS[action], "missing")
    error = data["error"]
    if error is not None:
        _fields(error, ("code",), ("code",), "error")
        error = {"code": _code(error["code"], "error.code")}
    if any(i["scope"] == "image" for i in items) and not used & {"host.vision", "manual"}:
        raise ValueError("图片内容只能来自视觉读取或用户提供的材料")

    code = error and error["code"]
    if status == "not_attempted":
        if attempts or via or items or code not in NOT_RUN or not missing:
            raise ValueError("not_attempted 不能有尝试和摘录，须带未执行原因并列出缺项")
    else:
        if not attempts:
            raise ValueError("除 not_attempted 外须记录至少一次尝试")
        if code != attempts[-1].get("code"):
            raise ValueError("error 须与最后一次尝试的 code 一致")
        rules = {
            "ok": items and not missing and not code,
            "partial": (items and (missing or code)) or (not items and missing and not code),
            "empty": (not items and not missing and not code and attempts[-1]["result"] ==
                      ("empty" if action == "search" else "ok")),
            "blocked": not items and code in BLOCK and missing,
            "failed": not items and code in FALLBACK | FINAL and missing,
        }
        if not rules[status]:
            raise ValueError(f"status {status} 与摘录、缺项或错误不符")
    if any(a["result"] == "empty" for a in attempts) and status != "empty":
        raise ValueError("确认零结果的尝试只能出现在 empty 回执中")
    result = {"schema": SCHEMA, "source": SOURCE, "action": action, "input": inputs,
              "via": via, "status": status, "attempts": attempts, "items": items,
              "missing": [p for p in PARTS[action] if p in missing], "error": error}
    if "coverage" in data:
        result["coverage"] = _coverage(result, data["coverage"])
    return result


def _coverage(result, raw):
    """Check an optional coverage object against the canonical receipt it describes."""
    from core.coverage import validate_coverage
    validate_coverage(dict(result, coverage=raw))
    reason = raw["stop_reason"]
    if result["status"] in ("ok", "partial"):
        if reason not in STOP_REASONS[result["action"]]:
            raise ValueError(f"小红书 {result['action']} 的读取停止原因不能是 {reason}，"
                             "摘录和页面自称到底都不能证明读完")
    return {k: raw[k] for k in ("returned", "stop_reason", "limit") if k in raw}


def _stop(result):
    """Pick stop_reason and limit from checked fields only. Upstream end markers are ignored."""
    limit = result["input"].get("limit") if result["action"] == "search" else None
    if limit is not None and len(result["items"]) > limit:
        limit = None
    reason = None
    if result["status"] in ("ok", "partial") and limit is not None and \
            result["error"] is None and len(result["items"]) == limit:
        reason = "user_limit"
    return reason, limit


def normalize(material, *, now=None):
    """Build a validated receipt from host material: attempts with the parts and excerpts read.

    Links are used only to derive note keys and are dropped. Status, via, missing, error
    and coverage are derived, so the host cannot report a block as zero results or a short
    list as finished. A search that holds exactly its requested limit stops at `user_limit`.
    A host may report a truncated search. Every read keeps `unknown`.
    """
    now = _now(now)
    _fields(material, ("action", "url", "key", "query", "sort", "limit", "observed_at", "need",
                       "attempts", "error", "truncated"), ("action", "attempts"), "材料")
    action = _action(material["action"])
    if "truncated" in material and (action != "search" or type(material["truncated"]) is not bool):
        raise ValueError("truncated 仅用于搜索，须为布尔值")
    seen = material.get("observed_at") or now.replace(microsecond=0).isoformat()
    parse_time(seen)
    if action == "read":
        if ("url" in material) == ("key" in material) or "query" in material:
            raise ValueError("read 材料须且只能给 url 或 key 其中之一")
        inputs = {"key": note_key(material.get("url") or material.get("key"))}
    else:
        if "url" in material or "key" in material:
            raise ValueError("search 材料用 query，笔记链接放在每条结果里")
        inputs = {k: material[k] for k in ("query", "sort", "limit") if k in material}
    need = material.get("need", list(PARTS[action]))
    need = _string_list(need, PARTS[action], "need", empty=False)
    if not isinstance(material["attempts"], list):
        raise ValueError("attempts 须为数组")
    attempts, items, covered = [], [], set()
    for raw in material["attempts"]:
        _fields(raw, ("via", "result", "code", "parts", "items"), ("via", "result"),
                "材料 attempts 条目")
        attempt = _attempt({k: v for k, v in raw.items() if k in ("via", "result", "code")})
        parts = _string_list(raw.get("parts", ["results"] if attempt["result"] == "empty" else []),
                             PARTS[action], "parts")
        if attempt["via"] in ("opencli", "agent-reach") and "author_replies" in parts:
            raise ValueError("OpenCLI 评论样本不能证明读完了 author_replies，保留摘录并标 partial")
        found = raw.get("items", [])
        if not isinstance(found, list):
            raise ValueError("材料 attempts.items 须为数组")
        if attempt["result"] in ("blocked", "failed", "empty") and found:
            raise ValueError("失败、受阻或零结果的尝试不能带摘录")
        if attempt["result"] in ("blocked", "failed") and parts:
            raise ValueError("失败或受阻的尝试不能声称读完某部分")
        if attempt["result"] == "ok" and not parts:
            raise ValueError("ok 尝试须在 parts 中写明读完了哪些部分")
        for entry in found:
            _fields(entry, ("scope", "excerpt", "source_time", "observed_at", "url", "key"),
                    ("excerpt",), "材料 items 条目")
            scope = entry.get("scope", "card" if action == "search" else None)
            if action == "search":
                if ("url" in entry) == ("key" in entry):
                    raise ValueError("search 结果须且只能给 url 或 key 其中之一")
                key = note_key(entry.get("url") or entry.get("key"))
            elif "url" in entry or "key" in entry:
                raise ValueError("read 摘录的笔记由材料顶层 url 决定")
            else:
                key = inputs["key"]
            if not isinstance(scope, str) or scope not in SCOPES[action]:
                raise ValueError(f"{action} 的 scope 只能是 {'/'.join(SCOPES[action])}")
            if SCOPES[action][scope] not in parts and attempt["result"] != "partial":
                raise ValueError(f"{scope} 摘录对应的部分未列入该尝试的 parts")
            item = {"key": key, "observed_at": entry.get("observed_at", seen),
                    "source_time": entry.get("source_time"), "scope": scope,
                    "excerpt": entry["excerpt"]}
            same = [i for i in items if i["key"] == key] if action == "search" else \
                [i for i in items if i == item]
            if not same:
                items.append(item)
        covered.update(parts)
        attempts.append(attempt)
    if action == "read" and "body" in covered and not any(i["scope"] == "body" for i in items):
        raise ValueError("读到正文须至少摘录一条 body")
    if material.get("truncated"):
        covered.discard("results")
    missing = [p for p in PARTS[action] if p in need and p not in covered]
    if attempts:
        if "error" in material:
            raise ValueError("有尝试时 error 由最后一次尝试的 code 决定")
        code = attempts[-1].get("code")
        error = {"code": code} if code else None
        if items:
            status = "partial" if missing or code else "ok"
        elif code:
            status = "blocked" if code in BLOCK else "failed"
        elif missing:
            status = "partial"
        elif action == "read" or attempts[-1]["result"] == "empty":
            status = "empty"
        else:
            raise ValueError("搜索读完却没有结果时，用 result=empty 表示确认零条")
    else:
        if not isinstance(material.get("error"), dict):
            raise ValueError("未执行须在 error.code 说明原因，例如 NO_ROUTE、SOURCE_STOPPED")
        error, status = material["error"], "not_attempted"
    via = []
    for attempt in attempts:
        for name in (attempt["via"], "opencli") if attempt["via"] == "agent-reach" else \
                (attempt["via"],):
            if name not in via:
                via.append(name)
    result = validate_result({
        "schema": SCHEMA, "source": SOURCE, "action": action, "input": inputs, "via": via,
        "status": status, "attempts": attempts, "items": items, "missing": missing,
        "error": error}, now=now)
    from core.coverage import make_coverage
    reason, limit = _stop(result)
    if material.get("truncated"):
        if not items or error:
            raise ValueError("只有读到搜索结果后才能标为宿主截断")
        reason = "host_cutoff"
    result["coverage"] = _coverage(result, make_coverage(result, reason=reason, limit=limit))
    return result


# ── command line ──────────────────────────────────────────────────────────────

def _reject_constant(name):
    raise ValueError("JSON 不能包含 " + name)


def _unique_object(pairs):
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("JSON 对象有重复字段")
    return dict(pairs)


def load_json(text):
    """Parse JSON strictly: no duplicate keys, NaN or Infinity."""
    if len(text) > MAX_INPUT:
        raise ValueError("输入过大")
    return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)


def _stdin():
    text = sys.stdin.read(MAX_INPUT + 1)
    if not text.strip():
        raise ValueError("请从标准输入传入 JSON")
    return load_json(text)


def _list(value):
    return [v.strip() for v in value.split(",") if v.strip()]


def _tried(value):
    via, sep, code = value.rpartition(":")
    if not sep:
        raise argparse.ArgumentTypeError("用 路径:错误码，例如 opencli:TIMEOUT")
    return via, code


def main(argv=None):
    parser = argparse.ArgumentParser(prog="xhs_source.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    ident = commands.add_parser("id", help="从笔记链接取 24 位 ID 和稳定 key")
    ident.add_argument("url")
    commands.add_parser("validate", help="严格校验标准输入中的 source-result/1 回执")
    commands.add_parser("normalize", help="把宿主材料整理为校验过的回执")
    info = commands.add_parser("describe", help="查看参数、各路径可读部分和本机依赖")
    info.add_argument("--action", required=True, choices=ACTIONS)
    plan = commands.add_parser("route", help="按能力和已失败的路径给出只读调用")
    plan.add_argument("--action", required=True, choices=ACTIONS)
    plan.add_argument("--local", action="store_true", help="按读取部分排除本机确定缺少的工具和子命令")
    plan.add_argument("--have", required=True, type=_list,
                      help="当前可用路径，逗号分隔：" + ",".join(VIAS))
    plan.add_argument("--need", type=_list, help="需要读的部分，默认全部")
    plan.add_argument("--only", help="用户指定的唯一工具")
    plan.add_argument("--tried", type=_tried, action="append", default=[],
                      help="本动作已失败的 路径:错误码，可重复")
    plan.add_argument("--query")
    plan.add_argument("--sort", default="latest", choices=SORTS)
    plan.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    plan.add_argument("--url", help="笔记链接，带 xsec_token 时才可用结构化工具")
    plan.add_argument("--comment-limit", type=int, default=DEFAULT_LIMIT)
    commands.add_parser("check-call", help="检查一次工具调用是否在只读名单内")
    commands.add_parser("allowlist", help="列出各路径允许的只读操作")
    convert = commands.add_parser("opencli-attempt",
                                  help="把一次 OpenCLI 输出转换为材料中的一次尝试")
    convert.add_argument("opencli_command", choices=("search", "note", "comments"))
    convert.add_argument("--exit-code", type=int, required=True)
    convert.add_argument("--observed-at", help="默认当前北京时间")
    convert.add_argument("--excerpt", action="append", default=[],
                         help="note/comments 中与任务相关的原句，可重复")
    convert.add_argument("--author-id", help="仅本轮比对评论的作者 ID，不进入回执")
    convert.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="comments 调用时的 --limit")
    args = parser.parse_args(argv)
    try:
        if args.command == "id":
            ident = note_id(args.url)
            result = {"id": ident, "key": KEY_PREFIX + ident}
        elif args.command == "validate":
            result = validate_result(_stdin())
        elif args.command == "normalize":
            result = normalize(_stdin())
        elif args.command == "describe":
            from core.platforms import describe_action
            result = describe_action(SOURCE, args.action)
        else:
            from sources.xiaohongshu import xhs_tools as tools
            if args.command == "route":
                if (args.action == "search") != (args.query is not None) or \
                        (args.action == "read") != (args.url is not None):
                    raise ValueError("search 需要 --query，read 需要 --url")
                result = tools.route(
                    args.action, args.have, need=args.need, only=args.only, tried=args.tried,
                    query=args.query, sort=args.sort, limit=args.limit, url=args.url,
                    comment_limit=args.comment_limit, local=args.local)
            elif args.command == "check-call":
                result = {"allowed": tools.check_call(_stdin())}
            elif args.command == "allowlist":
                result = {k: list(v) for k, v in tools.ALLOWLIST.items()}
            else:
                seen = args.observed_at or datetime.now(CHINA).replace(microsecond=0).isoformat()
                result = tools.opencli_attempt(
                    args.opencli_command, sys.stdin.read(MAX_INPUT + 1), args.exit_code,
                    observed_at=seen, excerpts=args.excerpt, author_id=args.author_id,
                    limit=args.limit)
    except (TypeError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    main()
