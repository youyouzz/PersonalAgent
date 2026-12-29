"""Conservative same-product comparisons. All arithmetic is in integer fen.

A 1688 price is per pricing unit and depends on the order quantity. It becomes an order total
only for a verified quantity, unit, MOQ, tier and tax, and ranks only against wholesale orders
of the same size and unit, never against one retail item.
"""

from collections import defaultdict
import re

from core import market
from core.platforms import adapter, timestamp
from core.receipts import checked_results, fingerprint

DEFAULT_MARKETS = ("taobao", "pinduoduo")
WHOLESALE = "1688"
MARKETS = (*DEFAULT_MARKETS, "xianyu", WHOLESALE)
CONDITIONS = ("coupon", "member", "subsidy", "trade_in", "region", "new_user", "group_buy", "other")
ORDER_FIELDS = ("unit", "moq", "quantity", "tiers")
_UNIT = re.compile(r"[\u4e00-\u9fffA-Za-z]{1,6}")
_SKU = re.compile(r"[1-9][0-9]{4,19}")


def text(value, length=140):
    if not isinstance(value, str) or re.search(r"(?i)cookie|token|sessionid", value):
        raise ValueError("请只提供简短脱敏文字，不含凭据")
    return market.text(value, length, strict=True)


def identifier(value):
    if not isinstance(value, str) or value != market.numeric_id(value):
        raise ValueError("商品和规格 ID 须为数字字符串")
    return value


