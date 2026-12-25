"""Collect search-bot replies from the user's own Telegram group, and read public posts anonymously.

Search bots answer people, not other bots, so the user sends the keyword and this source only
collects what came back. It never sends a message, joins a chat or signs in to a personal account.
"""

import re
from urllib.parse import urlsplit

from core import content, web_search
from sources.telegram.reader import ENGINES, BotInbox, PostPage

ACTIONS = ("search", "read")
SCOPE = {"search": "summary", "read": "body"}
BOT, WEB = "telegram-bot", "telegram-web"
OPTIONAL_READERS = {BOT: BotInbox(), WEB: PostPage()}
PAGED_PATHS = {("search", BOT)}
# One page from each bot is about 25 rows together. Leave room for the pages a user turned by hand.
DEFAULT_LIMIT, MAX_LIMIT, MAX_BODY, MAX_LINKS = 60, 100, 4096, 10
KINDS = ("channel", "group", "post")
# Bots mark organic rows with a type icon. Paid rows use other marks (🥇 💎 ✅ 🆗 赞助商).
_ICON = re.compile("(📢|👥|🎬|▶|🏞|🖼|🎧|💬|📁|📎|📱)\ufe0f?")
_NEXT = re.compile("下一页|^➡\ufe0f?$")  # Later pages shorten the button to an arrow.
_POST = re.compile(r"(?:/s)?/([A-Za-z][A-Za-z0-9_]{3,31})(?:/[1-9][0-9]{0,9})?/([1-9][0-9]{0,9})/?")
_CHAT = re.compile(r"/([A-Za-z][A-Za-z0-9_]{3,31})/?")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}\+00:00)?")
DESCRIBE = {
    "example": {"search": {"query": "Claude Code"}, "read": {"target": "https://t.me/example_channel/123"}},
    "paths": {BOT: {"login": "none", "account": "credential",
                    "note": "用户先在自己的搜索群里发同一个关键词。只收回复，不代发、不翻页"},
              WEB: {"login": "none", "account": "none", "note": "匿名读公开帖子的网页预览"}},
    "about": {"search": "收快搜和 SOSO 对该关键词的回复，去掉广告并合并重复链接。标题只是线索，不算读过原帖。",
              "read": "读一条公开帖子的文字和文内链接。不读图片、视频、评论和私密群。"},
}


def describe_params(action):
    if action == "search":
        return {"query": {"type": "string", "required": True, "min_length": content.QUERY_LENGTH[0],
                          "max_length": content.QUERY_LENGTH[1], "means": "和用户在搜索群里发的关键词一致"},
                "limit": {"type": "integer", "required": False, "default": DEFAULT_LIMIT, "min": 1,
                          "max": MAX_LIMIT, "means": "去广告、去重后最多保留的结果条数"}}
    if action == "read":
        return {"target": {"type": "string", "required": True, "means": "公开帖子链接 https://t.me/频道/编号"}}
    raise ValueError("未知的 Telegram 动作")


def resolve(url):
    """Canonical link of a public post, channel or group. Invites, bots and app links raise ValueError."""
    parts = urlsplit(url) if isinstance(url, str) and url.isprintable() else None
    if parts and parts.scheme in ("http", "https") and parts.netloc.lower() in ("t.me", "www.t.me"):
        post, chat = _POST.fullmatch(parts.path), _CHAT.fullmatch(parts.path)
        found = post or (chat if not parts.query else None)
        if found and not found[1].lower().endswith("bot"):
            path = "/".join(found.groups())
            return {"key": "telegram:" + path.lower(), "url": "https://t.me/" + path, "post": bool(post)}
    raise ValueError("需要 Telegram 公开频道、群组或帖子的链接")


def canonical_input(action, params):
    if not isinstance(params, dict) or params.keys() - describe_params(action).keys():
        raise ValueError("Telegram 查询含不支持的参数")
    if action == "read":
        ref = resolve(params.get("target"))
        if not ref["post"]:
            raise ValueError("只读单条公开帖子，请提供 https://t.me/频道/编号")
        return {"target": ref["url"]}
    p = {"limit": DEFAULT_LIMIT, **params}
    if type(p["limit"]) is not int or not 1 <= p["limit"] <= MAX_LIMIT:
        raise ValueError(f"limit 须为 1 到 {MAX_LIMIT} 的整数")
    if web_search.contains_secret(content.query(p.get("query"))):
        raise ValueError("搜索词不能包含凭据")
    return p


