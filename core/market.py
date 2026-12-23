"""Shared checks for marketplace sources: inputs, item links, prices, text hygiene, material.

Python 3.9 standard library only. Nothing here opens a connection or runs a tool. Hosts,
commands and field mapping of each platform live in sources/<name>/adapter.py. Tool errors,
blocks, timing and receipts are handled by the caller around `routes` and `parse`.

Every adapter reports what it read as parts. A part rule is one of:
  "list"            the list was read in full (search results, reviews, variants)
  "declared"        only the host can confirm it, e.g. it opened the negative-review filter
  ("field", name)   the part was read and the single item carries `name`
  ("each", name)    every item carries `name`
"""

import math
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, urlsplit

from core.coverage import DEFAULT_LIMIT

MAX_QUERY = 60
MAX_ITEMS = 60
VIAS = ("opencli", "host.browser", "manual")
SCOPES = ("card", "detail", "sku", "review")
# Present even when unknown, so null reads as "not read" and never as zero.
ALWAYS = {"card": ("price",), "detail": ("price",), "sku": ("price",), "review": ("date",)}

_ID = re.compile(r"[1-9][0-9]{4,19}")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CITY = re.compile(r"[\u4e00-\u9fff]{2,12}")
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2028\u2029"
                      "\u2060-\u2064\ufeff]")
_PRICE = re.compile(r"[¥￥]?\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,9})(?:\.([0-9]{1,2}))?\s*(万)?")
_ASCII_WORD = r"(?<![A-Za-z])(?:{})(?![A-Za-z])"
_SENSITIVE = (
    (re.compile(r"[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"), "邮箱"),
    # ASCII lookarounds instead of \b: a domain glued to Chinese text has no word boundary.
    (re.compile(r"(?i)(?:https?|ftp)://[^\s，。]+|(?<![a-z0-9-])www\.[^\s，。]+"
                r"|[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|cn|net|hk|tw|cc|top|me)(?![a-z0-9-])"
                r"(?:/[^\s，。]*)?"),
     "链接"),
    (re.compile(r"@[^\s@，。,]{1,30}"), "账号提及"),
    (re.compile(r"(?<![0-9])(?:\+?86[ -]?)?1[3-9][0-9](?:[ -]?[0-9]{4}){2}(?![0-9])"), "手机号"),
    (re.compile(r"(?<![0-9])0[0-9]{2,3}-[0-9]{7,8}(?![0-9])"), "电话"),
    (re.compile(r"(?i)(?:微信|v信|威信|薇信|扣扣|" + _ASCII_WORD.format("vx|wx|weixin|wechat|qq")
                + r")\s*号?\s*[:：]?\s*[A-Za-z0-9_-]{5,}"), "联系方式"),
    (re.compile(r"(?i)(?:电话|手机|座机|" + _ASCII_WORD.format("tel|phone")
                + r")\s*号?\s*[:：]?\s*\+?[0-9][0-9 -]{6,}"), "联系方式"),
)
# Order, ID-card and account numbers in buyer or seller text. Not applied to titles or specs,
# where model numbers and barcodes are product facts.
_LONG_DIGITS = (re.compile(r"[0-9]{11,}"), "长串号码")


# ── parameters ────────────────────────────────────────────────────────────────

def param_names(action):
    if action == "cart":
        return ("limit",)
    return ("query" if action == "search" else "target", "limit")


def check_params(action, params, *, actions, limits, city_actions=()):
    """Validate one call's inputs and return {query? | target?, city?, limit?}.

    `limits` maps each action to its upstream maximum, or None when the action reads one
    item. A limit passed to such an action is range-checked and then has no effect. Any
    other key the action cannot use raises ValueError instead of being ignored.
    """
    if action not in actions:
        raise ValueError(f"不支持的动作 {action!r}，只允许 {', '.join(actions)}")
    if not isinstance(params, dict):
        raise ValueError("params 须为字典")
    given = {key: value for key, value in params.items() if value is not None}
    allowed = set(param_names(action))
    if action in city_actions:
        allowed.add("city")
    extra = set(given) - allowed
    if extra:
        raise ValueError(f"{action} 不接受参数 {', '.join(sorted(map(str, extra)))}")
    out = {}
    if action == "search":
        if "query" not in given:
            raise ValueError("search 需要 query")
        out["query"] = check_query(given["query"])
    elif "target" in allowed:
        if "target" not in given:
            raise ValueError(f"{action} 需要 target（商品 ID 或链接）")
        out["target"] = given["target"]
    if "city" in given:
        out["city"] = check_city(given["city"])
    limit = check_limit(given.get("limit", DEFAULT_LIMIT), limits[action] or MAX_ITEMS)
    if limits[action]:
        out["limit"] = limit
    return out


