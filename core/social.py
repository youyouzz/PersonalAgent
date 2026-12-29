"""Shared rules for overseas discussion sources such as Reddit and X.

Python 3.9 standard library only. Nothing here opens a connection or runs a tool. Links, commands
and upstream field names live in sources/<name>/adapter.py. This module keeps text hygiene, dates,
queries, host material and error metadata the same for every discussion source.

Every read item points at the opened thread (`url`, `key`). `part` says whose words it holds:
  post          the original post
  quote         text the post quotes or reposts from elsewhere (原文转引)
  parent        the post the target replies to, kept as context
  author_reply  a reply written by the post's own author
  comment       a reply written by someone else
Usernames, avatars, bios, badges, scores and profile links are never returned.
"""

import re
from datetime import date, datetime, timedelta, timezone

from core import content
from core.coverage import DEFAULT_LIMIT

ACTIONS = ("search", "read")
PARAMS = {"search": ("query", "limit"), "read": ("target", "limit")}
MAX_LIMIT = {"search": 25, "read": 30}
MAX_TITLE, MAX_SUMMARY, MAX_EXCERPT = content.MAX_TITLE, content.MAX_SUMMARY, content.MAX_EXCERPT
POST_EXCERPTS = 5           # leading paragraphs taken from a tool's full post text
MATERIAL_EXCERPTS = 10      # post, quote and parent excerpts a host may hand back
MAX_DEPTH = 20
PARTS = ("post", "quote", "parent", "author_reply", "comment")
DISCUSSION = ("author_reply", "comment")
READ_PARTS = ("full_text", "comments")
UNREAD_PARTS = ("media", "link")
REMOVED = ("[removed]", "[deleted]")
CHINA = timezone(timedelta(hours=8))
EARLIEST = date(2005, 6, 1)

_ITEM_ORDER = ("title", "date", "part", "depth", "excerpt", "origin", "cites", "clipped",
               "quote_omitted")
_READ_KEYS = ("url", "title", "date", "excerpts", "read", "unread")
_EXCERPT_KEYS = ("part", "text", "depth", "origin", "date")
# Masks added to core.content: Reddit user mentions and grouped phone numbers such as
# (555) 123-4567, 555.123.4567 or +44 20 7946 0958 style groups ending in four digits.
_MASKS = (
    re.compile(r"(?<![\w/])/?(?:u|user)/[A-Za-z0-9_-]{2,20}"),
    re.compile(r"(?<![\w+])(?:\+\d{1,3}[ .-]?(?:\(\d{2,4}\)|\d{2,4})|\(\d{2,4}\)|\d{3})"
               r"[ .-]?\d{3,4}[ .-]\d{4}(?!\w)"),
)
_QUOTE = re.compile(r"[ ]{0,3}>(?!!)")
_QUOTE_MARKS = re.compile(r"^(?:[ ]{0,3}>[ ]?)+")
_MD_LINK = re.compile(r"\[([^\[\]\n]{1,300})\]\((?:[^()\s]|\([^()\s]*\))*\)")
_MD_LEAD = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+)")
_MD_MARK = re.compile(r"\*\*|__|~~|>!|!<|`")
_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!>~|^])")
_HTTP = re.compile(r"\bHTTP (\d{3})\b")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_LEGACY = re.compile(r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (" + "|".join(_MONTHS) + r") (\d{1,2}) "
                     r"(\d{2}):(\d{2}):(\d{2}) ([+-])(\d{2})(\d{2}) (\d{4})")
_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,9})?)?"
                  r"\s*(Z|[+-]\d{2}:?\d{2})?)?")


# ── queries, dates and text ───────────────────────────────────────────────────

def check_params(action, params, resolve, banned, *, target_label):
    """Validate the inputs of a supported discussion action before routing or parsing."""
    if not isinstance(params, dict):
        raise ValueError("params 须为对象")
    extra = sorted(set(map(str, params)) - set(PARAMS[action]))
    if extra:
        raise ValueError(f"{action} 不接受参数 {', '.join(extra)}")
    if action == "search":
        if "query" not in params:
            raise ValueError("search 需要 query")
        result = {"query": query(params["query"], banned)}
    else:
        if "target" not in params:
            raise ValueError(f"read 需要 target（{target_label}）")
        result = {"target": resolve(params["target"])}
    limit = params.get("limit", DEFAULT_LIMIT)
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT[action]:
        raise ValueError(f"{action} 的 limit 须为 1 到 {MAX_LIMIT[action]} 的整数")
    result["limit"] = limit
    return result


