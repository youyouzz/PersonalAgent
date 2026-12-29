"""1688 wholesale source: read-only routes and parsing of OpenCLI rows or host material.

Checked against the OpenCLI 2.1.0 release (clis/1688/search.js, item.js, shared.js). The
package name is not an identifier: callers load it with importlib as `sources.1688.adapter`.
A 1688 price is a unit price per pricing unit (件, 套, 箱 …) that depends on the order
quantity. Nothing here turns it into an order total or proves that two offers share a factory.
Seller and store IDs, links, badges, images and contact details are never returned.
Nothing here runs a tool or opens a connection. See hosts.md next to this file.
"""

from decimal import Decimal
import re
from urllib.parse import quote, urlsplit

from core import market

SOURCE = "1688"
ACTIONS = ("search", "detail")
LIMITS = {"search": 20, "detail": None}
SCOPE = {"search": "card", "detail": "detail"}
PARTS = {
    "search": {"results": "list"},
    # `1688 item` reads offer-level prices only: no selected variant, freight or attribute table.
    "detail": {"title": ("field", "title"), "price": ("field", "price"), "moq": ("field", "moq"),
               "unit": ("field", "unit"), "variant": ("field", "variant"),
               "shipping": ("field", "shipping"), "spec_table": ("field", "specs")},
}
FIELDS = {
    "search": {"title": ("text", 120), "price": "price", "price_note": ("text", 30), "moq": "stock",
               "unit": ("text", 6), "shop": ("text", 60), "location": ("text", 30),
               "sales": ("text", 30)},
    "detail": {"title": ("text", 120), "price": "price", "price_note": ("text", 40),
               "variant": ("text", 120), "sku_id": "id", "moq": "stock", "unit": ("text", 6),
               "tiers": "specs", "stock": "stock", "shop": ("text", 60), "location": ("text", 30),
               "shipping": ("text", 40), "specs": "specs"},
}
# Static facts for core.describe. Limits, parts and fields above stay the only source of numbers.
DESCRIBE = {
    "target": "1688 商品 ID，或 detail.1688.com/offer/<ID>.html 等商品页链接",
    "example": {"search": {"query": "收纳盒"}, "detail": {"target": "900000000001"}},
    "paths": {"opencli": {"login": "required", "account": "browser"}},
    "about": {"search": "price 是计价单位的批发单价，不是整单价或到手价",
              "detail": "price 是计价单位单价，tiers 是起订量到单价的阶梯"},
    "gaps": {"detail": {"opencli": ("variant", "shipping", "spec_table")}},
}
SEARCH = "https://s.1688.com/selloffer/offer_search.htm?charset=utf8&keywords="
_OFFER = re.compile(r"/offer/([0-9]+)\.html")
_MOBILE_PAGE = ("detail.m.1688.com", "/page/index.html")
_UNIT = re.compile(r"[\u4e00-\u9fffA-Za-z]{1,6}")
# Units upstream recognises in MOQ text, plus a few common ones. Others stay unread.
_MOQ = re.compile(r"(?:≥\s*)?([1-9][0-9]{0,6})(?:\s*[-~～]\s*[0-9]{1,7})?\s*"
                  r"(件|个|套|箱|包|双|台|把|只|条|盒|袋|瓶|张|支|对|米|千克|公斤|kg|pcs)?\s*(?:起批|起订)?", re.I)
_AMOUNT = r"[¥￥]?\s*([0-9]{1,9}(?:\.[0-9]{1,4})?)"
_RANGE = re.compile(_AMOUNT + r"(?:\s*[-~～]\s*" + _AMOUNT + r")?\s*(起)?")
# 1688 sellers are reached through Wangwang or DingTalk; core.market covers phones, mail and WeChat.
# A separator is required: 旺旺 and 钉钉 are also brands in product titles.
_CONTACT = re.compile(r"(?:阿里旺旺|旺旺|钉钉|联系人)\s*(?:号\s*[:：]?|[:：])\s*[^\s，。,;；]{2,}")
_RULES = ("只读：不要加进货单、下单、询价、联系供应商、领券、收藏或代为登录；"
          "出现登录、滑块验证或访问受限立即停止并报告。不记联系人、电话、旺旺号和图片。")
_READ = {
    "search": "按页面顺序记录前 {limit} 个商品卡片的商品 ID、标题、单价或区间、起批量和计价单位、供应商和所在地。"
              "卡片价是每个计价单位的批发价，不是整单价或到手价；工厂和验厂标签不能证明同厂。",
    "detail": "先选定一个规格，等价格更新后记录标题、该规格单价、价格阶梯（起订量与单价）、起批量和计价单位、库存、"
              "运费（注明收货地和数量）和“商品属性”表。含税或开票加价写进 price_note。不点采购或询价按钮。",
}


