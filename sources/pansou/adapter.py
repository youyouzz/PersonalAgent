"""Search shared cloud-drive links through a PanSou instance, and check whether one still opens.

PanSou (github.com/fish2018/pansou) searches public Telegram channels and site plugins and groups
the share links it finds by drive. This source only reads its JSON API. It never signs in to a
drive, saves a share, downloads a file or opens what a link points to.
"""

from datetime import datetime, timedelta, timezone
from itertools import zip_longest
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from core import content, web_search
from sources.pansou.client import ERROR_CODES, Instance, TRANSIENT as RETRY_CODES, search_groups

ACTIONS = ("search", "check")
SCOPE = {"search": "summary", "check": "status"}
VIA = "pansou-api"
OPTIONAL_READERS = {VIA: Instance()}
EMPTY_PATHS = {("search", VIA)}
RETRY_PATHS = {(action, VIA) for action in ACTIONS}
FOLLOWUP_PATHS = {("search", VIA)}
DEFAULT_LIMIT, MAX_LIMIT = 20, 50
# PanSou's own type names, in the order results are taken. Magnet and ed2k links are downloads,
# not shared drives, and are never asked for.
DRIVES = {"quark": "夸克", "baidu": "百度", "aliyun": "阿里云盘", "uc": "UC", "xunlei": "迅雷",
          "tianyi": "天翼", "115": "115", "123": "123", "pikpak": "PikPak", "mobile": "移动云盘",
          "guangya": "光鸭"}
CHECKABLE = ("quark", "baidu", "aliyun", "uc", "xunlei", "tianyi", "115", "123", "mobile")
STATES = {"ok": "有效", "bad": "失效", "locked": "需要提取码或提取码不对",
          "unsupported": "该网盘暂不能检测", "uncertain": "检测结果不确定"}
UNSETTLED = {"unsupported", "uncertain"}
EXTRA_PARAMS = {"disk": tuple(DRIVES), "code": None}
_ID = "([A-Za-z0-9_-]{4,64})"
# host pattern -> (drive, path pattern, canonical host or None to keep the observed one)
_SHARES = (
    (r"pan\.quark\.cn", "quark", "/s/" + _ID, None),
    (r"pan\.baidu\.com", "baidu", "/s/" + _ID, None),
    (r"(?:www\.)?(?:alipan|aliyundrive)\.com", "aliyun", "/s/" + _ID, "www.alipan.com"),
    (r"drive\.uc\.cn", "uc", "/s/" + _ID, None),
    (r"pan\.xunlei\.com", "xunlei", "/s/" + _ID, None),
    (r"(?:115|115cdn|anxia)\.com", "115", "/s/" + _ID, None),
    (r"(?:www\.)?123(?:684|685|865|912|pan|592)\.(?:com|cn)", "123", "/s/" + _ID, None),
    (r"mypikpak\.com", "pikpak", "/s/" + _ID, None),
    (r"(?:www\.)?guangyapan\.com", "guangya", "/s/" + _ID, None),
    (r"caiyun\.139\.com", "mobile", "/w/i/" + _ID, None),
    (r"caiyun\.feixin\.10086\.cn", "mobile", "/" + _ID, None),
)
_CODE = re.compile("[A-Za-z0-9]{4,8}")
_FOUND = re.compile(r"(?:tg|plugin):[A-Za-z0-9_-]{1,64}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00")
DESCRIBE = {
    "example": {"search": {"query": "线性代数"}, "check": {"target": "https://pan.quark.cn/s/abcdef123456"}},
    "paths": {VIA: {"login": "none", "account": "none",
                    "note": "默认连 PanSou 作者的公开演示站，可用环境变量 PERSONAL_AGENT_PANSOU 换成自建实例"}},
    "about": {"search": "搜公开 Telegram 频道和站点插件里的网盘分享链接。标题来自帖子，不代表链接内容或仍然有效。",
              "check": "让实例检测一条分享链接现在能否打开，不打开链接里的文件。"},
}