def query(value, banned=()):
    """A 2–100 character search phrase without personal details or account-targeting operators.

    `banned` holds regular expressions for operators that select people rather than topics,
    such as X's from: or Reddit's author:.
    """
    value = content.query(value)
    if any(p.search(value) for p in _MASKS):
        raise ValueError("query 含用户名提及或电话号码，不发往外部搜索")
    for pattern in banned:
        if re.search(r"(?i)(?:^|[\s(])-?(?:" + pattern + r")", value):
            raise ValueError("query 不能按账号、关注关系或位置筛选，只按话题搜索公开讨论")
    return value


def day(value):
    """YYYY-MM-DD in Beijing time from an epoch, ISO time or X's created_at. Others → None."""
    try:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)) or (
                isinstance(value, str) and re.fullmatch(r"\d{10}(?:\.\d{1,6})?|\d{13}", value)):
            seconds = float(value)
            if seconds >= 10 ** 12:
                seconds /= 1000
            found = datetime.fromtimestamp(seconds, CHINA).date()
        elif isinstance(value, str):
            text = value.strip()
            legacy, iso = _LEGACY.fullmatch(text), _ISO.fullmatch(text)
            if legacy:
                zone = timezone((-1 if legacy[6] == "-" else 1)
                                * timedelta(hours=int(legacy[7]), minutes=int(legacy[8])))
                moment = datetime(int(legacy[9]), _MONTHS.index(legacy[1]) + 1, int(legacy[2]),
                                  int(legacy[3]), int(legacy[4]), int(legacy[5]), tzinfo=zone)
                found = moment.astimezone(CHINA).date()
            elif iso and iso[7]:
                offset = iso[7]
                zone = timezone.utc if offset == "Z" else timezone(
                    (-1 if offset[0] == "-" else 1)
                    * timedelta(hours=int(offset[1:3]), minutes=int(offset[-2:])))
                moment = datetime(int(iso[1]), int(iso[2]), int(iso[3]), int(iso[4]), int(iso[5]),
                                  int(iso[6] or 0), tzinfo=zone)
                found = moment.astimezone(CHINA).date()
            elif iso:
                found = date(int(iso[1]), int(iso[2]), int(iso[3]))
            else:
                return None
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    if not EARLIEST <= found <= datetime.now(CHINA).date() + timedelta(days=1):
        return None
    return found.isoformat()


