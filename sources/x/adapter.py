"""X (Twitter) discussion source: read-only routes and parsers for post search and thread reading.

Python 3.9 standard library, import only. Nothing here runs a tool or opens a connection. `routes`
lists the permitted calls in priority order. `parse` turns one successful response, or material that
a host read or a user pasted, into items. Commands and output fields follow the local OpenCLI 2.1.0
package (clis/twitter/search.js, thread.js, shared.js), read on 2026-12-19 and never run.
"""

import re
from urllib.parse import quote, urlsplit

from core import social

ACTIONS = ("search", "read")
VIAS = {"search": ("opencli", "host.websearch", "host.browser"),
        "read": ("opencli", "host.browser")}
# Parsing also takes material the user pasted, for every action.
READERS = {action: vias + ("manual",) for action, vias in VIAS.items()}
PARAMS = {"search": ("query", "limit"), "read": ("target", "limit")}
MAX_LIMIT = {"search": 25, "read": 30}
# Search operators that pick accounts, follow graphs or places instead of topics.
BANNED = (r"from\s*:", r"to\s*:", r"list\s*:", r"near\s*:", r"geocode\s*:", r"within\s*:",
          r"filter\s*:\s*follows")
HOSTS = frozenset({"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com",
                   "mobile.twitter.com"})
THREAD_ROWS = "100"  # Upstream fetches up to five pages either way; its --limit only slices them.
error_code = social.error_code
# Static facts for core.describe, built from the constants that parsing enforces.
DESCRIBE = {
    "target": "x.com 或 twitter.com 的 /<账号>/status/<编号> 帖子链接。t.co 短链先展开，长文不支持",
    "example": {"search": {"query": "kettle warranty"},
                "read": {"target": "https://x.com/i/status/1866000000000000001"}},
    "parts": {"search": ("results", "paging"), "read": social.READ_PARTS},
    "limit": {"read": f"最多保留的回复摘录条数（作者回复优先）。另有正文前 {social.POST_EXCERPTS} 段，"
                      f"宿主材料另可交 {social.MATERIAL_EXCERPTS} 条正文、转引或上文摘录，"
                      f"每条摘录不超过 {social.MAX_EXCERPT} 字"},
    "paths": {"opencli": {"login": "required", "account": "browser"},
              "host.browser": {"note": "未登录访客常只看到单条帖子，看不到回复"}},
    "about": {"search": "搜索摘要只是线索，不算读过原帖", "read": "只读公开帖，遇到受保护账号就停止"},
    "gaps": {"read": {"opencli": ("comments",)}},
    "notes": {"read": {"opencli": f"固定抓取 {THREAD_ROWS} 行，上游不说明回复是否读全"},
              "search": {"opencli": "上游翻页失败时静默停止，结果偏少时报 paging 缺项"}},
}

_ID = re.compile(r"[1-9][0-9]{0,19}")
_STATUS = re.compile(r"/(?:[A-Za-z0-9_]{1,15}/status(?:es)?|i/web/status)/([1-9][0-9]{0,19})"
                     r"(?:/(?:photo|video)/[1-9])?")
_TCO = re.compile(r"https?://t\.co/[A-Za-z0-9]+")
_MENTIONS = re.compile(r"^\s*(?:@[A-Za-z0-9_]{1,15}\s+)+")
_BYLINE = re.compile(r"^[^\"“”\n]{1,60}?\s(?:on|在)\s(?:X|Twitter)\s*[:：]\s*")
_TAIL = re.compile(r"\s*[/|]\s*(?:X|Twitter)\s*$")
_RULES = ("只读公开内容：不登录、不点赞、不转发、不回复、不收藏、不关注、不发私信，不打开个人主页、关注列表或私密账号。"
          "遇到登录墙、受保护账号（带锁）、验证码或限流就停止并报告受阻。账号名、显示名、头像、简介和互动数都不交回。")
