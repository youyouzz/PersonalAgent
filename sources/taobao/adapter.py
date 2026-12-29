"""Taobao and Tmall (淘宝／天猫) source: read-only routes and parsing of OpenCLI rows or material.

Checked against OpenCLI f0a9f7d (clis/taobao/search.js, product.js, detail.js, sku.js,
reviews.js, page-state.js). Tmall items share Taobao's numeric IDs. An item is marked as
Tmall only by its link: the canonical URL is then https://detail.tmall.com/item.htm?id=…
Nothing here runs a tool or opens a connection. See hosts.md next to this file.
"""

import re
from urllib.parse import quote, urlsplit

from core import market
from core.coverage import DEFAULT_LIMIT

SOURCE = "taobao"
CITATION_TRACKING = {"ali_trackid", "ali_refid"}
ACTIONS = ("search", "detail", "sku", "reviews", "cart")
OPTIONAL_OPENCLI = ("sku", "cart")
READ_WINDOWS = {("reviews", "opencli"): "first_page", ("cart", "opencli"): "loaded_rows"}
LIMITS = {"search": 40, "detail": None, "sku": None, "reviews": 20, "cart": 50}
_CART_GAPS = ("item_id", "sku_id", "quantity")
PARTS = {
    "cart": {"cart": "list", "price": ("each", "price"), "variant": ("each", "variant"),
             "shop": ("each", "shop"), **dict.fromkeys(_CART_GAPS, "declared")},
    "search": {"results": "list"},
    # `taobao detail` lists selectable options but no parameter table.
    "detail": {"title": ("field", "title"), "price": ("field", "price"),
               "shop": ("field", "shop"), "spec_table": ("field", "specs")},
    # Tmall prices stay null when the page has no verifiable estimate.
    "sku": {"variants": "list", "price": ("each", "price"), "stock": ("each", "stock")},
    # First page only. A failed request also returns [] upstream.
    "reviews": {"reviews": "list", "review_dates": ("each", "date"),
                "negative_reviews": "declared", "followups": "declared"},
}
SCOPE = {"search": "card", "detail": "detail", "sku": "sku", "reviews": "review", "cart": "cart"}
FIELDS = {
    "cart": {"title": ("text", 80), "price": "price", "variant": ("text", 40), "shop": ("text", 30)},
    "search": {"title": ("text", 120), "price": "price", "sales": ("text", 30),
               "shop": ("text", 60), "location": ("text", 30)},
    "detail": {"title": ("text", 120), "price": "price", "price_note": ("text", 30),
               "estimate": "price", "estimate_note": ("text", 40), "sales": ("text", 30),
               "shop": ("text", 60), "location": ("text", 30), "options": ("text", 600),
               "specs": "specs"},
    "sku": {"sku_id": "id", "variant": ("text", 120), "price": "price", "estimate": "price",
            "stock": "stock", "saleable": "flag"},
    "reviews": {"excerpt": ("excerpt", 150), "date": "date", "variant": ("text", 80)},
}
REQUIRED = {"search": ("title",), "sku": ("sku_id",), "reviews": ("excerpt",)}
# Static facts for core.describe. Limits, parts and fields above stay the only source of numbers.
DESCRIBE = {
    "target": "商品 ID，或 item.taobao.com、detail.tmall.com 等商品页链接。短链和推广链接先展开",
    "example": {"search": {"query": "电热水壶"}, "detail": {"target": "600000000001"},
                "sku": {"target": "600000000001"}, "reviews": {"target": "600000000001"},
                "cart": {"limit": DEFAULT_LIMIT}},
    "action_paths": {"cart": {"opencli": {"login": "required"}}},
    "limit": {"reviews": "最多保留的评价条数。OpenCLI 只读第一页", "cart": "最多返回的购物车条目数"},
    "about": {"search": "卡片价不是到手价", "detail": "price 是标价或起价，比价以 sku 为准",
              "reviews": "空列表只表示没读到，不代表没有评价或差评",
              "cart": "按需只读购物车。展示价仅作线索，空数组不能证明购物车为空"},
    "gaps": {"cart": {"opencli": _CART_GAPS, "manual": _CART_GAPS},
             "detail": {"opencli": ("spec_table",)},
             "reviews": {"opencli": ("negative_reviews", "followups")}},
    "notes": {"cart": {"opencli": "从已加载的页面文字推断商品，可能截断或错配，无法确认读完"},
              "reviews": {"opencli": "只取第一页，不能筛差评或追评",
                          "host.browser": "实际打开差评、追评筛选后才能声明这两部分"}},
}
_PAGES = {"item.taobao.com": "/item.htm", "detail.tmall.com": "/item.htm",
          "detail.m.tmall.com": "/item.htm", "h5.m.taobao.com": "/awp/core/detail.htm"}