def describe_params(action):
    if action == "search":
        return {"query": {"type": "string", "required": True, "min_length": content.QUERY_LENGTH[0],
                          "max_length": content.QUERY_LENGTH[1], "means": "资源名本身，不加“网盘”“资源”等字眼"},
                "disk": {"type": "string", "required": False, "choices": list(DRIVES),
                         "means": "只看一种网盘。不填时各网盘轮流取"},
                "limit": {"type": "integer", "required": False, "default": DEFAULT_LIMIT, "min": 1,
                          "max": MAX_LIMIT, "means": "去重后最多保留的链接条数"}}
    if action == "check":
        return {"target": {"type": "string", "required": True, "means": "一条网盘分享链接，可带 pwd= 提取码"},
                "code": {"type": "string", "required": False, "means": "4 到 8 位提取码，链接里已带时可省略"}}
    raise ValueError("未知的 PanSou 动作")


def resolve(url):
    """Canonical share link: {key, url, disk, code}. Anything else raises ValueError."""
    parts = urlsplit(url) if isinstance(url, str) and len(url) <= 2048 and url.isprintable() else None
    if parts and parts.scheme in ("http", "https") and not parts.username and not parts.password:
        host = (parts.hostname or "").lower()
        query = dict(parse_qsl(parts.query))
        code = next((query[k] for k in ("pwd", "password") if _CODE.fullmatch(query.get(k, ""))), None)
        if host in ("yun.139.com", "www.yun.139.com") and parts.path == "/shareweb/":
            share = re.fullmatch("/w/i/" + _ID, parts.fragment)
            if share:
                return {"key": "mobile:" + share[1], "url": "https://yun.139.com/shareweb/#/w/i/" + share[1],
                        "disk": "mobile", "code": code}
        if host == "caiyun.139.com" and parts.path == "/m/i" and re.fullmatch(_ID, parts.query):
            return {"key": "mobile:" + parts.query, "url": "https://caiyun.139.com/m/i?" + parts.query,
                    "disk": "mobile", "code": None}
        if host == "cloud.189.cn":
            # Tianyi posts often glue the access code to the link: /t/ID（访问码：abcd）
            found = re.fullmatch("/t/" + _ID + r"(?:[（(]访问码[:：]([A-Za-z0-9]{4,8})[)）])?/?", unquote(parts.path))
            share, glued = found.groups() if found else (None, None)
            if parts.path == "/web/share" and re.fullmatch(_ID, query.get("code", "")):
                share = query["code"]
            if share:
                return {"key": "tianyi:" + share, "url": "https://cloud.189.cn/t/" + share,
                        "disk": "tianyi", "code": glued or code}
        for hosts, disk, path, canonical in _SHARES:
            share = re.fullmatch(path + "/?", parts.path) if re.fullmatch(hosts, host) else None
            if share:
                return {"key": f"{disk}:{share[1]}", "url": f"https://{canonical or host}{path.replace(_ID, share[1])}",
                        "disk": disk, "code": code}
    raise ValueError("需要夸克、百度、阿里等网盘的分享链接")


def canonical_input(action, params):
    if not isinstance(params, dict) or params.keys() - describe_params(action).keys():
        raise ValueError("PanSou 查询含不支持的参数")
    if action == "check":
        ref = resolve(params.get("target"))
        if ref["disk"] not in CHECKABLE:
            raise ValueError("PanSou 暂不能检测 " + DRIVES[ref["disk"]] + " 的链接")
        code = params.get("code", ref["code"])
        if code is not None and (not isinstance(code, str) or not _CODE.fullmatch(code)):
            raise ValueError("提取码须为 4 到 8 位字母或数字")
        return {"target": ref["url"], **({"code": code} if code else {})}
    p = {"limit": DEFAULT_LIMIT, **params}
    if type(p["limit"]) is not int or not 1 <= p["limit"] <= MAX_LIMIT:
        raise ValueError(f"limit 须为 1 到 {MAX_LIMIT} 的整数")
    if "disk" in p and p["disk"] not in DRIVES:
        raise ValueError("disk 须为 " + "、".join(DRIVES))
    if web_search.contains_secret(content.query(p.get("query"))):
        raise ValueError("搜索词不能包含凭据")
    return p


_params = canonical_input


def routes(action, params):
    p = canonical_input(action, params)
    if action == "check":
        return [{"via": VIA, "params": dict(p, disk=resolve(p["target"])["disk"])}]
    drives = [p["disk"]] if "disk" in p else list(DRIVES)
    return [{"via": VIA, "params": {"query": p["query"], "cloud_types": ",".join(drives)}}]


# ── reading the API ──────────────────────────────────────────────────────────