def excerpt(value, limit=MAX_EXCERPT):
    """(single-line text, clipped) with links, contacts and mentions masked; (None, False) if empty."""
    text = content.clean(value, 10 ** 6)
    if not text:
        return None, False
    for pattern in _MASKS:
        text = pattern.sub("＊", text)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text, False
    cut = text[:limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:，；：、") + "…", True


def summary(value):
    return excerpt(value, MAX_SUMMARY)[0]


def title(value):
    return excerpt(value, MAX_TITLE)[0]


def blocks(value, *, markdown=False):
    """Non-empty lines of raw text in order as ("text" | "quote", line).

    With markdown, lines starting with `>` are "quote" and consecutive quote lines merge into one
    block. A line right after a quote without a blank line stays the writer's own words, although
    markdown would render it inside the quote: people usually mean it as their reply. Links keep
    their label, emphasis marks are dropped and the `>!spoiler!<` syntax is not a quote.
    """
    if not isinstance(value, str):
        return []
    out, joined = [], False
    for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not line.strip():
            joined = False
            continue
        quoting = bool(markdown and _QUOTE.match(line))
        if markdown:
            line = _MD_LINK.sub(r"\1", _QUOTE_MARKS.sub("", line) if quoting else line)
            line = _MD_ESCAPE.sub(r"\1", _MD_MARK.sub("", _MD_LEAD.sub("", line)))
        kind = "quote" if quoting else "text"
        if re.search(r"\w", line):  # Skip rules such as *** and lines without any word.
            if kind == "quote" and joined and out and out[-1][0] == "quote":
                out[-1] = ("quote", out[-1][1] + " " + line.strip())
            else:
                out.append((kind, line.strip()))
        joined = True
    return out


def flatten(value, *, markdown=False):
    """(own words as one line, whether quoted lines were left out)."""
    parts = blocks(value, markdown=markdown)
    own = " ".join(line for kind, line in parts if kind == "text")
    return own, any(kind == "quote" for kind, _ in parts)


def removed(value):
    return isinstance(value, str) and value.strip() in REMOVED


# ── items ─────────────────────────────────────────────────────────────────────

def item(url, scope, key, **fields):
    """One result item. Unknown field names are a programming error; None and False are left out."""
    unknown = set(fields) - set(_ITEM_ORDER)
    if unknown:
        raise ValueError("未知的条目字段 " + ", ".join(sorted(unknown)))
    out = {"url": url, "scope": scope, "key": key}
    for name in _ITEM_ORDER:
        value = fields.get(name)
        if value is not None and value is not False:
            out[name] = value
    return out


def post_items(url, key, value, *, markdown=False, title=None, date=None, cites=None):
    """Excerpts of the first POST_EXCERPTS paragraphs of a post. Quoted paragraphs become `quote`."""
    items = []
    for kind, line in blocks(value, markdown=markdown)[:POST_EXCERPTS]:
        text, clipped = excerpt(line)
        if text:
            items.append(item(url, "body", key, title=title, date=date,
                              part="post" if kind == "text" else "quote", excerpt=text,
                              cites=cites if kind == "text" else None, clipped=clipped))
    return items


def select(entries, limit):
    """Keep at most `limit` discussion entries and report whether any were left out.

    The post author's replies go first, then shallow replies before deep ones. The kept entries
    stay in page order so every reply still follows what it answers.
    """
    def rank(i):
        depth = entries[i].get("depth")
        return entries[i]["part"] != "author_reply", depth if depth is not None else MAX_DEPTH, i
    chosen = set(sorted(range(len(entries)), key=rank)[:limit])
    return [e for i, e in enumerate(entries) if i in chosen], len(entries) > limit


def add(missing, *names):
    for name in names:
        content.add_missing(missing, name)


# ── tool output and host material ─────────────────────────────────────────────

def rows(data, label):
    """Rows of one successful OpenCLI call. An error envelope never reads as zero results."""
    if isinstance(data, dict):
        if data.get("ok") is False or "error" in data:
            raise ValueError("这是 OpenCLI 的错误输出，不是结果")
        if data.get("ok") is True and "data" in data:
            data = data["data"]
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError(f"OpenCLI {label} 的结果须为对象数组")
    return data


def search_material(data, resolve, limit, *, titled, clean_excerpt=None):
    """Normalize a supplied search result once per canonical post, in input order."""
    rows, truncated = content.material(data, "search")
    posts, missing = {}, []
    for row in rows:
        if len(posts) >= limit:
            break
        try:
            ref = resolve(row.get("url"))
        except ValueError:
            add(missing, "original_url")
            continue
        key = ref["key"]
        if key in posts:
            continue
        text = row.get("excerpt")
        if clean_excerpt and isinstance(text, str):
            text = clean_excerpt(text)
        posts[key] = item(ref["url"], "summary", key, title=title(row.get("title")) if titled else None,
                          excerpt=summary(text), date=day(row.get("date")))
    if truncated:
        add(missing, "results")
    return list(posts.values()), missing


def read_material(data, target, resolve, limit, *, titled):
    """(items, missing) from one thread a host browser read or a user pasted.

    `target` is the resolved target. `read` lists the parts read in full ("full_text", "comments")
    and anything not listed is reported missing. `unread` lists media or links that were seen but
    not opened. Excerpts are strings (post text) or {"part", "text", "depth", "origin", "date"}.
    """
    page = content.checked_page(target, data, resolve, _READ_KEYS)
    lists = {}
    for name, allowed in (("excerpts", None), ("read", READ_PARTS), ("unread", UNREAD_PARTS)):
        value = data.get(name, [])
        if not isinstance(value, list) or (allowed and not all(v in allowed for v in value)):
            raise ValueError(f"{name} 须为数组" + (f"，取值只能是 {'、'.join(allowed)}" if allowed else ""))
        lists[name] = value
    heading = title(data.get("title")) if titled else None
    posted = day(data.get("date"))
    items, seen, counts = [], set(), {"discussion": 0, "other": 0}
    for raw in lists["excerpts"]:
        entry = _material_excerpt(raw, resolve, page)
        group = "discussion" if entry["part"] in DISCUSSION else "other"
        counts[group] += 1
        if (entry["part"], entry["excerpt"], entry.get("origin")) in seen:
            continue
        seen.add((entry["part"], entry["excerpt"], entry.get("origin")))
        if entry["part"] == "post":
            entry["date"] = posted
        items.append(item(page["url"], "body", page["key"], title=heading, **entry))
    if counts["discussion"] > limit or counts["other"] > MATERIAL_EXCERPTS:
        raise ValueError(f"最多交回 {limit} 条评论摘录和 {MATERIAL_EXCERPTS} 条正文、转引或上文摘录")
    missing = []
    if not any(i["part"] == "post" for i in items):
        add(missing, "body")
    if titled and not heading:
        add(missing, "title")
    if not posted:
        add(missing, "date")
    add(missing, *(p for p in READ_PARTS if p not in lists["read"]), *lists["unread"])
    return items, missing


def _material_excerpt(raw, resolve, page):
    if isinstance(raw, str):
        raw = {"part": "post", "text": raw}
    if not isinstance(raw, dict):
        raise ValueError("excerpts 的每一项须为字符串或对象")
    extra = sorted(set(map(str, raw)) - set(_EXCERPT_KEYS))
    if extra:
        raise ValueError("摘录只接受 " + "、".join(_EXCERPT_KEYS) + "，多余字段 " + ", ".join(extra))
    part, text = raw.get("part", "post"), raw.get("text")
    if part not in PARTS:
        raise ValueError("part 只能是 " + "、".join(PARTS))
    if not isinstance(text, str) or not text.strip():
        raise ValueError("摘录的 text 须为非空字符串")
    if len(" ".join(text.split())) > MAX_EXCERPT:
        raise ValueError(f"每条摘录不超过 {MAX_EXCERPT} 字，只摘必要短句")
    entry = {"part": part, "excerpt": excerpt(text)[0]}
    if not entry["excerpt"]:
        raise ValueError("摘录在去掉链接和联系方式后为空")
    depth = raw.get("depth")
    if depth is not None:
        if part not in DISCUSSION or type(depth) is not int or not 0 <= depth <= MAX_DEPTH:
            raise ValueError(f"depth 只用于评论，须为 0 到 {MAX_DEPTH} 的整数，顶层评论为 0")
        entry["depth"] = depth
    if raw.get("origin") is not None:
        if part == "post":
            raise ValueError("正文摘录不需要 origin")
        origin = resolve(raw["origin"])
        if origin["key"] != page["key"]:
            entry["origin"] = origin["url"]
    if raw.get("date") is not None:
        if part == "post" or not isinstance(raw["date"], str):
            raise ValueError("摘录的 date 只用于转引、上文和评论，须为字符串；正文日期写在外层 date")
        entry["date"] = day(raw["date"])
    return entry


# ── errors ────────────────────────────────────────────────────────────────────

def error_code(data, exit_code=0):
    """Refine an OpenCLI failure from its code and message metadata, never from page text.

    Returns a code from core.platforms BLOCK or FAIL, or None to leave the generic mapping in
    place. X reports HTTP 401/403/429 as COMMAND_EXEC with the status in the message, and Reddit
    reports an inaccessible post as EMPTY_RESULT. The raw message itself is never returned.
    """
    raw = data.get("error") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return None
    code = str(raw.get("code") or "")
    detail = " ".join(str(raw.get(k) or "") for k in ("message", "hint", "help"))
    if re.search(r"(?i)blocked by network security|network-security filter", detail):
        return "ACCESS_RESTRICTED"
    if code not in ("COMMAND_EXEC", "EMPTY_RESULT", "UNKNOWN"):
        return None
    status = _HTTP.search(detail)
    status = int(status[1]) if status else None
    if status == 429 or re.search(r"(?i)rate[- ]?limit", detail):
        return "RATE_LIMITED"
    return {401: "NEED_LOGIN", 403: "ACCESS_RESTRICTED", 404: "NOT_FOUND"}.get(status)