SEARCH_WEB = ("用宿主网页搜索执行 query，最多看前 {limit} 条结果。只记 x.com 或 twitter.com 的帖子链接（/status/…）"
              "和结果里帖子正文的短句、日期，不记作者名和账号，个人主页和其他网站不记。搜索摘要只是线索，不算读过原帖。"
              '交回 {"items": [{"url", "excerpt", "date"}], "truncated": 是否还有没看的结果}；'
              '没有命中交 {"empty": true}，回执记为这次网页搜索无匹配，不代表 X 上没有讨论。')
SEARCH_PAGE = ("打开 X 搜索页，按页面顺序记录前 {limit} 条帖子的链接、正文短句和日期。" + _RULES +
               '交回 {"items": [{"url", "excerpt", "date"}], "truncated": 是否还有没读到的结果}；'
               '页面明确显示没有结果时只交 {"empty": true}。')
READ_PAGE = ("打开目标帖并确认地址仍是这条帖子。记下发帖日期（YYYY-MM-DD），摘正文原句；"
             "它引用了别的帖子时，把被引用的内容标 quote，origin 写那条帖子的链接；它是回复时，把被回复的帖子标 parent。"
             "再按页面顺序读回复，最多摘 {limit} 条：作者本人的回复标 author_reply，其余标 comment，"
             "depth 写层级（直接回复为 0），origin 写该回复的链接。每句不超过 140 字。" + _RULES +
             '交回 {"url", "date", "excerpts": [{"part", "text", "depth", "origin", "date"}], "read": [...], "unread": [...]}：'
             "正文读全才在 read 写 full_text，回复读全或确认没有回复才写 comments，没打开的图片、视频或外链写进 unread。")


# ── links ─────────────────────────────────────────────────────────────────────

def status_url(value):
    """Return kind, id, canonical link and key of one X post.

    Accepts /<account>/status/<id> on x.com or twitter.com, with an optional /photo/<n> or
    /video/<n> suffix, and /i/status/<id>. The canonical link drops the account name, query
    strings (such as ?s=20&t=…) and fragments. t.co links, articles, profiles, search and list
    pages and other hosts raise ValueError.
    """
    if not isinstance(value, str) or not 0 < len(value) <= 2048 or "\\" in value or \
            not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ValueError("X 帖子链接须为不含空白和反斜杠的 ASCII 字符串")
    parts = urlsplit(value)
    host = parts.netloc.lower()
    if host == "t.co":
        raise ValueError("t.co 短链需先在浏览器打开，再用跳转后的 x.com 帖子链接")
    if parts.scheme != "https" or host not in HOSTS:
        raise ValueError("只接受 https 的 x.com 或 twitter.com 帖子链接，不能带账号或端口")
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    match = _STATUS.fullmatch(path)
    if not match:
        if path.startswith("/i/article/"):
            raise ValueError("X 长文（Article）暂不支持，请改用发布它的帖子链接")
        raise ValueError("只接受帖子链接（/<账号>/status/<编号>），不接受个人主页、搜索、列表、社群和其他页面")
    ident = match[1]
    return {"kind": "status", "id": ident, "url": "https://x.com/i/status/" + ident,
            "key": "x:status:" + ident}


resolve = status_url


def _ref(row):
    """The post a tool row points at, if its link and ID agree."""
    ident, url = row.get("id"), row.get("url")
    try:
        if url:
            ref = status_url(url)
        elif isinstance(ident, str) and _ID.fullmatch(ident):
            ref = status_url("https://x.com/i/status/" + ident)
        else:
            return None
    except ValueError:
        return None
    if ident not in (None, "") and str(ident) != ref["id"]:
        return None
    return ref


def _plain(text):
    """Post text without the reply's leading @mentions or t.co wrappers for media and link cards."""
    return _MENTIONS.sub("", _TCO.sub("", text)) if isinstance(text, str) else None


def _handle(value):
    return value.lower() if isinstance(value, str) and value and value != "unknown" else None