def merge_reads(first, second):
    """Combine valid search responses before deduplication and the user's limit."""
    a, b = search_groups(first), search_groups(second)
    if a is None or b is None:
        return {"error": "TOOL_ERROR"}
    merged = {disk: [*a.get(disk, ()), *b.get(disk, ())] for disk in {**a, **b}}
    return {"code": 0, "data": {"total": sum(map(len, merged.values())), "merged_by_type": merged}}


def _day(value):
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError, TypeError):
        return None
    if moment.tzinfo and datetime(2000, 1, 1, tzinfo=timezone.utc) < moment < datetime.now(timezone.utc) + timedelta(days=1):
        return moment.date().isoformat()
    return None  # PanSou writes 0001-01-01 when it does not know.


def _link(disk, row):
    if not isinstance(row, dict):
        return None
    try:
        ref = resolve(row.get("url"))
    except ValueError:
        return None
    title = content.clean(row.get("note"), content.MAX_SUMMARY)
    if ref["disk"] != disk or not title:
        return None
    item = {"key": ref["key"], "url": ref["url"], "disk": disk, "title": title, "scope": "summary"}
    code = row.get("password")
    code = code if isinstance(code, str) and _CODE.fullmatch(code) else ref["code"]
    if code:
        item["code"] = code
    day = _day(row.get("datetime"))
    if day:
        item["date"] = day
    if isinstance(row.get("source"), str) and _FOUND.fullmatch(row["source"]):
        item["found_in"] = row["source"]
    return item


def _links(p, merged):
    if not isinstance(merged, dict):
        raise ValueError("PanSou 结果格式不对")
    groups, seen, by_disk, dropped = [], set(), {}, 0
    for disk in ([p["disk"]] if "disk" in p else DRIVES):  # Types nobody asked for are ignored.
        rows = merged.get(disk) or []
        if not isinstance(rows, list):
            raise ValueError("PanSou 结果格式不对")
        group = []
        for item in (_link(disk, row) for row in rows):
            if item is None:
                dropped += 1
            elif item["key"] not in seen:
                seen.add(item["key"])
                group.append(item)
        if group:
            groups.append(group)
            by_disk[disk] = len(group)
    if not merged:
        return {"empty": True}
    # Take the drives in turn so a long list from one drive does not hide the others.
    ordered = [item for row in zip_longest(*groups) for item in row if item]
    over = len(ordered) > p["limit"]
    return {"items": ordered[:p["limit"]], "missing": ["search"] if over else [], "over": over,
            "by_disk": by_disk, "dropped": dropped}