_params = canonical_input


def routes(action, params):
    p = canonical_input(action, params)
    if action == "read":
        return [{"via": WEB, "open": p["target"]}]
    return [{"via": BOT, "params": {"query": p["query"]},
             "ask_user": f"请在 Telegram 搜索群里发送：{p['query']}"}]


# ── search replies ───────────────────────────────────────────────────────────

def _rows(message):
    """Yield (line, item) for each linked line, item None for ads. Offsets count UTF-16 units."""
    raw = message["text"].encode("utf-16-le")
    links = [(e["offset"], e["length"], e["url"]) for e in message.get("entities", ())
             if e.get("type") == "text_link"]
    start = 0
    for line in message["text"].split("\n"):
        end = start + len(line.encode("utf-16-le")) // 2
        inside = [link for link in links if start <= link[0] < end]
        start = end + 1
        # A line with several links is the trending list, one without links is a caption.
        if len(inside) != 1:
            continue
        icon = _ICON.match(line)
        if not icon:
            yield line, None
            continue
        offset, length, url = inside[0]
        title = content.clean(raw[offset * 2:(offset + length) * 2].decode("utf-16-le"), content.MAX_SUMMARY)
        try:
            ref = resolve(url)
        except ValueError:  # Mini apps, bot deep links and private invites.
            yield line, None
            continue
        if title:
            kind = "post" if ref["post"] else "group" if icon[1] == "👥" else "channel"
            yield line, {"key": ref["key"], "url": ref["url"], "title": title, "kind": kind, "scope": "summary"}


def _collect(messages, limit):
    items, engines, ads, more, over = {}, [], set(), {}, False
    for message in messages:
        engine = ENGINES[message["from"]["username"].lower()]
        if engine not in engines:
            engines.append(engine)
        # Paging edits the same message, so only its latest buttons say whether more is left.
        more[message["message_id"]] = any(
            _NEXT.search(button.get("text", "")) for row in message.get("reply_markup", {}).get("inline_keyboard", ())
            for button in row)
        for line, item in _rows(message):
            if not item:
                ads.add(line)
            elif item["key"] in items:
                if engine not in items[item["key"]]["found_by"]:
                    items[item["key"]]["found_by"].append(engine)
            elif len(items) == limit:
                over = True
            else:
                items[item["key"]] = dict(item, found_by=[engine])
    return {"items": list(items.values()), "engines": engines, "ads": len(ads), "over": over,
            "more": any(more.values())}


def _material(data):
    rows, truncated = content.material(data, "search")
    items = {}
    for row in rows:
        ref, title = resolve(row.get("url")), content.clean(row.get("title"), content.MAX_SUMMARY)
        if not title:
            raise ValueError("每条结果须有标题")
        items.setdefault(ref["key"], {"key": ref["key"], "url": ref["url"], "title": title,
                                      "kind": "post" if ref["post"] else "channel", "scope": "summary"})
    return {"items": list(items.values()), "over": False, "more": truncated}


def _body(params, data):
    lines = [content.clean(line, MAX_BODY) for line in str(data.get("text") or "").split("\n")]
    text = "\n".join(line for line in lines if line)
    missing = [name for name, gap in (("body", not text), ("media", data.get("media") is True),
                                      ("full_text", len(text) > MAX_BODY)) if gap]
    ref = resolve(params["target"])
    item = {"key": ref["key"], "url": ref["url"], "scope": "body", "text": text[:MAX_BODY].rstrip()}
    if _TIME.fullmatch(str(data.get("date"))):
        item["date"] = data["date"]
    else:
        missing.append("date")
    links = []
    for url in data.get("links") or ():
        try:
            # Keep outside sources and Telegram posts. Channel and bot links are mostly promotion.
            link = web_search.canonical_url(url)
            if urlsplit(link).netloc.endswith("t.me"):
                ref = resolve(url)
                link = ref["url"] if ref["post"] else None
        except ValueError:
            continue
        if link and link not in links and link != item["url"]:
            links.append(link)
    if links:
        item["links"] = links[:MAX_LINKS]
    try:
        item["origin"] = resolve(data.get("origin"))["url"]
    except ValueError:
        pass
    return {"items": [item] if text or data.get("media") else [], "missing": missing}