_TMALL = ("detail.tmall.com", "detail.m.tmall.com")
_SHORT = ("m.tb.cn", "tb.cn", "s.click.taobao.com", "uland.taobao.com")
_RULES = "只读：不要加购、下单、领券、收藏、联系客服或代为登录；出现登录、滑块验证或访问受限立即停止并报告。"
_READ = {
    "search": "按页面顺序记录前 {limit} 个商品卡片的商品 ID、标题、卡片价、销量、店铺和发货地。卡片价不是到手价。",
    "detail": "记录标题、页面标价及“起”等字样、店铺、发货地、可选规格和“参数信息”表。预估到手价写进 estimate 与 estimate_note。天猫页价格无法核实时 price 填 null。",
    "sku": "逐个点选所需规格，等所选项、价格和库存更新后再核对商品与规格编号。每个组合记录 sku_id、规格文本、标价、预估价和库存，不点购买按钮。",
    "reviews": "打开“宝贝评价”，记录至多 {limit} 条评价的短句、日期和购买规格，不记昵称。分别核对差评、追评筛选，实际读到才声明 negative_reviews、followups。",
}


def _linked_target(url):
    host, path, query = market.link(url)
    if host in _SHORT:
        raise ValueError("淘宝短链或推广链接需先在浏览器打开，再用跳转后的商品页链接")
    if _PAGES.get(host) == path:
        tmall = None if host == "h5.m.taobao.com" else host in _TMALL
        return market.query_id(query, "id", "商品链接"), tmall, query


def _target(value):
    """Return (item_id, tmall). `tmall` is True or False when a link shows it, else None."""
    if market.bare_id(value):
        return market.numeric_id(value, "淘宝商品 ID"), None
    target = _linked_target(value)
    if not target:
        raise ValueError("不是淘宝或天猫商品页链接，只接受 item.taobao.com、detail.tmall.com 等商品页")
    return target[:2]


def item_id(target):
    return _target(target)[0]


def canonical(ident, tmall=None):
    host = "detail.tmall.com" if tmall else "item.taobao.com"
    return f"https://{host}/item.htm?id={ident}"


def citation_url(url, *, require_identity=False):
    parts = urlsplit(url)
    if _PAGES.get(parts.hostname) != parts.path:
        return None
    ident, tmall, query = _linked_target(url)
    if require_identity and query.keys() - {"id", "skuId"}:
        raise ValueError("无法确定淘宝商品或规格")
    sku = market.query_id(query, "skuId") if "skuId" in query else None
    return canonical(ident, tmall) + (f"&skuId={sku}" if sku else "")


def _params(action, params):
    checked = market.check_params(action, params, actions=ACTIONS, limits=LIMITS)
    if "target" in checked:
        checked["item_id"], checked["tmall"] = _target(checked["target"])
    return checked