def _moment(value):
    if type(value) is not int:
        return None
    try:
        moment = datetime.fromtimestamp(value / 1000, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    if datetime(2020, 1, 1, tzinfo=timezone.utc) < moment < datetime.now(timezone.utc) + timedelta(days=1):
        return moment.isoformat(timespec="seconds")
    return None


def _status(p, data):
    rows = data.get("results")
    if data.get("code") not in (None, 0) or not isinstance(rows, list):
        return {"error": "TOOL_ERROR"}
    ref = resolve(p["target"])

    def same(row):
        try:
            return resolve(row.get("url"))["key"] == ref["key"]
        except (AttributeError, ValueError):
            return False
    row = next((r for r in rows if isinstance(r, dict) and same(r)), None)
    if row is None or row.get("state") not in STATES:
        return {"error": "TOOL_ERROR"}
    item = {"key": ref["key"], "url": ref["url"], "disk": ref["disk"], "scope": "status", "state": row["state"]}
    when = _moment(row.get("checked_at"))
    if when:
        item["checked_at"] = when
    return {"items": [item], "missing": ["check"] if row["state"] in UNSETTLED else []}


def prepare_read(action, params, data, via):
    if not isinstance(data, dict):
        return {"error": "TOOL_ERROR"}
    if data.get("error") or (via == "manual" and data == {"empty": True}):
        return data
    p = canonical_input(action, params)
    if action == "check":
        return _status(p, data)
    merged = search_groups(data)
    if merged is None:
        return {"error": "TOOL_ERROR"}
    return _links(p, merged)


def read_metadata(data):
    if "by_disk" not in data:
        return {}
    return {"collected": {"by_disk": data["by_disk"], "dropped": data["dropped"]}}


def parse(action, params, data, via):
    return data["items"], data["missing"]


def stop_reason(action, via, data, result):
    return "user_limit" if data.get("over") else None


# ── receipts ─────────────────────────────────────────────────────────────────

def validate_receipt(raw):
    from sources.pansou.client import FEW

    action, items, missing, inputs = raw["action"], raw["items"], raw["missing"], raw["input"]
    if not set(missing) <= {action} or len(set(missing)) != len(missing):
        raise ValueError("未知的 PanSou 缺项")
    if not items and bool(missing) != bool(raw["error"]):
        raise ValueError("PanSou 缺项须区分明确空结果与读取失败")
    if (action == "search" and bool(items)) != ("collected" in raw):
        raise ValueError("PanSou 搜索有结果时须保留去重统计")
    if "collected" in raw:
        info = raw["collected"]
        counts = info.get("by_disk") if isinstance(info, dict) else None
        if (not isinstance(counts, dict) or info.keys() != {"by_disk", "dropped"}
                or not set(counts) <= set(DRIVES)
                or any(type(n) is not int or n < 1 for n in counts.values())
                or type(info["dropped"]) is not int or info["dropped"] < 0):
            raise ValueError("无效的 PanSou 结果统计")
        total = sum(counts.values())
        limit = inputs["limit"]
        if (len(items) != min(total, limit) or
                bool(missing) != (total > limit or bool(raw["error"]))):
            raise ValueError("PanSou 回执须与去重后的数量及读取上限一致")
        # Only the prefix selected by _links is visible, even when some drives have more links.
        prefix = [d for i in range(len(items)) for d in DRIVES if counts.get(d, 0) > i][:limit]
        if (("disk" in inputs and set(counts) != {inputs["disk"]})
                or [item.get("disk") for item in items] != prefix):
            raise ValueError("PanSou 各盘统计与返回的链接不符")
        attempts = raw["attempts"]
        if not isinstance(attempts, list) or not all(isinstance(a, dict) for a in attempts):
            raise ValueError("无效的 PanSou 读取记录")
        # The union must contain each read and cannot exceed their combined capacity.
        capacity = 0
        for index, attempt in enumerate(attempts):
            result = attempt.get("result")
            if result not in ("ok", "partial"):
                continue
            low, high = (1, limit) if result == "ok" else (limit + 1, total)
            if index == 0 and len(attempts) == 2:
                # A supplementary read requires fewer than FEW raw links in the first response.
                dropped = 0 if attempts[1].get("result") in ("ok", "partial") else info["dropped"]
                high = min(high, FEW - 1 - dropped)
            if low > min(total, high):
                raise ValueError("PanSou 单次读取状态与去重统计不符")
            capacity += high
        if total > capacity:
            raise ValueError("PanSou 去重统计超过各次读取的可能总数")
    if len(items) > (inputs.get("limit") or 1):
        raise ValueError("PanSou 回执条数超过上限")
    seen = set()
    for item in items:
        ref = resolve(item.get("url"))
        if (ref["key"], ref["url"], ref["disk"], SCOPE[action]) != (
                item.get("key"), item["url"], item.get("disk"), item.get("scope")):
            raise ValueError("PanSou 条目须使用规范的分享链接")
        if ref["key"] in seen:
            raise ValueError("重复的 PanSou 条目")
        seen.add(ref["key"])
        if action == "search":
            _check_link(item, inputs)
        else:
            _check_status(item, inputs, missing)


def _check_link(item, inputs):
    if (not {"key", "url", "disk", "title", "scope"} <= item.keys()
            or item.keys() - {"key", "url", "disk", "title", "scope", "code", "date", "found_in"}
            or inputs.get("disk", item["disk"]) != item["disk"]
            or not item["title"] or content.clean(item["title"], content.MAX_SUMMARY) != item["title"]
            or "code" in item and not (isinstance(item["code"], str) and _CODE.fullmatch(item["code"]))
            or "date" in item and not (isinstance(item["date"], str) and _DAY.fullmatch(item["date"]))
            or "found_in" in item and not (isinstance(item["found_in"], str) and _FOUND.fullmatch(item["found_in"]))):
        raise ValueError("PanSou 链接含未校验的内容")


def _check_status(item, inputs, missing):
    when = item.get("checked_at")
    if (item["url"] != inputs["target"] or item.keys() - {"key", "url", "disk", "scope", "state", "checked_at"}
            or item.get("state") not in STATES or (item["state"] in UNSETTLED) != ("check" in missing)
            or "checked_at" in item and not (isinstance(when, str) and _MOMENT.fullmatch(when))):
        raise ValueError("PanSou 检测结果含未校验的内容")
