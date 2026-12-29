"""Pinduoduo. OpenCLI exposes H5 search only. A host must verify the selected offer."""

from urllib.parse import quote, urlsplit

from core import market

ACTIONS = ("search", "detail", "reviews")
CITATION_TRACKING = {"share_uid"}
READ_WINDOWS = {("search", "opencli"): "first_screen"}
LIMITS = {"search": 20, "detail": None, "reviews": 20}
SCOPE = {"search": "card", "detail": "detail", "reviews": "review"}
PARTS = {
    "search": {"results": "list"},
    "detail": {"title": ("field", "title"), "variant": ("field", "variant"),
               "price": ("field", "price"), "mode": ("field", "mode"),
               "spec_table": ("field", "specs"), "shipping": ("field", "shipping")},
    "reviews": {"reviews": "list", "review_dates": ("each", "date"),
                "negative_reviews": "declared", "followups": "declared"},
}
FIELDS = {
    "search": {"title": ("text", 120), "price": "price", "price_note": ("text", 30),
               "group_price": "price"},
    "detail": {"title": ("text", 120), "shop": ("text", 60), "variant": ("text", 120),
               "sku_id": "id", "price": "price", "mode": ("text", 10), "price_note": ("text", 40),
               "specs": "specs", "stock": "stock", "shipping": ("text", 40)},
    "reviews": {"variant": ("text", 80), "excerpt": ("excerpt", 150), "date": "date"},
}
# Static facts for core.describe. Limits, parts and fields above stay the only source of numbers.
DESCRIBE = {
    "target": "拼多多商品编号，或展开后的 mobile.yangkeduo.com/goods.html 链接",
    "example": {"search": {"query": "四件套"}, "detail": {"target": "940000000001"},
                "reviews": {"target": "940000000001"}},
    "paths": {"opencli": {"login": "required", "account": "browser", "note": "只读 H5 首屏，不翻页"}},
    "about": {"search": "price 是卡片展示价，group_price 是券前拼单价，都不是所选规格到手价",
              "detail": "单买、拼单和券后条件分开核实",
              "reviews": "空列表只表示没读到，不代表没有评价或差评"},
}
BASE = "https://mobile.yangkeduo.com/"
_PAGE = ("mobile.yangkeduo.com", "/goods.html")
INSTRUCTIONS = {
    "search": "只读前 {limit} 张卡片，分开记录展示价、券后标签和券前拼单价。",
    "detail": "核对所选规格、参数表、单买或拼单、价格条件和运费。只读当前可见信息。",
    "reviews": "只读至多 {limit} 条，核对所购规格、差评、追评和日期，不记买家信息。",
}


def _linked_id(url, *, require_identity=False):
    host, path, query = market.link(url)
    if (host, path) == _PAGE:
        if require_identity and query.keys() - {"goods_id"}:
            raise ValueError("无法确定拼多多商品或规格")
        return market.query_id(query, "goods_id")


def item_id(target):
    if market.bare_id(target):
        return market.numeric_id(target)
    ident = _linked_id(target)
    if not ident:
        raise ValueError("请提供拼多多商品编号或跳转后的 mobile.yangkeduo.com/goods.html 原链接")
    return ident


def canonical(ident):
    return BASE + "goods.html?goods_id=" + ident


def citation_url(url, *, require_identity=False):
    parts = urlsplit(url)
    if (parts.hostname, parts.path) == _PAGE:
        return canonical(_linked_id(url, require_identity=require_identity))


def _params(action, params):
    p = market.check_params(action, params, actions=ACTIONS, limits=LIMITS)
    if "target" in p:
        p["item_id"] = item_id(p["target"])
    return p


def routes(action, params):
    p = _params(action, params)
    steps = []
    if action == "search":
        steps.append({"via": "opencli", "argv": ["opencli", "pinduoduo", "search", p["query"],
                                                  "--limit", str(p["limit"]), "-f", "json"]})
        url = BASE + "search_result.html?search_key=" + quote(p["query"], safe="")
    else:
        url = canonical(p["item_id"])
    steps.append({"via": "host.browser", "open": url,
                  "instruction": INSTRUCTIONS[action].format(**p) +
                  "不点发起拼单、参团、领券、购买或联系。遇到登录、验证或强制打开 App 时停止。"})
    return steps


def _cards(p, data):
    items, seen, dropped = [], set(), False
    for row in market.rows(data):
        try:
            ident = market.numeric_id(row.get("goods_id"))
            if row.get("url") and item_id(row["url"]) != ident:
                raise ValueError
        except ValueError:
            dropped = True
            continue
        title = market.text(row.get("title"), 120, strict=False)
        if not title:
            dropped = True
            continue
        if ident in seen:
            continue
        seen.add(ident)
        # Both amounts are already yuan in the CLI output. The display price can include a coupon.
        items.append(market.item(ident, canonical(ident), "card", title=title,
                                 price=market.price(row.get("price"), strict=False),
                                 price_note=market.text(row.get("price_label"), 30, strict=False),
                                 group_price=market.price(row.get("group_price"), strict=False)))
        if len(items) == p["limit"]:
            break
    return items, market.missing(PARTS["search"], set() if dropped else {"results"}, items)


def parse(action, params, data, via):
    p = _params(action, params)
    market.check_via(via)
    if via == "opencli":
        if action != "search":
            raise ValueError("拼多多 OpenCLI 只支持搜索")
        return _cards(p, data)
    material = market.material(data, PARTS[action], fields=FIELDS[action], scope=SCOPE[action],
                               resolve=item_id, expected=p.get("item_id"), limit=p.get("limit"),
                               list_part={"search": "results", "reviews": "reviews"}.get(action),
                               required={"search": ("title",), "reviews": ("excerpt",)}.get(action, ()))
    if material is None:
        return [], []
    read, rows = material
    items = []
    for ident, _, values in rows:
        if values.get("mode") not in (None, "single", "group"):
            raise ValueError("拼多多购买方式为 single 或 group，未核实填 null")
        items.append(market.item(ident, canonical(ident), SCOPE[action], **values))
    return items, market.missing(PARTS[action], read, items)
