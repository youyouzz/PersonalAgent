"""Xianyu (闲鱼) second-hand source: read-only routes and parsing of OpenCLI rows or material.

Checked against OpenCLI f0a9f7d (clis/xianyu/search.js, item.js). Each listing is one item,
so no `sku_id` is set. The listed price is the seller's asking price, not a sale price.
Seller names, IDs, profile links, reply rates, images and chats are never returned.
Nothing here runs a tool or opens a connection. See hosts.md next to this file.
"""

from urllib.parse import quote

from core import market

SOURCE = "xianyu"
ACTIONS = ("search", "detail")
LIMITS = {"search": 60, "detail": None}
PARTS = {
    "search": {"results": "list"},
    # `xianyu item` has no shipping or pickup terms; only the page shows them.
    "detail": {"title": ("field", "title"), "price": ("field", "price"),
               "condition": ("field", "condition"), "location": ("field", "location"),
               "description": ("field", "excerpt"), "shipping": ("field", "shipping")},
}
SCOPE = {"search": "card", "detail": "detail"}
FIELDS = {
    "search": {"title": ("text", 120), "price": "price", "condition": ("text", 20),
               "location": ("text", 30), "specs": "specs"},
    "detail": {"title": ("text", 120), "price": "price", "condition": ("text", 20),
               "location": ("text", 30), "status": ("text", 20), "shipping": ("text", 40),
               "excerpt": ("excerpt", 140), "specs": "specs"},
}
# Static facts for core.describe. Limits, parts and fields above stay the only source of numbers.
DESCRIBE = {
    "target": "闲鱼商品 ID，或 www.goofish.com/item?id=… 链接。分享短链先展开",
    "example": {"search": {"query": "iPad Air 5", "city": "深圳"}, "detail": {"target": "800000000001"}},
    "params": {"search": {"city": {"required": False, "type": "string",
                                   "means": "2 到 12 个汉字的城市名。OpenCLI 交服务端筛选，浏览器须手动选定地区"}}},
    "paths": {"opencli": {"login": "may_wall", "account": "browser"}},
    "about": {"search": "price 是挂牌价，不是成交价", "detail": "price 是挂牌价，不含运费"},
    "gaps": {"detail": {"opencli": ("shipping",)}},
}
_HOSTS = ("www.goofish.com", "goofish.com")
_SHORT = ("m.tb.cn", "tb.cn")
_RULES = ("只读：不要点“我想要”、聊一聊、购买、收藏或关注，不看私信、个人主页，不代为登录；"
          "出现登录、验证或异常访问提示立即停止并报告。不记卖家昵称和图片。")
_READ = {
    "search": "按页面顺序记录前 {limit} 个商品的 ID、标题、挂牌价、成色和所在地。{city}挂牌价不是成交价，“想要”人数不算评价。",
    "detail": "记录标题、挂牌价、成色、所在地、在售状态、运费或自提方式，以及描述中关于缺件、保修和使用情况的短句，去掉联系方式。",
}


def item_id(target):
    """Return the listing ID of a goofish.com item link or a bare ID."""
    if market.bare_id(target):
        return market.numeric_id(target, "闲鱼商品 ID")
    host, path, query = market.link(target)
    if host in _SHORT:
        raise ValueError("闲鱼分享短链需先在浏览器打开，再用跳转后的 goofish.com 商品链接")
    if host not in _HOSTS or path != "/item":
        raise ValueError("不是闲鱼商品页链接，只接受 www.goofish.com/item?id=…")
    return market.query_id(query, "id", "闲鱼链接")


def canonical(ident):
    return f"https://www.goofish.com/item?id={ident}"


def _params(action, params):
    checked = market.check_params(action, params, actions=ACTIONS, limits=LIMITS,
                                  city_actions=("search",))
    if "target" in checked:
        checked["item_id"] = item_id(checked["target"])
    return checked


