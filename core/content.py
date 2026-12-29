"""Shared helpers for article summaries, small excerpts and original-page verification."""

import html
import re

MAX_TITLE, MAX_SUMMARY, MAX_EXCERPT, MAX_EXCERPTS = 80, 120, 140, 10
QUERY_LENGTH = (2, 100)
_ROW_FIELDS = ("url", "title", "excerpt", "date")
_READ_FIELDS = ("url", "title", "date", "excerpts", "truncated")
_CONTROL = re.compile("[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2028\u2029\u2060-\u2064\ufeff]")
_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
# Links, e-mail, contact handles, mentions, phone and ID numbers are masked in everything returned.
_PERSONAL = (
    re.compile(r"(?i)(?:https?://|www\.)\S+"),
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    re.compile(r"(?i)(?:微信|v信|vx|wx|wechat|weixin|qq|扣扣|电话|手机|(?<![a-z])(?:tel(?:ephone)?|phone)(?![a-z]))"
               r"\s*号?\s*[:：]?\s*"
               r"[A-Za-z0-9_-]{5,}"),
    re.compile(r"@[^\s@,，。:：;；!！?？]{1,30}"),
    re.compile(r"\d{8,}|1\d{2}[ .-]\d{4}[ .-]\d{4}|\d{3,4}-\d{7,8}"),
)


def clean(value, limit):
    """Single-line plain text with personal details masked and clipped, or None."""
    if not isinstance(value, str):
        return None
    text = _TAG.sub(" ", html.unescape(_TAG.sub(" ", value)))
    text = " ".join(_CONTROL.sub(" ", text).split())
    for pattern in _PERSONAL:
        text = pattern.sub("＊", text)
    if len(text) > limit:
        text = text[:limit - 1].rstrip() + "…"
    return text or None


def _excerpt(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("excerpts 须为非空字符串数组")
    if len(" ".join(value.split())) > MAX_EXCERPT:
        raise ValueError(f"每条摘录不超过 {MAX_EXCERPT} 字，只摘必要短句")
    return clean(value, MAX_EXCERPT)


def pick(row, *names):
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    return None


def add_missing(missing, name):
    if name not in missing:
        missing.append(name)


def query(value, minimum=QUERY_LENGTH[0], maximum=QUERY_LENGTH[1]):
    if not isinstance(value, str) or value != value.strip() or not minimum <= len(value) <= maximum:
        raise ValueError(f"query 须为 {minimum} 到 {maximum} 字、首尾无空白的字符串")
    if value.startswith("-") or _CONTROL.search(value):
        raise ValueError("query 不能以 - 开头，也不能含控制或隐藏字符")
    if any(pattern.search(value) for pattern in _PERSONAL):
        raise ValueError("query 含链接、联系方式、提及或长串号码，不发往外部搜索")
    return value


def material(data, action):
    """Rows and the truncated flag from host-provided or manually supplied material."""
    if isinstance(data, dict):
        extra = sorted(set(map(str, data)) - {"items", "truncated"})
        if extra or not isinstance(data.get("items"), list):
            raise ValueError(f"{action} 材料须为 {{items, truncated}}，多余字段 {', '.join(extra)}")
        truncated = data.get("truncated", False)
        if type(truncated) is not bool:
            raise ValueError("truncated 须为布尔值")
        rows = data["items"]
    elif isinstance(data, list):
        rows, truncated = data, False
    else:
        raise ValueError(f"{action} 材料须为对象或数组")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("材料条目须为对象")
        extra = sorted(set(map(str, row)) - set(_ROW_FIELDS))
        if extra:
            raise ValueError("材料条目只接受 url、title、excerpt、date，多余字段 " + ", ".join(extra))
    return rows, truncated


def checked_page(target, data, resolve, fields):
    """Validate the material and confirm the opened page matches the requested target."""
    if not isinstance(data, dict):
        raise ValueError("read 材料须为对象")
    extra = sorted(set(map(str, data)) - set(fields))
    if extra:
        raise ValueError("read 材料只接受 " + "、".join(fields) + "，多余字段 " + ", ".join(extra))
    if "url" not in data:
        raise ValueError("read 材料须写明实际打开的页面地址 url")
    page = resolve(data["url"])
    if page["key"] != target["key"]:
        raise ValueError("实际打开的页面与目标不一致，不能当作已核对原文")
    for name in ("title", "date"):
        if data.get(name) is not None and not isinstance(data[name], str):
            raise ValueError(name + " 须为字符串或 null")
    return page


def read_page(target, data, resolve, day_of):
    page = checked_page(target, data, resolve, _READ_FIELDS)
    excerpts, truncated = data.get("excerpts", []), data.get("truncated", False)
    if not isinstance(excerpts, list) or len(excerpts) > MAX_EXCERPTS or type(truncated) is not bool:
        raise ValueError(f"excerpts 须为至多 {MAX_EXCERPTS} 条的数组，truncated 须为布尔值")
    quotes = []
    for value in map(_excerpt, excerpts):
        if value and value not in quotes:
            quotes.append(value)
    base = {"url": page["url"], "scope": "body", "key": page["key"]}
    title, day = clean(data.get("title"), MAX_TITLE), day_of(data.get("date"))
    if title:
        base["title"] = title
    if day:
        base["date"] = day
    missing = [name for name, gap in (("body", not quotes), ("title", not title), ("date", not day),
                                      ("full_text", truncated)) if gap]
    return [dict(base, excerpt=q) for q in quotes], missing