def check_query(value):
    if not isinstance(value, str) or _CONTROL.search(value) or re.search(r"[\t\n\r]", value):
        raise ValueError("query 须为单行且不含控制字符的文本")
    query = re.sub(r"\s+", " ", value).strip()
    if not query or len(query) > MAX_QUERY:
        raise ValueError(f"query 须为 1 到 {MAX_QUERY} 字")
    if query.startswith("-"):
        raise ValueError("query 不能以 - 开头")
    reason = sensitive_reason(query)
    if reason:
        raise ValueError(f"query 含{reason}。商品链接请用 target，个人信息不要发给平台")
    return query


def check_city(value):
    if not isinstance(value, str) or not _CITY.fullmatch(value):
        raise ValueError("city 须为 2 到 12 个汉字的城市名，例如 深圳")
    return value


def check_limit(value, maximum):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}", value):
        value = int(value)
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"limit 须为 1 到 {maximum} 的整数")
    return value


def check_via(via):
    if via not in VIAS:
        raise ValueError(f"via 只能是 {', '.join(VIAS)}")
    return via


# ── identifiers and links ─────────────────────────────────────────────────────

def bare_id(value):
    """True for an int or a digit-only string, which `numeric_id` then validates."""
    return (isinstance(value, int) and not isinstance(value, bool)) or (
        isinstance(value, str) and re.fullmatch(r"\s*[0-9]+\s*", value) is not None)


def numeric_id(value, where="商品 ID"):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not _ID.fullmatch(value.strip()):
        raise ValueError(f"{where} 须为 5 到 20 位数字")
    return value.strip()


def link(value, where="target"):
    """Split an http(s) link into (host, path, {name: [values]}).

    Credentials, ports, whitespace, backslashes and non-ASCII text are refused, so a
    lookalike such as https://item.taobao.com@example.test/ never reaches host matching.
    """
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ValueError(f"{where} 须为商品 ID 或链接")
    if not re.fullmatch(r"[\x21-\x7e]+", value) or "\\" in value:
        raise ValueError(f"{where} 含空白、反斜杠或非 ASCII 字符")
    parts = urlsplit(value)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{where} 只接受 http(s) 商品链接或数字 ID")
    if "@" in parts.netloc or ":" in parts.netloc:
        raise ValueError(f"{where} 不能带账号或端口")
    query = {}
    for name, item in parse_qsl(parts.query, keep_blank_values=True):
        query.setdefault(name, []).append(item)
    return parts.netloc.lower().rstrip("."), parts.path, query


def query_id(query, name="id", where="链接"):
    values = query.get(name, [])
    if len(values) != 1:
        raise ValueError(f"{where} 须恰好带一个 {name} 参数")
    return numeric_id(values[0], f"{where} 中的 {name}")


# ── values ────────────────────────────────────────────────────────────────────

def sensitive_reason(text, excerpt=False):
    """Name the first kind of personal or transport detail in text, else None."""
    for pattern, label in _SENSITIVE + ((_LONG_DIGITS,) if excerpt else ()):
        if pattern.search(text):
            return label
    return None


