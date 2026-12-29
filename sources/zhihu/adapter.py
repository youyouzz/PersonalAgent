"""Zhihu content source: read-only routes and parsers for search, question answers and public pages.

Python 3.9 standard library, import only. Nothing here runs a tool or opens a connection. `routes`
lists the permitted calls in priority order. `parse` turns one successful response, or the material a
host browser read, into items. Commands follow the official zhihu-cli-skill 0.8.1 package (CLI 0.8.0
or later; its MCP reference was checked by Zhihu on 2026-07-16).
"""

import html
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from core import content
from core.coverage import DEFAULT_LIMIT
from sources.zhihu.cli import binary

BINARY_PATHS = {"zhihu-cli": binary}
WRAPPED_RESULTS = {"zhihu-mcp"}

ACTIONS = ("search", "answers", "read")
VIAS = {"search": ("zhihu-cli", "zhihu-mcp"),
        "answers": ("zhihu-cli", "host.browser"),
        "read": ("host.browser",)}
# Parsing also takes host material, such as results the user pasted, for every action.
READERS = {action: tuple(dict.fromkeys(vias + ("host.browser", "manual"))) for action, vias in VIAS.items()}
PARAMS = {"search": ("query", "limit"), "answers": ("target", "limit"), "read": ("target",)}
ERROR_CODES = {"20001": "NEED_LOGIN", "30001": "QUOTA_EXCEEDED",
               "30002": "QUOTA_EXCEEDED", "30003": "QUOTA_EXCEEDED"}
EXIT_CODES = {3: "NEED_LOGIN", 4: "QUOTA_EXCEEDED", 5: "TIMEOUT"}
MAX_LIMIT = {"search": 10, "answers": 50}
READABLE = ("question", "answer", "article", "pin")
# Static facts for core.describe. Quota names follow the official skill; a run must pass --allow-metered.
DESCRIBE = {
    "target": "知乎问题、回答、文章或想法链接。answers 需要问题链接或含问题编号的回答链接",
    "example": {"search": {"query": "租房 避坑"},
                "answers": {"target": "https://www.zhihu.com/question/100000001"},
                "read": {"target": "https://www.zhihu.com/question/100000001/answer/200000001"}},
    "parts": {"search": ("results",), "answers": ("answers", "paging")},
    "paths": {"zhihu-cli": {"login": "required", "account": "credential",
                            "quota": {"search": "zhihu_search", "answers": "question_discovery"}},
              "zhihu-mcp": {"login": "required", "account": "credential", "quota": "zhihu_search"}},
    "about": {"search": "结果只是摘要线索，不算读过原文",
              "answers": "回答摘要是服务给的 Summary，不是全文",
              "read": "只有原文页摘录的句子才算 body"},
}
CHINA = timezone(timedelta(hours=8))
EARLIEST = date(2010, 1, 1)

ANSWERS_STEP = (
    "打开公开问题页，只读页面已展示的回答：逐条记下回答链接（/question/<问题>/answer/<回答>）和一句预览。"
    "不展开需要登录的内容，遇到登录、验证或限流就停止并报告受阻。不点赞、评论、关注，不记作者。"
    '交回 {"items": [{"url", "excerpt"}], "truncated": 是否还有没读到的回答}')
READ_STEP = (
    "只读公开原文：确认地址栏仍是目标页，记下标题、页面显示的发布或编辑日期，摘录与任务相关的原文短句，"
    "每句不超过 140 字。折叠内容可点“阅读全文”展开。遇到登录墙、验证码或限流就停止并报告受阻，不登录、不互动。"
    '交回 {"url", "title", "date", "excerpts", "truncated"}，作者和 IP 属地不交回')

_DAY_TEXT = re.compile(r"(?:发布于|编辑于|发表于|更新于)?\s*(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?"
                       r"(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?\s*(?:([+-])(\d{2}):?(\d{2}))?)?")