def routes(action, params):
    """Read-only calls in priority order: OpenCLI, then the host's browser."""
    p = _params(action, params)
    limit = p.get("limit")
    if action == "cart":
        return [{"via": "opencli", "argv": ["opencli", "taobao", "cart", "--limit", str(limit), "-f", "json"]}]
    instruction = _RULES + _READ[action].format(limit=limit)
    if action == "search":
        query = p["query"]
        return [
            {"via": "opencli", "argv": ["opencli", "taobao", "search", query, "--limit", str(limit),
                                        "-f", "json"]},
            {"via": "host.browser", "open": "https://s.taobao.com/search?q=" + quote(query, safe=""),
             "instruction": instruction},
        ]
    ident = p["item_id"]
    argv = ["opencli", "taobao", action, ident]
    if action == "reviews":
        argv += ["--limit", str(limit)]
    return [{"via": "opencli", "argv": argv + ["-f", "json"]},
            {"via": "host.browser", "open": canonical(ident, p["tmall"]), "instruction": instruction}]


def parse(action, params, data, via):
    """Return (items, missing) from OpenCLI rows or host material for one action."""
    p = _params(action, params)
    market.check_via(via)
    if action == "cart":
        return _cart(p, data, via)
    if via != "opencli":
        return _material(action, p, data)
    rows = market.rows(data)
    return {"search": _search, "detail": _detail, "sku": _sku, "reviews": _reviews}[action](p, rows)


def _cart(p, data, via):
    """OpenCLI 2.1.0 cart.js infers rows from text. Neither index nor title identifies a product."""
    parts, fields = PARTS["cart"], FIELDS["cart"]
    if via == "manual":
        got = market.material(data, set(parts) - set(_CART_GAPS), fields=fields, scope="cart",
                              resolve=None, limit=p["limit"], list_part="cart", required=("title",))
        if got is None:
            return [], []
        read, rows = got
        items = [dict(scope="cart", **values) for _, _, values in rows]
    elif via == "opencli":
        items, read = [], {"cart"}
        for row in market.rows(data)[:p["limit"]]:
            values = {key: market.convert(row.get("spec" if key == "variant" else key), kind,
                                          strict=False, where=key) for key, kind in fields.items()}
            if not values["title"]:
                read.discard("cart")
                continue
            items.append(dict(scope="cart", **values))
    else:
        raise ValueError("购物车只允许 OpenCLI 或已有材料")
    return items, market.missing(parts, read, items)


def validate_cart_item(item):
    """Reject invented product identities, links or account data in a replayed cart row."""
    _cart({"limit": 1}, {"items": [item]}, "manual")


def _link(value):
    """(item_id, tmall) of a tool-reported link, or None when it is not an item page."""
    try:
        return _target(value)
    except ValueError:
        return None


def _search(p, rows):
    items, seen, dropped = [], set(), False
    for row in rows:
        ident = market.convert(row.get("item_id"), "id", strict=False, where="item_id")
        linked = _link(row["url"]) if row.get("url") else None
        title = market.text(row.get("title"), 120, strict=False)
        if (row.get("url") and not linked) or (ident and linked and linked[0] != ident):
            dropped = True
            continue
        ident = ident or (linked and linked[0])
        if not ident or not title:
            dropped = True  # Upstream leaves item_id blank when a card has no numeric ID.
            continue
        if ident in seen:
            continue
        seen.add(ident)
        items.append(market.item(
            ident, canonical(ident, linked and linked[1]), "card", title=title,
            price=market.price(row.get("price"), strict=False),
            sales=market.text(row.get("sales"), 30, strict=False),
            shop=market.text(row.get("shop"), 60, strict=False),
            location=market.text(row.get("location"), 30, strict=False)))
        if len(items) == p["limit"]:
            break
    read = set() if dropped else {"results"}
    return items, market.missing(PARTS["search"], read, items)


def _amount(value, pattern):
    match = re.fullmatch(pattern, value.strip()) if isinstance(value, str) else None
    return match and match.groups()


