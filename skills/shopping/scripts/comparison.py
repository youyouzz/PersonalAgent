"""Conservative same-product comparisons. All arithmetic is in integer fen."""

from collections import defaultdict
import re

from core import market
from core.platforms import adapter, timestamp
from core.receipts import fingerprint

DEFAULT_MARKETS = ("taobao", "pinduoduo")
MARKETS = (*DEFAULT_MARKETS, "xianyu")
CONDITIONS = ("coupon", "member", "subsidy", "trade_in", "region", "new_user", "group_buy", "other")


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
        reviews.append({"kind": kind, "matched": review["matched"], "excerpt": text(review["excerpt"], 180)})
    for kind, label in (("negative", "差评"), ("followup", "追评")):
        if not any(r["matched"] and r["kind"] == kind for r in reviews):
            gaps.append(f"缺少同规格{label}样本")
    return {"material": material, "specs": specs, "reviews": reviews, **notes}


def assess(row):
    key = product_key(row)
    scope = row["scope"]
    if scope not in ("card", "detail", "sku") or (scope == "sku" and row["source"] != "taobao"):
        raise ValueError("请注明商品卡片、详情或 SKU 的读取范围")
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
    if (row.get("available") is False or row.get("stock") in (0, "0", "无货", "售罄", "缺货")
            or row.get("saleable") is False
            or row.get("status") in ("已售", "已售出", "已下架", "已卖出", "sold", "sold_out")):
        blockers.append("不可购买")
    elif row.get("available") is None:
        gaps.append("库存未核实")
    observed = timestamp(row["observed_at"]) if row.get("observed_at") else None
    if not observed:
        blockers.append("缺少观察时间")
    price, shipping, discount = (fen(row.get(k)) for k in ("price", "shipping", "discount"))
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
    if discount and (not terms or (price is not None and discount > price)):
        raise ValueError("额外优惠须列明条件且不能超过原价")
    if not price or not row.get("price_verified"):
        blockers.append("具体规格价格未核实")
    if shipping is None:
        blockers.append("运费或自提成本未知")
    if terms and not row.get("conditions_met"):
        blockers.append("价格或优惠条件未确认")
    total = None if blockers else price + shipping - discount
    listing = row["source"] == "xianyu"
    evidence = _evidence(row, gaps)
    if listing:
        gaps.append("闲鱼为挂牌价，另核成色、缺件、保修与交付")
    return {"key": key, "url": product_url(row), "scope": scope, "observed_at": observed,
            "mode": row.get("mode") if row["source"] == "pinduoduo" else None,
            "available": row.get("available"), "price_verified": row.get("price_verified", False),
            "title": text(row["title"], 300) if row.get("title") else None,
            "variant": text(row["variant"], 300) if row.get("variant") else None,
            "match": match, "condition": condition, "listing": listing,
            "price": yuan(price), "shipping": yuan(shipping), "discount": yuan(discount),
            "conditions": sorted(terms), "conditions_met": row.get("conditions_met") if terms else None,
            "total": yuan(total), "blockers": blockers, "gaps": gaps, **evidence}


def compare(batch):
    if not isinstance(batch, dict) or batch.get("schema") != "shopping-batch/1" or not isinstance(batch.get("offers"), list):
        raise ValueError("需要 shopping-batch/1 或来源回执数组")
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
            groups[fingerprint([r["match"], r["condition"], r["listing"]])].append(r)
    ranked = []
    for _, rows in sorted(groups.items()):
        rows.sort(key=lambda r: (fen(r["total"]), r["key"]))
        cheapest = [r["key"] for r in rows if r["total"] == rows[0]["total"]] if len(rows) > 1 else []
        ranked.append({"match": rows[0]["match"], "condition": rows[0]["condition"],
                       "basis": "挂牌含交付成本" if rows[0]["listing"] else "到手价",
                       "lowest": cheapest, "offers": rows})
    return {"schema": "shopping-report/1", "currency": "CNY", "groups": ranked, "pending": pending,
            "coverage": batch.get("coverage", []), "samples": batch.get("samples", []),
            "reading": batch.get("reading", []),
            "notice": "只比较同组已核实价格。单一报价不判最低，评价仅代表已读样本。"}