_PAGES = (
    ("www.zhihu.com", re.compile(r"/question/([1-9]\d{0,19})/answer/([1-9]\d{0,19})"), "answer"),
    ("www.zhihu.com", re.compile(r"/question/([1-9]\d{0,19})"), "question"),
    ("www.zhihu.com", re.compile(r"/answer/([1-9]\d{0,19})"), "answer"),
    ("www.zhihu.com", re.compile(r"/pin/([1-9]\d{0,19})"), "pin"),
    ("www.zhihu.com", re.compile(r"/zvideo/([1-9]\d{0,19})"), "zvideo"),
    ("zhuanlan.zhihu.com", re.compile(r"/p/([1-9]\d{0,19})"), "article"),
)
_MCP_ITEM = re.compile(r"<search_item((?:\s+[\w:-]+\s*=\s*\"[^\"]*\")*)\s*>(.*?)</search_item>", re.S)
_MCP_ATTR = re.compile(r"([\w:-]+)\s*=\s*\"([^\"]*)\"")


# ── links, text and dates ─────────────────────────────────────────────────────

def content_url(value):
    """Return kind, id, question, canonical link and key of a public Zhihu page.

    Query strings and fragments, including utm tracking, are dropped. User pages, search pages
    and other hosts raise ValueError.
    """
    if not isinstance(value, str) or not 0 < len(value) <= 2048 or "\\" in value or \
            not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ValueError("知乎链接须为不含空白和反斜杠的 ASCII 字符串")
    parts = urlsplit(value)
    netloc = parts.netloc.lower()
    if parts.scheme != "https" or netloc not in ("www.zhihu.com", "zhihu.com", "zhuanlan.zhihu.com"):
        raise ValueError("只接受 https 的 zhihu.com 或 zhuanlan.zhihu.com 链接，不能带账号或端口")
    host = netloc if netloc == "zhuanlan.zhihu.com" else "www.zhihu.com"
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    for site, pattern, kind in _PAGES:
        match = pattern.fullmatch(path) if site == host else None
        if match:
            ident = match.groups()[-1]
            return {"kind": kind, "id": ident,
                    "question": match[1] if path.startswith("/question/") else None,
                    "url": f"https://{host}{path}", "key": f"zhihu:{kind}:{ident}"}
    raise ValueError("只接受问题、回答、文章、想法或视频页，不接受用户主页、搜索页和其他页面")


resolve = content_url


def _day(value):
    """YYYY-MM-DD in Beijing time from an epoch, ISO or page date. Relative or implausible → None."""
    try:
        if type(value) is int or isinstance(value, str) and re.fullmatch(r"\d{10}|\d{13}", value):
            seconds = int(value)
            day = datetime.fromtimestamp(seconds // 1000 if seconds >= 10 ** 12 else seconds,
                                         CHINA).date()
        elif isinstance(value, str):
            match = _DAY_TEXT.match(value.strip())
            if not match:
                return None
            y, m, d = int(match[1]), int(match[2]), int(match[3])
            if match[7]:
                sign = -1 if match[7] == "-" else 1
                zone = timezone(sign * timedelta(hours=int(match[8]), minutes=int(match[9])))
                moment = datetime(y, m, d, int(match[4]), int(match[5]), int(match[6] or 0),
                                  tzinfo=zone)
                day = moment.astimezone(CHINA).date()
            else:
                day = date(y, m, d)
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    if not EARLIEST <= day <= datetime.now(CHINA).date() + timedelta(days=1):
        return None
    return day.isoformat()


# ── parameters and routes ─────────────────────────────────────────────────────

def _params(action, params):
    if action not in ACTIONS:
        raise ValueError("知乎只开放只读动作 " + "、".join(ACTIONS))
    if not isinstance(params, dict):
        raise ValueError("params 须为对象")
    extra = sorted(set(map(str, params)) - set(PARAMS[action]))
    if extra:
        raise ValueError(f"{action} 不接受参数 {', '.join(extra)}")
    if action == "search":
        if "query" not in params:
            raise ValueError("search 需要 query")
        result = {"query": content.query(params["query"])}
    else:
        if "target" not in params:
            raise ValueError(f"{action} 需要 target")
        ref = content_url(params["target"])
        if action == "answers":
            if ref["question"] is None:
                raise ValueError("answers 需要问题链接 https://www.zhihu.com/question/<数字>")
            result = {"question": ref["question"],
                      "question_url": "https://www.zhihu.com/question/" + ref["question"]}
        elif ref["kind"] not in READABLE:
            raise ValueError("read 只核对问题、回答、文章和想法的文字原文")
        else:
            result = {"target": ref}
    if action != "read":
        limit = params.get("limit", DEFAULT_LIMIT)
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT[action]:
            raise ValueError(f"{action} 的 limit 须为 1 到 {MAX_LIMIT[action]} 的整数")
        result["limit"] = limit
    return result