def _offer(host, path):
    return _OFFER.fullmatch(path) if host == "detail.1688.com" else None


def _linked_id(url, *, require_identity=False):
    host, path, query = market.link(url)
    offer = _offer(host, path)
    if offer:
        if require_identity and query:
            raise ValueError("无法确定 1688 商品或规格")
        return market.numeric_id(offer[1], "1688 商品 ID")
    if (host, path) == _MOBILE_PAGE:
        if require_identity and query.keys() - {"offerId"}:
            raise ValueError("无法确定 1688 商品或规格")
        return market.query_id(query, "offerId", "1688 链接")


def item_id(target):
    """Return the offer ID of a 1688 detail link or a bare ID."""
    if market.bare_id(target):
        return market.numeric_id(target, "1688 商品 ID")
    ident = _linked_id(target)
    if ident:
        return ident
    raise ValueError("不是 1688 商品页链接，只接受 detail.1688.com/offer/<ID>.html。"
                     "短链、店铺、搜索页需先在浏览器打开到商品页")


def canonical(ident):
    return f"https://detail.1688.com/offer/{ident}.html"


def citation_url(url, *, require_identity=False):
    parts = urlsplit(url)
    if _offer(parts.hostname, parts.path) or (parts.hostname, parts.path) == _MOBILE_PAGE:
        return canonical(_linked_id(url, require_identity=require_identity))


def _params(action, params):
    checked = market.check_params(action, params, actions=ACTIONS, limits=LIMITS)
    if "target" in checked:
        checked["item_id"] = item_id(checked["target"])
    return checked


def routes(action, params):
    """Read-only calls in priority order: OpenCLI, then the host's browser."""
    p = _params(action, params)
    if action == "search":
        query, limit = p["query"], p["limit"]
        return [{"via": "opencli", "argv": ["opencli", "1688", "search", query, "--limit", str(limit),
                                            "-f", "json"]},
                {"via": "host.browser", "open": SEARCH + quote(query, safe=""),
                 "instruction": _RULES + _READ["search"].format(limit=limit)}]
    ident = p["item_id"]
    return [{"via": "opencli", "argv": ["opencli", "1688", "item", ident, "-f", "json"]},
            {"via": "host.browser", "open": canonical(ident), "instruction": _RULES + _READ["detail"]}]


def parse(action, params, data, via):
    """Return (items, missing) from OpenCLI rows or host material for one action."""
    p = _params(action, params)
    market.check_via(via)
    if via != "opencli":
        return market.listing_material(data, p, parts=PARTS[action], scope=SCOPE[action],
                                       fields=FIELDS[action], resolve=item_id, canonical=canonical,
                                       prepare=_wholesale)
    rows = market.rows(data)
    return _search(p, rows) if action == "search" else _detail(p, rows)


def _link(value):
    try:
        return item_id(value)
    except ValueError:
        return None


def _clean(value, limit):
    flat = market.text(value, limit, strict=False)
    return _CONTACT.sub("＊", flat) if flat else None


def _price(value):
    """(lowest unit price, note) from short text such as ¥3.5 or ¥12.5-15.8.

    Upstream falls back to the whole card or page text, which is never mined for numbers.
    Sub-fen prices stay unread and keep their text in the note.
    """
    match = _RANGE.fullmatch(value.strip()) if isinstance(value, str) else None
    if not match:
        return None, None
    note = market.text(value, 30, strict=False)
    low = market.price(match[1], strict=False)
    high = market.price(match[2], strict=False) if match[2] else low
    if low is None or high is None or Decimal(high) < Decimal(low):
        return None, note
    return low, note if match[2] or match[3] else None


def _whole(value):
    if type(value) is float and value.is_integer():
        value = int(value)
    return value if type(value) is int and 1 <= value < 10 ** 7 else None


def _moq(text, value):
    """(quantity, unit) from 2件起批, ≥2件 or 2~99件. Disagreeing numbers are unread."""
    match = _MOQ.fullmatch(text.strip()) if isinstance(text, str) else None
    number = _whole(value)
    if not match:
        return number, None
    if value is not None and number != int(match[1]):
        return None, None
    return int(match[1]), match[2]