def fen(value):
    if value is None:
        return None
    if type(value) not in (int, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", str(value)):
        raise ValueError("金额用非负整数元或至多两位小数的字符串，未知用 null")
    whole, _, fraction = str(value).partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


def yuan(value):
    return None if value is None else f"{value // 100}.{value % 100:02d}"


def _count(value, name):
    if value is None:
        return None
    if type(value) is not int or not 1 <= value < 10 ** 7:
        raise ValueError(f"{name} 须为小于一千万的正整数，按计价单位计")
    return value


def _unit(value):
    if value is None:
        return None
    if not isinstance(value, str) or not _UNIT.fullmatch(value):
        raise ValueError("unit 须为计价单位，例如 件、套、箱")
    return value


def _tiers(value):
    """{"起订量": "单价"} as [(起订量, 分)] in quantity order. Prices may not rise with quantity."""
    if value is None:
        return None
    if not isinstance(value, dict) or not 1 <= len(value) <= 20:
        raise ValueError("tiers 须为 {起订量: 单价}，至多 20 档")
    table = []
    for start, amount in value.items():
        if not (isinstance(start, str) and re.fullmatch(r"[1-9][0-9]{0,6}", start)) or not fen(amount):
            raise ValueError("阶梯价的起订量须为正整数，单价须大于 0")
        table.append((int(start), fen(amount)))
    table.sort()
    if any(later > earlier for (_, earlier), (_, later) in zip(table, table[1:])):
        raise ValueError("阶梯价不应随采购量上涨，请核对原页面")
    return table


def product_key(row):
    source = row["source"]
    if source not in MARKETS:
        raise ValueError("仅接受已登记的电商平台")
    item = identifier(row["item_id"])
    sku = identifier(row["sku_id"]) if row.get("sku_id") is not None else None
    if source == "xianyu" and sku:
        raise ValueError("闲鱼按单件识别")
    key = f"{source}:{item}"
    if sku:
        key += f":{sku}"
    if source == "pinduoduo" and row.get("scope") == "detail":
        mode = row.get("mode")
        if mode not in (None, "single", "group"):
            raise ValueError("拼多多购买方式须为 single 或 group")
        if not sku and row.get("variant"):
            key += ":" + fingerprint(text(row["variant"]))
        key += ":" + (mode or "unknown")
    if source == WHOLESALE:
        if not sku and row.get("variant"):
            key += ":" + fingerprint(text(row["variant"]))
        quantity = _count(row.get("quantity"), "quantity")
        if quantity:
            # One price series per order size and pricing unit.
            key += f":x{quantity}{_unit(row.get('unit')) or ''}"
    return key


def product_url(row):
    item = row["item_id"]
    platform = adapter(row["source"])
    if row["source"] != "taobao":
        return platform.canonical(item)
    url = platform.canonical(item, row.get("site") == "tmall")
    return url + (f"&skuId={row['sku_id']}" if row.get("sku_id") else "")


def _match(row):
    match = row.get("match")
    if not match:
        return None
    if not isinstance(match, dict) or match.keys() != {"model", "size", "units", "version"}:
        raise ValueError("match 须包含 model、size、units、version")
    units = match["units"]
    if type(units) is not int or not 1 <= units <= 10000:
        raise ValueError("units 是已核实的每套件数")
    fields = {k: text(match[k], 80) for k in ("model", "size", "version")}
    if any(v.lower() in ("?", "-", "unknown", "未知", "待核", "不详") for v in fields.values()):
        return None
    return dict(fields, units=units)


def _variant_known(row):
    if row["scope"] == "card":
        return False
    if row["source"] == "xianyu" or row.get("sku_id"):
        return True
    return row["source"] != "taobao" and bool(row.get("variant"))


def _review_conflict(row, review):
    """Why a review marked as this variant cannot count. IDs only, never the review's wording."""
    ref = review.get("key")
    if ref is not None:
        if not isinstance(ref, str):
            raise ValueError("评价的 key 须为 prepare 给出的商品标识")
        source, _, rest = ref.partition(":")
        parts = rest.split(":")
        if (source, parts[0]) != (row["source"], row["item_id"]):
            return "评价来自其他商品"
        if row.get("sku_id") and len(parts) > 1 and _SKU.fullmatch(parts[1]) and parts[1] != row["sku_id"]:
            return "评价来自同商品的其他 SKU"
    if not _variant_known(row):
        return "报价尚未核实具体规格"
    return None


def _evidence(row, gaps):
    material = row.get("material")
    if material is not None:
        if not isinstance(material, dict) or material.get("via") not in ("parameter", "label", "image"):
            raise ValueError("材质仅采信参数表、标签或详情图的明确标注")
        material = {"value": text(material["value"]), "via": material["via"]}
    else:
        gaps.append("材质未核实")
    specs = row.get("specs") or {}
    if not isinstance(specs, dict) or len(specs) > 80:
        raise ValueError("规格参数应为键值表")
    specs = {text(k, 60): text(v, 300) for k, v in specs.items() if v not in (None, "")}
    notes = {k: text(row[k], 300) for k in ("price_note", "estimate_note", "shop", "location", "condition_note",
                                           "excerpt", "warranty", "missing_parts", "delivery") if row.get(k)}
    if row.get("status"):
        notes["status"] = text(row["status"], 30)
    if row.get("group_price") is not None:
        notes["group_price"] = yuan(fen(row["group_price"]))
    if row.get("estimate") is not None:
        notes["estimate"] = yuan(fen(row["estimate"]))
    reviews = []
    for review in row.get("reviews", []):
        kind = review["kind"]
        if kind not in ("negative", "followup", "other") or type(review.get("matched")) is not bool:
            raise ValueError("评价须标明类型及是否对应此规格")
        entry = {"kind": kind, "matched": review["matched"], "excerpt": text(review["excerpt"], 180)}
        conflict = _review_conflict(row, review) if review["matched"] else None
        if conflict:
            entry["conflict"] = conflict
        reviews.append(entry)
    disputed = sum("conflict" in r for r in reviews)
    if disputed:
        gaps.append(f"{disputed} 条标为同规格的评价对不上本规格，未计入")
    for kind, label in (("negative", "差评"), ("followup", "追评")):
        if not any(r["matched"] and r["kind"] == kind and "conflict" not in r for r in reviews):
            gaps.append(f"缺少同规格{label}样本")
    return {"material": material, "specs": specs, "reviews": reviews, **notes}


def _order(row, price, tax, blockers):
    """(quantity, terms) of a 1688 offer. A unit price counts only at a verified quantity and tier."""
    unit, moq = _unit(row.get("unit")), _count(row.get("moq"), "moq")
    quantity, table = _count(row.get("quantity"), "quantity"), _tiers(row.get("tiers"))
    if not row.get("variant") and not row.get("sku_id"):
        blockers.append("未核实 1688 所选规格")
    if unit is None:
        blockers.append("计价单位未核实")
    if moq is None:
        blockers.append("起批量未核实")
    elif table and table[0][0] != moq:
        blockers.append("起批量与阶梯价起点不一致")
    tier = None
    if quantity is None:
        blockers.append("采购量未定")
    elif (moq is not None and quantity < moq) or (table and quantity < table[0][0]):
        blockers.append("采购量低于起批量，可按起批量另算最低采购支出")
    elif table:
        tier = max(t for t in table if t[0] <= quantity)
        if price is not None and tier[1] != price:
            blockers.append("单价与采购量对应的阶梯价不符")
    stock = market.stock(row.get("stock"), strict=False)
    if quantity and stock is not None and 0 < stock < quantity:
        blockers.append("所选规格库存少于采购量")
    if tax is None:
        blockers.append("税费或开票加价未核实")
    return quantity, {"unit": unit, "moq": moq, "quantity": quantity, "tier": tier and tier[0],
                      "tiers": table and {str(start): yuan(amount) for start, amount in table}}


def assess(row):
    key = product_key(row)
    scope = row["scope"]
    if scope not in ("card", "detail", "sku") or (scope == "sku" and row["source"] != "taobao"):
        raise ValueError("请注明商品卡片、详情或 SKU 的读取范围")
    wholesale = row["source"] == WHOLESALE
    if not wholesale and any(row.get(k) is not None for k in ORDER_FIELDS):
        raise ValueError("计价单位、起批量、采购量和阶梯价只用于 1688 批发报价")
    blockers, gaps = [], []
    condition = row.get("condition") or "unknown"
    if condition not in ("new", "used", "refurbished", "unknown"):
        raise ValueError("成色须为 new、used、refurbished 或 unknown")
    if condition == "unknown":
        blockers.append("成色未核实")
    if scope == "card":
        blockers.append("仅读到搜索卡片")
    if row["source"] == "taobao" and not row.get("sku_id"):
        blockers.append("淘宝或天猫未核实具体 SKU")
    match = _match(row)
    if not match:
        blockers.append("型号、尺寸、件数或版本未核齐")
    for flag in ("price_verified", "conditions_met", "available"):
        if flag in row and row[flag] is not None and type(row[flag]) is not bool:
            raise ValueError(f"{flag} 请使用布尔值或 null")
    unsellable = (row.get("stock") in (0, "0", "无货", "售罄", "缺货") or row.get("saleable") is False
                  or row.get("status") in ("已售", "已售出", "已下架", "已卖出", "sold", "sold_out"))
    if row.get("available") is True and unsellable:
        blockers.append("标为可买，但库存或在售状态显示不可买")
    elif row.get("available") is False or unsellable:
        blockers.append("不可购买")
    elif row.get("available") is None:
        gaps.append("库存未核实")
    observed = timestamp(row["observed_at"]) if row.get("observed_at") else None
    if not observed:
        blockers.append("缺少观察时间")
    price, shipping, discount, tax = (fen(row.get(k)) for k in ("price", "shipping", "discount", "tax"))
    if not wholesale and "tax" in row and tax is None:
        blockers.append("额外税费未核实")
    discount = discount or 0
    terms = row.get("conditions", [])
    if not isinstance(terms, list) or not all(t in CONDITIONS for t in terms) or len(set(terms)) != len(terms):
        raise ValueError("请逐项列出适用的优惠条件")
    price_note = row.get("price_note") or ""
    if "券后" in price_note and "coupon" not in terms:
        terms = [*terms, "coupon"]
    if "券后" in price_note and discount and set(terms) <= {"coupon", "group_buy"}:
        raise ValueError("券后展示价不能再次扣除同一张券")
    if row["source"] == "pinduoduo":
        if not row.get("variant") and not row.get("sku_id"):
            blockers.append("未核实拼多多所选规格")
        if not row.get("mode"):
            blockers.append("未区分单买和拼单")
        if row.get("mode") == "group" and "group_buy" not in terms:
            terms = [*terms, "group_buy"]
        if row.get("mode") == "single" and "group_buy" in terms:
            raise ValueError("单买报价不能含拼单优惠")
    quantity, order = _order(row, price, tax, blockers) if wholesale else (1, None)
    subtotal = None if price is None or quantity is None else price * quantity
    if discount and (not terms or (subtotal is not None and discount > subtotal)):
        raise ValueError("额外优惠须列明条件且不能超过原价")
    if not price or not row.get("price_verified"):
        blockers.append("具体规格价格未核实")
    if shipping is None:
        blockers.append("运费或自提成本未知")
    if terms and not row.get("conditions_met"):
        blockers.append("价格或优惠条件未确认")
    total = None if blockers else subtotal + shipping + (tax or 0) - discount
    listing = row["source"] == "xianyu"
    evidence = _evidence(row, gaps)
    if listing:
        gaps.append("闲鱼为挂牌价，另核成色、缺件、保修与交付")
    result = {"key": key, "url": product_url(row), "scope": scope, "observed_at": observed,
              "mode": row.get("mode") if row["source"] == "pinduoduo" else None,
              "available": row.get("available"), "price_verified": row.get("price_verified", False),
              "title": text(row["title"], 300) if row.get("title") else None,
              "variant": text(row["variant"], 300) if row.get("variant") else None,
              "match": match, "condition": condition, "listing": listing,
              "price": yuan(price), "shipping": yuan(shipping), "discount": yuan(discount),
              "conditions": sorted(terms), "conditions_met": row.get("conditions_met") if terms else None,
              "total": yuan(total), "blockers": blockers, "gaps": gaps, **evidence}
    if order is not None:
        # The order total is exact. The per-unit share is rounded half up and only for reading.
        result.update(order, subtotal=yuan(subtotal), tax=yuan(tax),
                      unit_total=None if total is None else yuan((2 * total + quantity) // (2 * quantity)))
    elif tax is not None:
        result["tax"] = yuan(tax)
    return result


def _check_xhs_reading(batch):
    """Replay each note against its own excerpts, including reads with no excerpt."""
    coverage, reading = batch.get("coverage", []), batch.get("reading", [])
    if not isinstance(coverage, list) or not all(isinstance(c, dict) for c in coverage):
        raise ValueError("无效的覆盖信息")
    entries = [c for c in coverage if c.get("source") == "xiaohongshu"
               or {"reading_refs", "requested_parts", "covered_parts"}.intersection(c)]
    if not entries:
        return
    from sources.xiaohongshu import xhs_source as xhs
    if not isinstance(reading, list) or not all(isinstance(r, dict) for r in reading):
        raise ValueError("无效的阅读材料")
    used = set()
    window = ("returned", "stop_reason", "limit")
    fields = {"source", "action", "status", "via", "missing", "error"}
    history = {"attempts", "reading_refs", *xhs.PART_FIELDS}

    def replay(entry):
        if not fields <= entry.keys() or entry.keys() - fields - history - {"target", *window}:
            raise ValueError("小红书覆盖字段有误")
        if not history.intersection(entry):
            # Old shopping drafts preserve action order but have no attempt history or part claims.
            return entry
        refs = entry.get("reading_refs")
        if (not isinstance(refs, list) or any(type(i) is not int or not 0 <= i < len(reading) for i in refs)
                or len(set(refs)) != len(refs) or used.intersection(refs)):
            raise ValueError("小红书摘录引用无效或重复")
        used.update(refs)
        items = []
        for i in refs:
            item = dict(reading[i])
            if item.pop("source", None) != xhs.SOURCE:
                raise ValueError("引用的摘录来自其他平台")
            item.setdefault("source_time", None)
            items.append(item)
        receipt = xhs.rebuild_receipt(entry, items, target=entry.get("target"), error=entry["error"],
                                      coverage={k: entry[k] for k in window if k in entry} or None)
        return xhs.validate_result(receipt)

    list(checked_results(entries, {xhs.SOURCE: (replay, xhs.BLOCK)}))
    if all("reading_refs" in c for c in entries) and any(
            item.get("source") == xhs.SOURCE and i not in used for i, item in enumerate(reading)):
        raise ValueError("小红书摘录缺少对应回执")


def compare(batch):
    if not isinstance(batch, dict) or batch.get("schema") != "shopping-batch/1" or not isinstance(batch.get("offers"), list):
        raise ValueError("需要 shopping-batch/1 或来源回执数组")
    _check_xhs_reading(batch)
    offers, pending = {}, []
    groups = defaultdict(list)
    for row in batch["offers"]:
        result = assess(row)
        key = result["key"]
        if key in offers and offers[key] != result:
            raise ValueError("同一轮同一 SKU 有多个报价，请先核对冲突")
        offers[key] = result
    for key in sorted(offers):
        r = offers[key]
        if r["blockers"]:
            pending.append(r)
        else:
            basis = [r["match"], r["condition"], r["listing"]]
            if "quantity" in r:
                basis.append([r["quantity"], r["unit"]])
            groups[fingerprint(basis)].append(r)
    ranked = []
    for _, rows in sorted(groups.items()):
        rows.sort(key=lambda r: (fen(r["total"]), r["key"]))
        first = rows[0]
        cheapest = [r["key"] for r in rows if r["total"] == first["total"]] if len(rows) > 1 else []
        wholesale = "quantity" in first
        group = {"match": first["match"], "condition": first["condition"],
                 "basis": "挂牌含交付成本" if first["listing"] else "批发整单含运费和税费" if wholesale else "到手价",
                 "lowest": cheapest, "offers": rows}
        if wholesale:
            group.update(quantity=first["quantity"], unit=first["unit"])
        ranked.append(group)
    notice = "只比较同组已核实价格。单一报价不判最低，评价仅代表已读样本。"
    if any("quantity" in r for r in offers.values()):
        notice += "1688 只在同一采购量和计价单位内比整单，不与零售单件混排；供应商名称、图片和工厂标签不能证明同厂。"
    return {"schema": "shopping-report/1", "currency": "CNY", "groups": ranked, "pending": pending,
            "coverage": batch.get("coverage", []), "samples": batch.get("samples", []),
            "reading": batch.get("reading", []), "notice": notice}