def routes(action, params):
    """Return the permitted read-only calls for one action, most preferred first.

    `zhihu-cli` in argv stands for the absolute binary_path that the official skill's
    `scripts/run.sh status` reports. The host drops paths it cannot use.
    """
    p = _params(action, params)
    if action == "search":
        return [{"via": "zhihu-cli", "argv": ["zhihu-cli", "search", "zhihu", "--query", p["query"],
                                              "--count", str(p["limit"])]},
                {"via": "zhihu-mcp", "tool": "zhihu_search",
                 "arguments": {"query": p["query"], "count": p["limit"]}}]
    if action == "answers":
        return [{"via": "zhihu-cli", "argv": ["zhihu-cli", "question", "answers", "--question-url",
                                              p["question_url"], "--limit", str(p["limit"])]},
                {"via": "host.browser", "open": p["question_url"], "instruction": ANSWERS_STEP}]
    return [{"via": "host.browser", "open": p["target"]["url"], "instruction": READ_STEP}]


# ── parsing ───────────────────────────────────────────────────────────────────

def _cli_body(data):
    """Unwrap a zhihu-cli success response. Errors must not read as zero results."""
    if isinstance(data, list):
        return {"Items": data}
    if not isinstance(data, dict):
        raise ValueError("zhihu-cli 结果须为响应对象或结果数组")
    if data.get("ok") is False or "error" in data:
        raise ValueError("这是 zhihu-cli 的错误输出，不是结果")
    if "Code" in data and data["Code"] != 0:
        raise ValueError(f"知乎接口返回业务错误 Code={data['Code']}，不能当作空结果")
    body = data.get("Data", data)
    if not isinstance(body, dict) or not isinstance(body.get("Items"), list):
        raise ValueError("zhihu-cli 响应缺少 Data.Items")
    return body


def _mcp_rows(data):
    """Rows from a zhihu_search tool result, its text, or a row array."""
    if isinstance(data, dict) and isinstance(data.get("result"), dict) and "content" not in data:
        data = data["result"]
    if isinstance(data, list) and data and all(isinstance(p, dict) and "type" in p for p in data):
        data = {"content": data}
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if data.get("isError") or "error" in data:
            raise ValueError("MCP 返回错误，不是结果")
        content = data.get("content")
        texts = [p.get("text") for p in content if isinstance(p, dict) and p.get("type") == "text"] \
            if isinstance(content, list) else []
        if not texts or not all(isinstance(t, str) for t in texts):
            raise ValueError("MCP 结果缺少文本内容")
        data = "\n".join(texts)
    if not isinstance(data, str):
        raise ValueError("zhihu-mcp 结果须为工具响应、文本或结果数组")
    if re.search(r"(?i)<!(?:DOCTYPE|ENTITY)", data) or "<zhihu_search" not in data:
        raise ValueError("不是 zhihu_search 返回的文本")
    rows = []
    for attrs, body in _MCP_ITEM.findall(data):
        row = {name: html.unescape(value) for name, value in _MCP_ATTR.findall(attrs)}
        row["text"] = body
        rows.append(row)
    if len(rows) != data.count("<search_item"):
        raise ValueError("search_item 格式无法解析")
    return rows


def _answer_for(ref, question, via):
    return ref["kind"] == "answer" and (ref["question"] == question or
                                        ref["question"] is None and via == "zhihu-cli")


def _check_page(target, ref):
    if target["key"] != ref["key"] or target["question"] and target["question"] != ref["question"]:
        raise ValueError("知乎原文与目标页不一致")


def _row_item(action, p, row, via):
    try:
        ref = content_url(content.pick(row, "Url", "url"))
    except ValueError:
        return None
    item = {"url": ref["url"], "scope": "summary", "key": ref["key"]}
    if action == "answers":
        token = row.get("ContentToken")
        if not _answer_for(ref, p["question"], via) or (token is not None and str(token) != ref["id"]):
            return None
        if ref["question"] is None:
            # Short CLI URLs identify an answer only. Preserve the question from the request.
            item["question"] = p["question"]
    for name, value in (("title", content.clean(content.pick(row, "Title", "title"), content.MAX_TITLE)),
                        ("excerpt", content.clean(content.pick(row, "ContentText", "Summary", "text", "excerpt"),
                                           content.MAX_SUMMARY)),
                        ("date", _day(content.pick(row, "EditTime", "edit_time", "date")))):
        if value:
            item[name] = value
    return item