def routes(action, params):
    """Read-only calls in priority order: OpenCLI, then the host's browser."""
    p = _params(action, params)
    if action == "search":
        query, limit, city = p["query"], p["limit"], p.get("city")
        argv = ["opencli", "xianyu", "search", query, "--limit", str(limit)]
        if city:
            argv += ["--city", city]
        note = f"先在筛选中把地区设为{city}，记录实际生效的地区。" if city else ""
        return [{"via": "opencli", "argv": argv + ["-f", "json"]},
                {"via": "host.browser", "open": "https://www.goofish.com/search?q=" + quote(query, safe=""),
                 "instruction": _RULES + _READ["search"].format(limit=limit, city=note)}]
    ident = p["item_id"]
    return [{"via": "opencli", "argv": ["opencli", "xianyu", "item", ident, "-f", "json"]},
            {"via": "host.browser", "open": canonical(ident), "instruction": _RULES + _READ["detail"]}]


def parse(action, params, data, via):
    """Return (items, missing) from OpenCLI rows or host material for one action."""
    p = _params(action, params)
    market.check_via(via)
    if via != "opencli":
        return _material(action, p, data)
    rows = market.rows(data)
    return _search(p, rows) if action == "search" else _detail(p, rows)


def _same(url, ident):
    try:
        return item_id(url) == ident
    except ValueError:
        return False


def _specs(row, names):
    pairs = {label: row.get(key) for key, label in names if row.get(key)}
    return market.specs(pairs, strict=False)


def _search(p, rows):
    items, seen, dropped = [], set(), False
    for row in rows:
        ident = market.convert(row.get("item_id"), "id", strict=False, where="item_id")
        title = market.text(row.get("title"), 120, strict=False)
        if not ident or not title or (row.get("url") and not _same(row["url"], ident)):
            dropped = True
            continue
        if ident in seen:
            continue
        seen.add(ident)
        # badge mixes seller credit with tags and want counts are not reviews: both left out.
        items.append(market.item(
            ident, canonical(ident), "card", title=title,
            price=market.price(row.get("price"), strict=False),
            condition=market.text(row.get("condition"), 20, strict=False),
            location=market.text(row.get("location"), 30, strict=False),
            specs=_specs(row, (("brand", "品牌"),))))
        if len(items) == p["limit"]:
            break
    read = set() if dropped else {"results"}
    return items, market.missing(PARTS["search"], read, items)


def _detail(p, rows):
    ident, parts = p["item_id"], PARTS["detail"]
    if len(rows) != 1:
        return [], list(parts)
    row = rows[0]
    if str(row.get("item_id")) != ident or (row.get("item_url") and not _same(row["item_url"], ident)):
        return [], list(parts)
    found = market.item(
        ident, canonical(ident), "detail",
        title=market.text(row.get("title"), 120, strict=False),
        price=market.price(row.get("price"), strict=False),
        condition=market.text(row.get("condition"), 20, strict=False),
        location=market.text(row.get("location"), 30, strict=False),
        status=market.text(row.get("status"), 20, strict=False),
        excerpt=market.text(row.get("description"), 140, strict=False, excerpt=True),
        specs=_specs(row, (("brand", "品牌"), ("category", "分类"))))
    if found.get("title") is None and found["price"] is None:
        return [], list(parts)
    read = set(parts) - {"shipping"}
    return [found], market.missing(parts, read, [found])


def _material(action, p, data):
    got = market.material(data, PARTS[action], fields=FIELDS[action], scope=SCOPE[action],
                          resolve=item_id, expected=p.get("item_id"), limit=p.get("limit"),
                          list_part="results" if action == "search" else None,
                          required=("title",) if action == "search" else ())
    if got is None:
        return [], []
    read, rows = got
    items, seen = [], set()
    for ident, _, values in rows:
        if ident in seen:
            continue
        seen.add(ident)
        items.append(market.item(ident, canonical(ident), SCOPE[action], **values))
    return items, market.missing(PARTS[action], read, items)