# ── parameters and routes ─────────────────────────────────────────────────────

def _params(action, params):
    if action not in ACTIONS:
        raise ValueError("X 只开放只读动作 " + "、".join(ACTIONS))
    if not isinstance(params, dict):
        raise ValueError("params 须为对象")
    extra = sorted(set(map(str, params)) - set(PARAMS[action]))
    if extra:
        raise ValueError(f"{action} 不接受参数 {', '.join(extra)}")
    if action == "search":
        if "query" not in params:
            raise ValueError("search 需要 query")
        result = {"query": social.query(params["query"], BANNED)}
    else:
        if "target" not in params:
            raise ValueError("read 需要 target（帖子链接）")
        result = {"target": status_url(params["target"])}
    limit = params.get("limit", social.DEFAULT_LIMIT)
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT[action]:
        raise ValueError(f"{action} 的 limit 须为 1 到 {MAX_LIMIT[action]} 的整数")
    result["limit"] = limit
    return result


def routes(action, params):
    """Return the permitted read-only calls for one action, most preferred first.

    `read` asks OpenCLI for the whole fetched conversation; `limit` caps the reply excerpts kept.
    The host drops paths it is not authorized to use.
    """
    p = _params(action, params)
    limit = str(p["limit"])
    if action == "search":
        q = p["query"]
        return [{"via": "opencli", "argv": ["opencli", "twitter", "search", q, "--limit", limit, "-f", "json"]},
                {"via": "host.websearch", "query": "site:x.com " + q,
                 "instruction": SEARCH_WEB.replace("{limit}", limit)},
                {"via": "host.browser", "open": "https://x.com/search?q=" + quote(q, safe="") + "&src=typed_query",
                 "instruction": SEARCH_PAGE.replace("{limit}", limit)}]
    ref = p["target"]
    return [{"via": "opencli", "argv": ["opencli", "twitter", "thread", ref["id"], "--limit", THREAD_ROWS,
                                        "-f", "json"]},
            {"via": "host.browser", "open": ref["url"], "instruction": READ_PAGE.replace("{limit}", limit)}]


# ── parsing ───────────────────────────────────────────────────────────────────

def parse(action, params, data, via):
    """Return (items, missing) for one successful response or host material.

    Search items are `summary`. Read items are `body` excerpts of the opened thread, each with a
    `part` (post, quote, parent, author_reply, comment) and, for other posts, an `origin` link.
    Reposts are skipped. Account names, avatars, bios, badges, counts and media links are never copied.
    """
    p = _params(action, params)
    if via not in READERS[action]:
        raise ValueError(f"{action} 只能解析 {'、'.join(READERS[action])} 的结果")
    if via == "opencli":
        rows = social.rows(data, "twitter " + ("search" if action == "search" else "thread"))
        return _search_rows(p, rows) if action == "search" else _read_rows(p, rows)
    if action == "read":
        # X posts have no title. A title handed back is dropped, since it usually names the author.
        return social.read_material(data, p["target"], status_url, p["limit"], titled=False)
    rows, truncated = social.search_material(data)
    items, missing, seen = [], [], set()
    for row in rows:
        if len(items) >= p["limit"]:
            break
        try:
            ref = status_url(row.get("url"))
        except ValueError:
            social.add(missing, "original_url")
            continue
        text = row.get("excerpt")
        if isinstance(text, str):
            text = _TAIL.sub("", _BYLINE.sub("", text.strip()))
        if ref["key"] not in seen:
            seen.add(ref["key"])
            items.append(social.item(ref["url"], "summary", ref["key"], excerpt=social.summary(text),
                                     date=social.day(row.get("date"))))
    if truncated:
        social.add(missing, "results")
    return items, missing


def _quoted(row):
    """(canonical link, quoted row) of the post a row quotes, or (None, None)."""
    quoted = row.get("quoted_tweet")
    ref = _ref(quoted) if isinstance(quoted, dict) else None
    return (ref["url"], quoted) if ref else (None, None)