def _tiers(raw):
    """({"起订量": "单价"}, unit) from upstream price_tiers, or (None, None) if any tier is unclear."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 20:
        return None, None
    table, units = {}, set()
    for tier in raw:
        start = _whole(tier.get("quantity_min")) if isinstance(tier, dict) else None
        amount = market.price(tier.get("price_text"), strict=False) if start else None
        if not amount or str(start) in table:
            return None, None
        label = tier.get("quantity_text")
        if isinstance(label, str) and label.startswith(str(start)) and label[len(str(start)):].strip():
            units.add(label[len(str(start)):].strip())
        table[str(start)] = amount
    ordered = sorted(table.items(), key=lambda pair: int(pair[0]))
    prices = [Decimal(amount) for _, amount in ordered]
    if any(later > earlier for earlier, later in zip(prices, prices[1:])):
        return None, None
    unit = next(iter(units)) if len(units) == 1 and _UNIT.fullmatch(next(iter(units))) else None
    return dict(ordered), unit


def _search(p, rows):
    items, seen, dropped = [], set(), False
    for row in rows:
        ident = market.convert(row.get("offer_id"), "id", strict=False, where="offer_id")
        title = _clean(row.get("title"), 120)
        if not ident or not title or (row.get("item_url") and _link(row["item_url"]) != ident):
            dropped = True
            continue
        if ident in seen:
            continue
        seen.add(ident)
        price, note = _price(row.get("price_text"))
        moq, unit = _moq(row.get("moq_text"), row.get("moq_value"))
        # Seller and member IDs, store links, badges and return rates are left out.
        items.append(market.item(
            ident, canonical(ident), "card", title=title, price=price, price_note=note, moq=moq,
            unit=unit, shop=_clean(row.get("seller_name"), 60), location=_clean(row.get("location"), 30),
            sales=_clean(row.get("sales_text"), 30)))
        if len(items) == p["limit"]:
            break
    read = set() if dropped else {"results"}
    return items, market.missing(PARTS["search"], read, items)


def _detail(p, rows):
    ident, parts = p["item_id"], PARTS["detail"]
    if len(rows) != 1:
        return [], list(parts)
    row = rows[0]
    if str(row.get("offer_id")) != ident or (row.get("item_url") and _link(row["item_url"]) != ident):
        return [], list(parts)
    price, note = _price(row.get("price_text"))
    tiers, tier_unit = _tiers(row.get("price_tiers"))
    moq, moq_unit = _moq(row.get("moq_text"), row.get("moq_value"))
    # MOQ text may come from anywhere on the page. The trade model's first tier is the check.
    if tiers and moq is not None and int(next(iter(tiers))) != moq:
        moq = None
    unit = None if tier_unit and moq_unit and tier_unit != moq_unit else tier_unit or moq_unit
    # Page-wide stock and sales counts are not tied to one variant, so they are left out.
    found = market.item(
        ident, canonical(ident), "detail", title=_clean(row.get("title"), 120), price=price,
        price_note=note, moq=moq, unit=unit, tiers=tiers, shop=_clean(row.get("seller_name"), 60),
        location=_clean(row.get("origin_place"), 30))
    if found.get("title") is None and price is None and not tiers:
        return [], list(parts)
    return [found], market.missing(parts, {"title", "price", "moq", "unit"}, [found])


def _host_tiers(value):
    """Check a host tier table {"起订量": "单价"} and return it sorted by quantity."""
    table = {}
    for start, amount in value.items():
        if not re.fullmatch(r"[1-9][0-9]{0,6}", start):
            raise ValueError("tiers 的键须为起订量正整数，例如 {\"2\": \"15.80\"}")
        table[int(start)] = market.price(amount, strict=True, where=f"tiers.{start}")
    ordered = sorted(table.items())
    if any(Decimal(b) > Decimal(a) for (_, a), (_, b) in zip(ordered, ordered[1:])):
        raise ValueError("阶梯价不应随采购量上涨，请核对原页面")
    return {str(start): amount for start, amount in ordered}


def _wholesale(values):
    moq, unit = values.get("moq"), values.get("unit")
    if moq is not None and _whole(moq) is None:
        raise ValueError("moq 须为正整数，按计价单位计")
    if unit is not None and not _UNIT.fullmatch(unit):
        raise ValueError("unit 须为计价单位，例如 件、套、箱")
    if values.get("tiers") is not None:
        values["tiers"] = _host_tiers(values["tiers"])
    for name, value in values.items():
        texts = [f"{k}：{v}" for k, v in value.items()] if isinstance(value, dict) else [value]
        if any(isinstance(v, str) and _CONTACT.search(v) for v in texts):
            raise ValueError(f"{name} 含旺旺、钉钉或联系人，请先删去")
    return values