def text(value, limit, *, strict, where="text", excerpt=False):
    """Flatten whitespace. Tool output is masked and clipped; host material must be clean.

    `excerpt` marks buyer or seller prose, where long digit runs are treated as personal.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        if strict:
            raise ValueError(f"{where} 须为文本")
        return None
    raw = str(value)
    if strict and _CONTROL.search(raw):
        raise ValueError(f"{where} 含控制或隐藏字符")
    # Angle brackets become full-width so no consumer mistakes page text for markup.
    raw = raw.replace("<", "＜").replace(">", "＞")
    flat = re.sub(r"\s+", " ", _CONTROL.sub(" ", raw)).strip()
    if not flat:
        if strict:
            raise ValueError(f"{where} 为空，未读到请填 null")
        return None
    patterns = _SENSITIVE + ((_LONG_DIGITS,) if excerpt else ())
    if strict:
        if len(flat) > limit:
            raise ValueError(f"{where} 超过 {limit} 字，只摘必要部分")
        reason = sensitive_reason(flat, excerpt)
        if reason:
            raise ValueError(f"{where} 含{reason}，请先删去")
        return flat
    for pattern, _ in patterns:
        flat = pattern.sub("＊", flat)
    return flat[:limit].strip() or None


def price(value, *, strict, where="price"):
    """Return yuan as a decimal string. Unknown, zero or malformed prices are None in tool
    output and an error in host material: an unread amount is null, never 0."""
    if value is None or (value == "" and not strict):
        return None
    wan = False
    try:
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, int):
            amount = Decimal(value)
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError
            amount = Decimal(repr(value))
            if amount.as_tuple().exponent < -2:
                raise ValueError
        elif isinstance(value, str):
            match = _PRICE.fullmatch(value.strip())
            if not match:
                raise ValueError
            amount = Decimal(match[1].replace(",", "") + ("." + match[2] if match[2] else ""))
            if match[3]:
                wan, amount = True, amount * 10000
        else:
            raise ValueError
    except (ValueError, InvalidOperation):
        if strict:
            raise ValueError(f"{where} 须为以元计的数字或十进制字符串，未读到填 null") from None
        return None
    if not 0 < amount < 10 ** 9:
        if strict:
            raise ValueError(f"{where} 须大于 0，未读到填 null，不能填 0")
        return None
    return format(amount.normalize(), "f") if wan else str(amount)


def specs(value, *, strict, where="specs"):
    """Text key-value pairs such as a parameter table. Nested values are not accepted."""
    if value is None:
        return None
    if not isinstance(value, dict):
        if strict:
            raise ValueError(f"{where} 须为文本键值对")
        return None
    out = {}
    for key, entry in value.items():
        name = text(key, 20, strict=strict, where=f"{where} 的键")
        entry = text(entry, 120, strict=strict, where=f"{where}.{name}")
        if not name or not entry:
            continue
        if len(out) == 40:
            if strict:
                raise ValueError(f"{where} 最多 40 项")
            break
        out[name] = entry
    return out or None


def day(value, *, strict, where="date"):
    """A page date as YYYY-MM-DD. Unreadable dates stay null, never the observation time."""
    if value is None or (value == "" and not strict):
        return None
    try:
        if not isinstance(value, str) or not _DAY.fullmatch(value):
            raise ValueError
        if date.fromisoformat(value).year < 2003:
            raise ValueError
    except ValueError:
        if strict:
            raise ValueError(f"{where} 须为 YYYY-MM-DD，看不清填 null") from None
        return None
    return value


def stock(value, *, strict, where="stock"):
    """A count, or short page text such as 有货 / 无货 in host material."""
    if value is None:
        return None
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
        return int(value)
    if strict:
        if isinstance(value, str):
            return text(value, 20, strict=True, where=where)
        raise ValueError(f"{where} 须为非负整数或简短文本")
    return None


def flag(value, *, strict, where="flag"):
    if value is None or isinstance(value, bool):
        return value
    if strict:
        raise ValueError(f"{where} 须为 true、false 或 null")
    return None


def convert(value, kind, *, strict, where):
    if kind == "price":
        return price(value, strict=strict, where=where)
    if kind == "specs":
        return specs(value, strict=strict, where=where)
    if kind == "date":
        return day(value, strict=strict, where=where)
    if kind == "stock":
        return stock(value, strict=strict, where=where)
    if kind == "flag":
        return flag(value, strict=strict, where=where)
    if kind == "id":
        return numeric_id(value, where) if strict else _soft_id(value)
    name, limit = kind
    return text(value, limit, strict=strict, where=where, excerpt=name == "excerpt")


def _soft_id(value):
    try:
        return numeric_id(value)
    except ValueError:
        return None


# ── items and parts ───────────────────────────────────────────────────────────

def item(item_id, url, scope, **fields):
    """Build an output item. Unknown optional fields are left out; ALWAYS keys stay as null."""
    if scope not in SCOPES:
        raise ValueError("scope 不认识")
    out = {"item_id": item_id, "url": url, "scope": scope}
    for key, value in fields.items():
        if value is not None or key in ALWAYS[scope]:
            out[key] = value
    for key in ALWAYS[scope]:
        out.setdefault(key, None)
    return out


def missing(parts, read, items):
    """Name each part not established by `read` and the items, in declaration order."""
    out = []
    for part, rule in parts.items():
        if rule == "list":
            ok = part in read and bool(items)
        elif rule == "declared":
            ok = part in read
        elif rule[0] == "field":
            ok = part in read and bool(items) and items[0].get(rule[1]) is not None
        else:
            ok = bool(items) and all(entry.get(rule[1]) is not None for entry in items)
        if not ok:
            out.append(part)
    return out


def rows(data):
    """OpenCLI rows after the caller removed any {ok, data} envelope."""
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError("OpenCLI 输出须为剥除包装后的对象数组")
    return data


def material(data, parts, *, fields, scope, resolve, expected=None, limit=None,
             list_part=None, required=()):
    """Check host-written material and return (read, [(item_id, row, values)]).

    Material is {"read": [...], "items": [...]}. `read` names the parts the host finished
    reading. {"empty": true} alone means the page itself showed no entries for a list action;
    the function then returns None. Without it an empty list is never a confirmed zero. Rows
    carry the output field names. Any other field, a foreign link or sensitive text raises
    ValueError.
    """
    if not isinstance(data, dict):
        raise ValueError("浏览器或人工材料须为对象 {read, items} 或 {empty: true}")
    if data.get("empty") is False:
        data = {key: value for key, value in data.items() if key != "empty"}
    if "empty" in data:
        if data != {"empty": True}:
            raise ValueError("明确无结果时材料只写 {\"empty\": true}")
        if list_part is None:
            raise ValueError("详情没有空结果。商品不存在或打不开时按失败报告")
        return None
    extra = set(data) - {"read", "items"}
    if extra:
        raise ValueError(f"材料含未知字段 {', '.join(sorted(map(str, extra)))}")
    read = data.get("read", [])
    if not isinstance(read, list) or not all(isinstance(p, str) for p in read) \
            or len(set(read)) != len(read):
        raise ValueError("read 须为不重复的部分名数组")
    if set(read) - set(parts):
        raise ValueError(f"read 只能取 {', '.join(parts)}")
    entries = data.get("items", [])
    if not isinstance(entries, list) or not all(isinstance(row, dict) for row in entries):
        raise ValueError("items 须为对象数组")
    if len(entries) > MAX_ITEMS:
        raise ValueError(f"items 最多 {MAX_ITEMS} 条")
    if not entries and list_part in read:
        raise ValueError(f"没有条目时不能声明已读 {list_part}。页面明确显示无结果时只交 {{\"empty\": true}}")
    if list_part is None and len(entries) > 1:
        raise ValueError("详情材料只能有一个条目")
    out = []
    for row in entries[:limit] if limit else entries:
        if row.get("scope") not in (None, scope):
            raise ValueError(f"条目 scope 须为 {scope}")
        extra = set(row) - set(fields) - {"scope"}
        if resolve is not None:
            extra -= {"item_id", "url"}
        if extra:
            raise ValueError(f"条目含不接受的字段 {', '.join(sorted(map(str, extra)))}")
        ident = identity(row, resolve, expected) if resolve is not None else None
        values = {name: convert(row.get(name), kind, strict=True, where=name)
                  for name, kind in fields.items() if row.get(name) is not None}
        absent = [name for name in required if values.get(name) is None]
        if absent:
            raise ValueError(f"{scope} 条目须有 {', '.join(absent)}")
        out.append((ident, row, values))
    return set(read), out


def listing_material(data, params, *, parts, scope, fields, resolve, canonical, prepare=None):
    """Validate all rows, then apply platform rules to the first card or detail per item ID."""
    checked = material(data, parts, fields=fields, scope=scope, resolve=resolve,
                       expected=params.get("item_id"), limit=params.get("limit"),
                       list_part="results" if scope == "card" else None,
                       required=("title",) if scope == "card" else ())
    if checked is None:
        return [], []
    read, rows = checked
    items, seen = [], set()
    for ident, _, values in rows:
        if ident in seen:
            continue
        seen.add(ident)
        if prepare is not None:
            values = prepare(values)
        items.append(item(ident, canonical(ident), scope, **values))
    return items, missing(parts, read, items)


def identity(row, resolve, expected=None):
    """The numeric ID a material row refers to. Its item_id and url must agree with the target."""
    found = []
    if row.get("item_id") is not None:
        found.append(numeric_id(row["item_id"], "item_id"))
    if row.get("url") is not None:
        found.append(resolve(row["url"]))
    if not found:
        if expected is None:
            raise ValueError("每个条目须有 item_id 或 url")
        return expected
    if len(set(found)) > 1:
        raise ValueError("条目的 item_id 与 url 不一致")
    if expected is not None and found[0] != expected:
        raise ValueError("条目的商品与 target 不一致")
    return found[0]