def _detail(p, rows):
    ident, parts = p["item_id"], PARTS["detail"]
    fields = {}
    for row in rows:
        if isinstance(row.get("field"), str):
            fields.setdefault(row["field"], row.get("value"))
    if str(fields.get("ID")) != ident:
        return [], list(parts)
    tmall = p["tmall"]
    if fields.get("链接") is not None:
        linked = _link(fields["链接"])
        if not linked or linked[0] != ident:
            return [], list(parts)  # The page settled on another item or a non-item page.
        tmall = linked[1]
    price = note = estimate = None
    if fields.get("价格状态"):
        note = market.text(fields["价格状态"], 30, strict=False)  # Unverified Tmall anchor.
    else:
        listed = _amount(fields.get("价格"), r"[¥￥]\s*([0-9.,]+)\s*(.{0,30})")
        if listed:
            price = market.price(listed[0], strict=False)
            note = market.text(listed[1], 30, strict=False)
    guess = _amount(fields.get("预估到手价"), r".{0,30}?[¥￥]\s*([0-9.,]+)\s*.{0,30}")
    if guess:
        estimate = market.price(guess[0], strict=False)
    found = market.item(
        ident, canonical(ident, tmall), "detail",
        title=market.text(fields.get("商品名称"), 120, strict=False), price=price,
        price_note=note, estimate=estimate,
        estimate_note=market.text(fields.get("预估到手价"), 40, strict=False) if estimate else None,
        sales=market.text(fields.get("销量"), 30, strict=False),
        shop=market.text(fields.get("店铺"), 60, strict=False),
        location=market.text(fields.get("发货地"), 30, strict=False),
        options=market.text(fields.get("可选规格"), 600, strict=False))
    if found.get("title") is None and price is None and found.get("shop") is None:
        return [], list(parts)
    return [found], market.missing(parts, {"title", "price", "shop"}, [found])


def _sku(p, rows):
    ident, url = p["item_id"], canonical(p["item_id"], p["tmall"])
    items, seen, dropped = [], set(), False
    for row in rows:
        sku = market.convert(row.get("sku_id"), "id", strict=False, where="sku_id")
        if str(row.get("item_id")) != ident or not sku:
            dropped = True
            continue
        if sku in seen:
            continue
        seen.add(sku)
        items.append(market.item(
            ident, url, "sku", sku_id=sku,
            variant=market.text(row.get("spec"), 120, strict=False),
            price=market.price(row.get("price"), strict=False),
            estimate=market.price(row.get("sub_price"), strict=False),
            stock=market.stock(row.get("stock"), strict=False),
            saleable=market.flag(row.get("saleable"), strict=False)))
    read = set() if dropped else {"variants"}
    return items, market.missing(PARTS["sku"], read, items)


def _reviews(p, rows):
    ident, url = p["item_id"], canonical(p["item_id"], p["tmall"])
    items, dropped = [], False
    for row in rows:
        excerpt = market.text(row.get("content"), 150, strict=False, excerpt=True)
        if not excerpt:
            dropped = True
            continue
        # Buyer nicknames are left out. `spec` is the variant the buyer purchased.
        items.append(market.item(ident, url, "review", excerpt=excerpt,
                                 date=market.day(row.get("date"), strict=False),
                                 variant=market.text(row.get("spec"), 80, strict=False)))
        if len(items) == p["limit"]:
            break
    read = set() if dropped else {"reviews"}
    return items, market.missing(PARTS["reviews"], read, items)


def _material(action, p, data):
    list_part = {"search": "results", "sku": "variants", "reviews": "reviews"}.get(action)
    got = market.material(data, PARTS[action], fields=FIELDS[action], scope=SCOPE[action],
                          resolve=item_id, expected=p.get("item_id"), limit=p.get("limit"),
                          list_part=list_part, required=REQUIRED.get(action, ()))
    if got is None:
        return [], []
    read, rows = got
    # One item per call outside search: a Tmall link on any row marks all of its rows.
    shared = next((t for t in (_target(r["url"])[1] for _, r, _ in rows if r.get("url") is not None)
                   if t is not None), p.get("tmall"))
    items, seen = [], set()
    for ident, row, values in rows:
        if action != "search":
            tmall = shared
        else:
            tmall = _target(row["url"])[1] if row.get("url") is not None else None
        key = values.get("sku_id") if action == "sku" else ident
        if action in ("search", "sku"):
            if key in seen:
                continue
            seen.add(key)
        items.append(market.item(ident, canonical(ident, tmall), SCOPE[action], **values))
    return items, market.missing(PARTS[action], read, items)