def prepare_read(action, params, data, via):
    if not isinstance(data, dict) or data.get("error") or data == {"empty": True}:
        return data
    p = canonical_input(action, params)
    if action == "read":
        return _body(p, data)
    if via == "manual":
        out = _material(data)
        out["over"] = len(out["items"]) > p["limit"]
        out["items"] = out["items"][:p["limit"]]
    else:
        out = dict(_collect(data["replies"], p["limit"]), asked_at=data["asked_at"])
    return dict(out, missing=["search"] if out["over"] or out["more"] else [])


def read_metadata(data):
    if "engines" not in data:
        return {}
    return {"collected": {"asked_at": data["asked_at"], "engines": data["engines"], "ads_dropped": data["ads"]}}


def parse(action, params, data, via):
    return data["items"], data["missing"]


def stop_reason(action, via, data, result):
    if (action, via) in PAGED_PATHS:
        return "user_limit" if data["over"] else "tool_limit" if data["more"] else None
    return "user_limit" if data.get("over") else None


def validate_receipt(raw):
    action, items, missing = raw["action"], raw["items"], set(raw["missing"])
    allowed = {"search"} if action == "search" else {"read", "body", "media", "full_text", "date"}
    if not missing <= allowed or len(missing) != len(raw["missing"]):
        raise ValueError("未知的 Telegram 缺项")
    if "collected" in raw:
        info = raw["collected"]
        if (action != "search" or raw["via"] != [BOT] or not isinstance(info, dict)
                or info.keys() != {"asked_at", "engines", "ads_dropped"}
                or not isinstance(info["asked_at"], str) or not _TIME.fullmatch(info["asked_at"])
                or not isinstance(info["engines"], list) or not info["engines"]
                or not set(info["engines"]) <= set(ENGINES.values())
                or type(info["ads_dropped"]) is not int or info["ads_dropped"] < 0):
            raise ValueError("无效的 Telegram 收取说明")
    if action == "read" and len(items) > 1:
        raise ValueError("一次只读一条帖子")
    seen = set()
    for item in items:
        ref = resolve(item.get("url"))
        if (ref["key"], ref["url"], SCOPE[action]) != (item.get("key"), item["url"], item.get("scope")):
            raise ValueError("Telegram 条目须使用规范链接")
        if ref["key"] in seen:
            raise ValueError("重复的 Telegram 条目")
        seen.add(ref["key"])
        if action == "read":
            _check_body(raw["input"]["target"], item, missing)
        else:
            _check_result(raw["via"], ref, item)


def _check_result(via, ref, item):
    fields = {"key", "url", "title", "kind", "scope"}
    if via == [BOT]:
        fields.add("found_by")
        found = item.get("found_by")
        if not isinstance(found, list) or not found or not set(found) <= set(ENGINES.values()):
            raise ValueError("搜索结果缺少来源机器人")
    if (item.keys() != fields or item["kind"] not in KINDS or ref["post"] != (item["kind"] == "post")
            or not item["title"] or content.clean(item["title"], content.MAX_SUMMARY) != item["title"]):
        raise ValueError("搜索结果含未校验的内容")


def _check_body(target, item, missing):
    text = item.get("text")
    if item["url"] != target or item.keys() - {"key", "url", "scope", "text", "date", "links", "origin"}:
        raise ValueError("读到的帖子与目标不一致，或含未校验的内容")
    if (not isinstance(text, str) or len(text) > MAX_BODY or bool(text) == ("body" in missing)
            or any(content.clean(line, MAX_BODY) != line for line in text.split("\n") if line)):
        raise ValueError("帖子正文未经整理")
    if ("date" in item) == ("date" in missing) or "date" in item and not _TIME.fullmatch(str(item["date"])):
        raise ValueError("帖子日期无效")
    links = item.get("links", [])
    if (not isinstance(links, list) or len(links) > MAX_LINKS
            or any(web_search.canonical_url(link) != link for link in links)
            or "origin" in item and resolve(item["origin"])["url"] != item["origin"]):
        raise ValueError("帖子里的链接未经整理")