def _search_rows(p, rows):
    items, missing, seen = [], [], set()
    for row in rows:
        if len(items) >= p["limit"]:
            break
        ref = _ref(row)
        if ref is None:
            social.add(missing, "original_url")
            continue
        text = row.get("text")
        if ref["key"] in seen or (isinstance(text, str) and text.startswith("RT @")):
            continue  # A repost repeats another post, which stands as its own result.
        seen.add(ref["key"])
        cites = _quoted(row)[0]
        items.append(social.item(ref["url"], "summary", ref["key"], excerpt=social.summary(_plain(text)),
                                 date=social.day(row.get("created_at")),
                                 cites=cites if cites != ref["url"] else None))
    if len(rows) < p["limit"]:
        # Upstream stops quietly when a later page fails, so a short list may not be the end.
        social.add(missing, "paging")
    return items, missing


def _read_rows(p, rows):
    """Excerpts from `opencli twitter thread` rows: ancestors, the target, then its replies.

    Replies link to their parent through `in_reply_to`. The upstream output never says whether
    every reply was loaded, so `comments` is always reported missing on this path.
    """
    target, limit = p["target"], p["limit"]
    url, key = target["url"], target["key"]
    at = {}
    for i, row in enumerate(rows):
        ident = row.get("id")
        if isinstance(ident, str) and _ID.fullmatch(ident):
            at.setdefault(ident, i)
    index = at.get(target["id"])
    focal = rows[index] if index is not None else None
    if focal is None or _ref(focal) != target:
        return [], ["body"]
    author, posted = _handle(focal.get("author")), social.day(focal.get("created_at"))
    cites, quoted = _quoted(focal)
    items, missing = social.post_items(url, key, _plain(focal.get("text")), date=posted,
                                       cites=cites if cites != url else None), []
    if not items:
        social.add(missing, "body")
    if not posted:
        social.add(missing, "date")
    if quoted:
        words, clipped = social.excerpt(_plain(quoted.get("text")))
        if words and cites != url:
            items.append(social.item(url, "body", key, date=social.day(quoted.get("created_at")),
                                     part="quote", excerpt=words, origin=cites, clipped=clipped))
    if focal.get("has_media") is True or (quoted and quoted.get("has_media") is True):
        social.add(missing, "media")
    if focal.get("card"):
        social.add(missing, "link")
    parent = focal.get("in_reply_to")
    if isinstance(parent, str) and parent:
        row = rows[at[parent]] if parent in at and at[parent] < index else None
        words, clipped = social.excerpt(_plain(row.get("text"))) if row and _ref(row) else (None, False)
        if words:
            items.append(social.item(url, "body", key, date=social.day(row.get("created_at")), part="parent",
                                     excerpt=words, origin="https://x.com/i/status/" + parent, clipped=clipped))
        else:
            social.add(missing, "parent")
    levels, entries = {target["id"]: -1}, []
    for row in rows[index + 1:]:
        ident, reply_to = row.get("id"), row.get("in_reply_to")
        if not (isinstance(ident, str) and _ID.fullmatch(ident)) or ident in levels or \
                not isinstance(reply_to, str) or not reply_to:
            continue
        # A thread response can include recommendations or replies to other branches.
        # Require a known chain back to this post before attributing a reply to it.
        if reply_to not in levels or not _ref(row):
            continue
        levels[ident] = levels[reply_to] + 1
        words, clipped = social.excerpt(_plain(row.get("text")))
        if words:
            entries.append({"part": "author_reply" if author and _handle(row.get("author")) == author else "comment",
                            "depth": levels[ident], "date": social.day(row.get("created_at")),
                            "excerpt": words, "origin": "https://x.com/i/status/" + ident, "clipped": clipped})
    kept, _ = social.select(entries, limit)
    items += [social.item(url, "body", key, **entry) for entry in kept]
    social.add(missing, "comments")
    return items, missing