PAGED_PATHS = {("answers", "zhihu-cli")}


def stop_reason(action, via, data, result):
    if (action, via) not in PAGED_PATHS:
        return None
    body = _cli_body(data)
    paging = body.get("Paging")
    if (isinstance(paging, dict) and paging.get("IsEnd") is True and not result["missing"]
            and len(body["Items"]) == len(result["items"])):
        return "end_of_list"
    if "answers" in result["missing"]:
        return "tool_limit"
    return None


def parse(action, params, data, via):
    """Return (items, missing) for one successful response or host material.

    Every item has a canonical `url`, `scope` and `key`. Search hits and answer summaries are
    `summary`; only text quoted from the opened page is `body`. Rows without a verifiable Zhihu
    link are dropped and reported as `original_url`. Author names, avatars, badges, counts,
    comments and tracking parameters are never copied.
    """
    p = _params(action, params)
    if via not in READERS[action]:
        raise ValueError(f"{action} 只能解析 {'、'.join(READERS[action])} 的结果")
    if action == "read":
        if isinstance(data, dict) and "url" in data:
            _check_page(p["target"], content_url(data["url"]))
        return content.read_page(p["target"], data, content_url, _day)
    body, truncated = None, False
    if via == "zhihu-cli":
        body = _cli_body(data)
        rows = body["Items"]
    elif via == "zhihu-mcp":
        rows = _mcp_rows(data)
    else:
        rows, truncated = content.material(data, action)
    items, missing, seen = [], [], set()
    for row in rows:
        if len(items) >= p["limit"]:
            break
        if not isinstance(row, dict):
            raise ValueError("结果条目须为 JSON 对象")
        item = _row_item(action, p, row, via)
        if item is None:
            content.add_missing(missing, "original_url")
        elif item["key"] not in seen:
            seen.add(item["key"])
            items.append(item)
    if truncated:
        content.add_missing(missing, "results" if action == "search" else "answers")
    if action == "answers" and via == "zhihu-cli" and len(items) < p["limit"]:
        paging = body.get("Paging")
        ended = paging.get("IsEnd") if isinstance(paging, dict) else None
        offset = paging.get("NextOffset") if isinstance(paging, dict) else None
        has_offset = type(offset) is int and offset >= 0 or isinstance(offset, str) and offset.isdigit()
        if type(ended) is not bool or (ended is False and not has_offset):
            content.add_missing(missing, "paging")
        elif ended is False:
            content.add_missing(missing, "answers")
    return items, missing


def validate_receipt(raw):
    """Check the original request again when the host assembles a batch."""
    action, items = raw["action"], raw["items"]
    p = _params(action, raw["input"])
    if len(items) > p.get("limit", content.MAX_EXCERPTS):
        raise ValueError("知乎回执超过读取上限")
    seen = set()
    for item in items:
        ref = content_url(item.get("url"))
        fields = {"url", "key", "scope", "title", "excerpt", "date"}
        if ref["url"] != item["url"] or ref["key"] != item.get("key"):
            raise ValueError("知乎回执须保留规范原文链接和编号")
        if action == "read":
            _check_page(p["target"], ref)
            if item["url"] != items[0]["url"]:
                raise ValueError("同一次读取的摘录须来自同一知乎原文页")
            if item.get("scope") != "body" or not isinstance(item.get("excerpt"), str) or not item["excerpt"].strip():
                raise ValueError("知乎原文须保留正文摘录")
        else:
            if item.get("scope") != "summary" or ref["key"] in seen:
                raise ValueError("知乎列表只接受不重复的摘要")
            seen.add(ref["key"])
        if action == "answers":
            if len(raw["via"]) != 1 or not _answer_for(ref, p["question"], raw["via"][0]):
                raise ValueError("知乎回答不属于目标问题")
            if ref["question"] is None:
                fields.add("question")
                if item.get("question") != p["question"]:
                    raise ValueError("知乎短链接须保留原请求的问题编号")
        if set(item) - fields:
            raise ValueError("知乎回执包含未声明字段")
