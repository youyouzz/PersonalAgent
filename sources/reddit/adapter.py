"""Reddit discussion source: read-only routes and parsers for post search and thread reading.

Python 3.9 standard library, import only. Nothing here runs a tool or opens a connection. `routes`
lists the permitted calls in priority order. `parse` turns one successful response, or material that
a host read or a user pasted, into items. Commands and output fields follow the local OpenCLI 2.1.0
package (clis/reddit/search.js, web-search.js, read.js, api.js), read on 2026-12-19 and never run.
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
# Search operators that pick people instead of topics.
BANNED = (r"author\s*:", r"user\s*:")
HOSTS = frozenset({"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com",
                   "np.reddit.com", "m.reddit.com", "sh.reddit.com"})
error_code = social.error_code
# Static facts for core.describe, built from the constants that parsing enforces.
DESCRIBE = {
    "target": "Reddit 帖子或评论链接、redd.it 短链或 t3_ 编号。/s/ 分享短链先展开",
    "example": {"search": {"query": "dyson battery"},
                "read": {"target": "https://www.reddit.com/r/BuyItForLife/comments/1abc2d/"}},
    "parts": {"search": ("results",), "read": social.READ_PARTS},
    "limit": {"read": f"OpenCLI 读取的顶层评论数，也是保留的评论摘录上限。"
                      f"每条摘录不超过 {social.MAX_EXCERPT} 字"},
    "paths": {"opencli": {"login": "may_wall", "account": "browser"}},
    "about": {"search": "搜索摘要只是线索，不算读过原帖"},
    "notes": {"read": {"opencli": "每条顶层评论最多带 2 条回复，不展开更多评论，不返回评论永久链接"}},
}

_ID = re.compile(r"[a-z0-9]{1,12}")
_COMMUNITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_]{1,20}")
_MEDIA_HINTS = ("image", "hosted:video", "rich:video")
_MEDIA_HOSTS = frozenset({"i.redd.it", "v.redd.it", "preview.redd.it", "i.imgur.com", "imgur.com",
                          "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"})
_MARKER = re.compile(r"\[\+\d+ more (?:replies|top-level comments)\]")
_LEVEL = re.compile(r"L(\d{1,2})")
_TRUNCATED = "... [truncated]"
_RULES = ("只读公开内容：不登录、不投票、不评论或回复、不保存、不加入社区、不发私信，不打开用户主页。"
          "遇到登录墙、年龄或隐私限制、验证码、限流就停止并报告受阻。用户名、头像、flair、分数和主页链接都不交回。")
SEARCH_WEB = ("用宿主网页搜索执行 query，最多看前 {limit} 条结果。只记 reddit.com 帖子或评论链接（/r/…/comments/…）"
              "和结果给出的标题、摘要、日期，社区首页、用户页和其他网站不记。搜索摘要只是线索，不算读过原帖。"
              '交回 {"items": [{"url", "title", "excerpt", "date"}], "truncated": 是否还有没看的结果}；'
              '没有命中交 {"empty": true}，回执记为这次网页搜索无匹配，不代表 Reddit 上没有讨论。')
SEARCH_PAGE = ("打开 Reddit 公开搜索页，按页面顺序记录前 {limit} 个帖子的链接、标题、摘要和日期。" + _RULES +
               '交回 {"items": [{"url", "title", "excerpt", "date"}], "truncated": 是否还有没读到的结果}；'
               '页面明确显示没有结果时只交 {"empty": true}。')
READ_PAGE = ("打开目标帖并确认地址仍是这个帖子。记下标题和发帖日期（YYYY-MM-DD），从正文摘与任务相关的原句，"
             "正文里引用别处的段落标 quote。再按页面顺序读评论，最多摘 {limit} 条：每条只摘评论者本人写的话，"
             "楼主的回复标 author_reply，其余标 comment，depth 写回复层级，顶层评论为 0。每句不超过 140 字。" + _RULES +
             '交回 {"url", "title", "date", "excerpts": [{"part", "text", "depth"}], "read": [...], "unread": [...]}：'
             "正文读全才在 read 写 full_text，评论读全或确认没有评论才写 comments，没打开的图片、视频或外链写进 unread。")


# ── links ─────────────────────────────────────────────────────────────────────

def post_url(value):
    """Return kind, id, canonical link and key of one Reddit post.

    Accepts post and comment permalinks on reddit.com, redd.it short links, gallery links and
    t3_ fullnames. A comment permalink resolves to its post. Query strings and fragments, including
    utm and share tracking, are dropped, and so is any user name in the path. Share links (/s/…),
    user pages, community pages, search pages and other hosts raise ValueError.
    """
    if isinstance(value, str) and re.fullmatch(r"t3_[A-Za-z0-9]{1,12}", value):
        return _ref(value[3:].lower(), None)
    if not isinstance(value, str) or not 0 < len(value) <= 2048 or "\\" in value or \
            not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ValueError("Reddit 帖子须为不含空白和反斜杠的 ASCII 链接，或 t3_ 开头的帖子编号")
    parts = urlsplit(value)
    host = parts.netloc.lower()
    if parts.scheme != "https" or (host not in HOSTS and host != "redd.it"):
        raise ValueError("只接受 https 的 reddit.com 帖子链接或 redd.it 短链，不能带账号或端口")
    segments = [s for s in parts.path.split("/") if s]
    if host == "redd.it":
        if len(segments) == 1 and _ID.fullmatch(segments[0].lower()):
            return _ref(segments[0].lower(), None)
        raise ValueError("redd.it 短链只接受 https://redd.it/<帖子编号>")
    community = None
    if len(segments) >= 2 and segments[0] == "r":
        if not _COMMUNITY.fullmatch(segments[1]):
            raise ValueError("Reddit 社区名不合法")
        if len(segments) >= 3 and segments[2] == "s":
            raise ValueError("Reddit 分享短链 /s/… 带有分享者标识，先在浏览器打开，再用跳转后的帖子链接")
        # u_<name> is a user's profile community. Keep only the post, not the account.
        community = None if segments[1].lower().startswith("u_") else segments[1]
        segments = segments[2:]
    elif len(segments) >= 2 and segments[0] in ("user", "u"):
        segments = segments[2:]
    if len(segments) == 2 and segments[0] == "gallery" and _ID.fullmatch(segments[1].lower()):
        return _ref(segments[1].lower(), None)
    if len(segments) >= 2 and segments[0] == "comments" and _ID.fullmatch(segments[1].lower()):
        rest = segments[2:]
        if len(rest) <= 1 or (len(rest) == 2 and _ID.fullmatch(rest[1].lower())):
            return _ref(segments[1].lower(), community)
    raise ValueError("只接受 Reddit 帖子或评论链接（/r/<社区>/comments/<编号>/…），"
                     "不接受用户主页、社区首页、搜索页和其他页面")


resolve = post_url


def _ref(post, community):
    path = f"/r/{community}/comments/{post}/" if community else f"/comments/{post}/"
    return {"kind": "post", "id": post, "url": "https://www.reddit.com" + path,
            "key": "reddit:post:" + post}


def _cites(link, own_key):
    """Canonical link of another Reddit post this one crossposts or links to, else None."""
    if not isinstance(link, str) or not link:
        return None
    if link.startswith(("/r/", "/comments/", "/user/", "/u/")):
        link = "https://www.reddit.com" + link
    try:
        ref = post_url(link)
    except ValueError:
        return None
    return ref["url"] if ref["key"] != own_key else None


# ── parameters and routes ─────────────────────────────────────────────────────

def _params(action, params):
    if action not in ACTIONS:
        raise ValueError("Reddit 只开放只读动作 " + "、".join(ACTIONS))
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
            raise ValueError("read 需要 target（帖子或评论链接）")
        result = {"target": post_url(params["target"])}
    limit = params.get("limit", social.DEFAULT_LIMIT)
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT[action]:
        raise ValueError(f"{action} 的 limit 须为 1 到 {MAX_LIMIT[action]} 的整数")
    result["limit"] = limit
    return result


def routes(action, params):
    """Return the permitted read-only calls for one action, most preferred first.

    `read` asks OpenCLI for `limit` top-level comments with up to two replies each; `limit` also
    caps the comment excerpts kept. The host drops paths it is not authorized to use.
    """
    p = _params(action, params)
    limit = str(p["limit"])
    if action == "search":
        q = p["query"]
        return [{"via": "opencli", "argv": ["opencli", "reddit", "search", q, "--limit", limit, "-f", "json"]},
                {"via": "host.websearch", "query": "site:reddit.com " + q,
                 "instruction": SEARCH_WEB.replace("{limit}", limit)},
                {"via": "host.browser", "open": "https://www.reddit.com/search/?q=" + quote(q, safe=""),
                 "instruction": SEARCH_PAGE.replace("{limit}", limit)}]
    ref = p["target"]
    return [{"via": "opencli", "argv": ["opencli", "reddit", "read", ref["id"], "--limit", limit,
                                        "--depth", "2", "--replies", "2", "-f", "json"]},
            {"via": "host.browser", "open": ref["url"], "instruction": READ_PAGE.replace("{limit}", limit)}]


# ── parsing ───────────────────────────────────────────────────────────────────

def parse(action, params, data, via):
    """Return (items, missing) for one successful response or host material.

    Search items are `summary`. Read items are `body` excerpts of the opened thread, each with a
    `part` (post, quote, author_reply, comment). Rows without a verifiable post link are dropped and
    reported as `original_url`. User names, avatars, flair, scores and media links are never copied.
    """
    p = _params(action, params)
    if via not in READERS[action]:
        raise ValueError(f"{action} 只能解析 {'、'.join(READERS[action])} 的结果")
    if via == "opencli":
        rows = social.rows(data, "reddit " + action)
        return _search_rows(p, rows) if action == "search" else _read_rows(p, rows)
    if action == "read":
        return social.read_material(data, p["target"], post_url, p["limit"], titled=True)
    rows, truncated = social.search_material(data)
    items, missing, seen = [], [], set()
    for row in rows:
        if len(items) >= p["limit"]:
            break
        try:
            ref = post_url(row.get("url"))
        except ValueError:
            social.add(missing, "original_url")
            continue
        if ref["key"] not in seen:
            seen.add(ref["key"])
            items.append(social.item(ref["url"], "summary", ref["key"], title=social.title(row.get("title")),
                                     excerpt=social.summary(row.get("excerpt")), date=social.day(row.get("date"))))
    if truncated:
        social.add(missing, "results")
    return items, missing


def _search_rows(p, rows):
    items, missing, seen = [], [], set()
    for row in rows:
        if len(items) >= p["limit"]:
            break
        ident, url = row.get("id"), row.get("url")
        try:
            ref = post_url(url if url else "t3_" + ident)
        except (ValueError, TypeError):
            ref = None
        if ref is None or (ident not in (None, "") and str(ident).lower() != ref["id"]):
            social.add(missing, "original_url")
            continue
        if ref["key"] in seen:
            continue
        seen.add(ref["key"])
        text = row.get("selftext")
        items.append(social.item(
            ref["url"], "summary", ref["key"], title=social.title(row.get("title")),
            excerpt=None if social.removed(text) else social.summary(social.flatten(text, markdown=True)[0]),
            date=social.day(row.get("created_utc")), cites=_cites(row.get("url_overridden_by_dest"), ref["key"])))
    return items, missing


def _split_post(row):
    """(title, body, link, truncated) from the POST row `title\\n\\nbody\\nurl` of `reddit read`."""
    text = row.get("text")
    if not isinstance(text, str):
        raise ValueError("reddit read 的 POST 行缺少 text")
    heading, _, rest = text.partition("\n")
    link = row.get("url_overridden_by_dest")
    link = link.strip() if isinstance(link, str) else ""
    linked = bool(link) or row.get("post_hint") in ("link",) + _MEDIA_HINTS or bool(row.get("gallery_urls"))
    last = rest.rsplit("\n", 1)[-1]
    if link and (rest == link or rest.endswith("\n" + link)):
        rest = rest[:len(rest) - len(link)]
    elif linked and re.fullmatch(r"(?:https?://|/r/|/gallery/)\S+", last):
        link, rest = link or last, rest[:len(rest) - len(last)]
    body = rest.strip("\n")
    truncated = body == _TRUNCATED or body.endswith("\n" + _TRUNCATED)
    if truncated:
        body = body[:len(body) - len(_TRUNCATED)].rstrip("\n")
    return heading, body, link, truncated


def _attachments(row, link):
    """(media, other link): whether the post carries images or video, or points elsewhere."""
    host = urlsplit(link).netloc.lower() if link.startswith(("https://", "http://")) else ""
    gallery = row.get("gallery_urls")
    media = (row.get("post_hint") in _MEDIA_HINTS or (isinstance(gallery, list) and bool(gallery))
             or host in _MEDIA_HOSTS or "/gallery/" in link)
    return media, bool(link) and not media


def _read_rows(p, rows):
    """Post and comment excerpts from `opencli reddit read` rows.

    The first row is the post. The rest are L<depth> comments in page order, with each reply line
    prefixed by indentation and "> ", and "[+N more …]" rows for what was not loaded. The output
    carries no post time and no comment links, so `date` is always missing on this path.
    """
    target, limit = p["target"], p["limit"]
    if not rows or rows[0].get("type") != "POST":
        raise ValueError("reddit read 的输出须以 POST 行开头")
    post = rows[0]
    heading, body, link, truncated = _split_post(post)
    url, key, title = target["url"], target["key"], social.title(heading)
    cites = _cites(link, key)
    items = [] if social.removed(body) else social.post_items(url, key, body, markdown=True, title=title,
                                                              cites=cites)
    missing = []
    if not any(i["part"] == "post" for i in items):
        social.add(missing, "body")
        words, clipped = social.excerpt(heading)
        if words:  # A link, media or removed post still has its title as the poster's own words.
            items.insert(0, social.item(url, "body", key, title=title, part="post", excerpt=words,
                                        cites=cites, clipped=clipped))
    if not title:
        social.add(missing, "title")
    social.add(missing, "date")
    if truncated:
        social.add(missing, "full_text")
    media, elsewhere = _attachments(post, link)
    if media:
        social.add(missing, "media")
    if elsewhere:
        social.add(missing, "link")
    author = post.get("author")
    poster = author if isinstance(author, str) and author not in ("", "[deleted]") else None
    entries, more = [], False
    for row in rows[1:]:
        kind, text = row.get("type"), row.get("text")
        if kind == "NOTICE" or (row.get("author") == "" and isinstance(text, str)
                                and _MARKER.fullmatch(text.strip())):
            more = True
            continue
        level = _LEVEL.fullmatch(kind) if isinstance(kind, str) else None
        if level is None or not isinstance(text, str):
            raise ValueError("无法识别的 reddit read 评论行")
        depth = int(level[1])
        if depth:
            text = "\n".join(re.sub(r"^\s*> ?", "", line, count=1) for line in text.split("\n"))
        if social.removed(text):
            continue
        own, quoted = social.flatten(text, markdown=True)
        words, clipped = social.excerpt(own)
        if words:
            part = "author_reply" if poster and row.get("author") == poster else "comment"
            entries.append({"part": part, "depth": depth, "excerpt": words, "clipped": clipped,
                            "quote_omitted": quoted})
    kept, dropped = social.select(entries, limit)
    items += [social.item(url, "body", key, title=title, **entry) for entry in kept]
    if more or dropped:
        social.add(missing, "comments")
    return items, missing
