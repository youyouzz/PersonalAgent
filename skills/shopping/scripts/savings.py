"""Offline spending decisions on top of the shopping skill's verified quotes."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core import market
from core.receipts import read_json
from comparison import WHOLESALE, compare, fen, product_key, text, yuan
from membership import compare_memberships


def _unknown(value):
    return not value or value.lower() in ("?", "-", "unknown", "未知", "待核", "不详", "未核实")


def _count(value):
    if type(value) is not int or not 1 <= value < 10 ** 7:
        raise ValueError("need 和 packs 须为小于一千万的正整数")
    return value


def _quotes(batch):
    """Keep normal and conditional prices apart, including on the same SKU."""
    scenarios = defaultdict(dict)
    for row in batch["offers"]:
        buy = row["buy"]
        if not isinstance(buy, dict) or buy.keys() - {
                "id", "verified", "packs", "member_fee", "coupon_min", "filler", "exchange", "alternative"}:
            raise ValueError("请核对 buy 的字段")
        if row["source"] in (WHOLESALE, "xianyu") and "packs" in buy:
            raise ValueError("1688 按 quantity 计，闲鱼按一条挂牌计，不填 packs")
        packs = _count(buy.get("packs", 1))
        if packs > 1 and row.get("price") is not None:
            # One verified unit price, one order. Shipping, tax and discounts apply only once.
            row = dict(row, price=yuan(fen(row["price"]) * packs))
        group = scenarios[tuple(sorted(row.get("conditions", [])))]
        key = product_key(row)
        if key in group:
            raise ValueError("同一规格和优惠条件重复，请核对后只留一个报价")
        group[key] = row
    quotes = {}
    seen = set()
    for group in scenarios.values():
        # Check shared reading receipts once. Only the prices differ between scenarios.
        context = {"schema": batch["schema"]} if quotes else batch
        report = compare(dict(context, offers=list(group.values())))
        rows = report["pending"] + [q for g in report["groups"] for q in g["offers"]]
        for quote in rows:
            row = group[quote["key"]]
            name = text(row["buy"]["id"], 40)
            identity = (quote["key"], tuple(quote["conditions"]))
            if identity in seen or name in quotes:
                raise ValueError("报价标识或同一规格的优惠条件重复")
            seen.add(identity)
            quotes[name] = (row, quote)
    return quotes


def _deal(buy, quote, blockers):
    """Uncredited order costs and coupon eligibility, all in fen."""
    terms = quote["conditions"]
    note = quote.get("price_note", "")
    if note.endswith("起") or any(word in note for word in ("起步价", "起价", "定金", "订金", "预估", "未核实")):
        blockers.append("价格说明仍为起价、定金或未核实的估价")
    for label, condition in (("会员", "member"), ("拼单", "group_buy"), ("拼团", "group_buy"),
                             ("新人", "new_user"), ("新客", "new_user")):
        if label in note and condition not in terms:
            blockers.append(f"价格说明与已核实的优惠条件不符，请复核{label}资格")
    if "trade_in" in terms:
        blockers.append("以旧换新另有旧物代价，单独核算")
    fee = fen(buy.get("member_fee"))
    if "member" in terms and fee is None:
        blockers.append("本次新增会费未核实")
    if fee is not None and "member" not in terms:
        raise ValueError("member_fee 仅用于 member 报价")
    minimum = fen(buy.get("coupon_min"))
    filler = fen(buy.get("filler", 0))
    if "coupon" in terms:
        if minimum is None:
            blockers.append("用券门槛未核实")
        elif minimum:
            if not fen(quote["discount"]) or "券后" in note:
                blockers.append("有门槛的券需核对券前商品金额和未扣优惠")
            elif quote["price"] and filler is not None:
                goods = fen(quote["price"]) * (quote.get("quantity") or 1)
                if goods + filler < minimum:
                    blockers.append("参与满减的商品金额不足，运税和会费不计门槛")
        if "券后" in note and fen(quote["discount"]):
            blockers.append("请拆清券后价和额外优惠，避免重复扣减")
    elif minimum is not None:
        raise ValueError("coupon_min 仅用于 coupon 报价")
    if filler is None:
        blockers.append("凑单支出未核实")
    return fee, minimum, filler


def _classify(name, row, quote, target, request):
    buy = row["buy"]
    blockers = list(quote["blockers"])
    if quote["available"] is not True and not blockers:
        blockers.append("可购状态未核实")
    if buy.get("verified") is not True:
        blockers.append("尚未确认硬条件、本轮时效或整单适用性")
    if not quote["conditions"] and row.get("conditions_met") is False:
        blockers.append("报价标记为不满足购买条件")
    packs = quote.get("quantity", buy.get("packs", 1))
    stock = market.stock(row.get("stock"), strict=False)
    if not quote["listing"] and "quantity" not in quote and stock is not None and stock < packs:
        blockers.append("库存不足本次购买量")
    match = quote["match"]
    units = match["units"] * packs if match and packs else None
    if units and units < request["need"]:
        blockers.append("本单不足所需数量")
    material = (quote["material"] or {}).get("value")
    if request.get("require_material", True) and _unknown(material):
        blockers.append("缺少所选规格的材质证据")
    exchange = buy.get("exchange")
    if exchange != "none":
        exchange = yuan(fen(exchange))
    if request.get("require_exchange") and exchange in (None, "none"):
        blockers.append("要求能换货且费用已知")
    fee, minimum, filler = _deal(buy, quote, blockers)
    alternative = text(buy["alternative"]) if "alternative" in buy else None
    if alternative and _unknown(alternative):
        blockers.append("替代方案的差异未核实")
    if quote["listing"] or quote["condition"] != "new":
        section = "resale"
        if _unknown(quote.get("condition_note")):
            blockers.append("缺少成色和瑕疵说明")
    elif "quantity" in quote:
        section = "wholesale"
    elif alternative:
        section = "alternatives"
    else:
        section = "same"
    if match and not alternative:
        if (not target["match"] or any(match[k] != target["match"][k] for k in ("model", "size", "version"))
                or material != (target["material"] or {}).get("value")):
            blockers.append("货号、尺码、版本或材质未对齐，不能按同款比")
        elif section == "same" and units == request["need"] and match["units"] != target["match"]["units"]:
            blockers.append("套装件数不同，请单独核实是否可以替代")
    if units and units > request["need"]:
        section = "surplus"
    spend = None if blockers else fen(quote["total"]) + (fee or 0) + filler
    result = {k: quote[k] for k in ("key", "url", "observed_at", "match", "material", "condition",
                                     "conditions", "mode", "gaps", "shipping", "discount", "listing",
                                     "unit", "quantity", "moq", "tier", "variant") if k in quote}
    result.update(id=name, units=units, extra_units=None if not units else max(0, units - request["need"]),
                  alternative=alternative, condition_note=quote.get("condition_note"),
                  tax=quote.get("tax", "0.00"), member_fee=yuan(fee), coupon_min=yuan(minimum), filler=yuan(filler),
                  exchange=exchange, blockers=blockers, spend=yuan(spend))
    if spend is not None:
        result.update(goods=quote.get("subtotal", quote["price"]),
                      after_exchange=None if exchange in (None, "none") else yuan(spend + fen(exchange)))
    return ("pending" if blockers else section), result


def compare_spending(batch):
    if (not isinstance(batch, dict) or batch.get("schema") != "shopping-batch/1"
            or not isinstance(batch.get("offers"), list) or not batch["offers"]):
        raise ValueError("请提供带 savings 和报价的 shopping-batch/1")
    request = batch.get("savings")
    if not isinstance(request, dict) or request.keys() - {
            "need", "baseline", "min_saving", "require_material", "require_exchange"}:
        raise ValueError("请核对 savings 的字段")
    for field in ("require_material", "require_exchange"):
        if field in request and type(request[field]) is not bool:
            raise ValueError(f"{field} 须为布尔值")
    need = _count(request["need"])
    baseline = text(request["baseline"], 40)
    minimum = fen(request.get("min_saving", 0))
    if minimum is None:
        raise ValueError("请填写最低节省金额或省略 min_saving")
    quotes = _quotes(batch)
    if baseline not in quotes:
        raise ValueError("baseline 须引用本轮报价的 buy.id")
    target = quotes[baseline][1]
    groups = {k: [] for k in ("same", "alternatives", "resale", "wholesale", "surplus", "pending")}
    base = None
    for name, (row, quote) in quotes.items():
        section, item = _classify(name, row, quote, target, request)
        groups[section].append(item)
        if name == baseline and section == "same":
            base = fen(item["spend"])
    for section in ("same", "alternatives"):
        items = groups[section]
        items.sort(key=lambda r: (fen(r["spend"]), r["id"]))
        for item in items:
            diff = None if base is None else base - fen(item["spend"])
            item.update(saved=None if diff is None else yuan(max(0, diff)),
                        extra_cost=None if diff is None else yuan(max(0, -diff)),
                        meets_min=None if diff is None else diff > 0 and diff >= minimum)
    same = groups["same"]
    switch = [r["id"] for r in same if r["meets_min"] and r["spend"] == same[0]["spend"]]
    return {"schema": "shopping-savings-report/1", "currency": "CNY", "need": need,
            "baseline": baseline, "baseline_spend": yuan(base), "min_saving": yuan(minimum),
            "switch_to": switch, **groups, "coverage": batch.get("coverage", []),
            "notice": "只按本轮同款新品、恰好够用的实付建议换购。替代、挂牌、批发和多买另列。"
                      "基线不可用时不报节省额。换货另算，未核实的价格不参与。"}


def main():
    cli = argparse.ArgumentParser(description="从标准输入离线核算本次整单支出或会员回本次数，不保存")
    cli.parse_args()
    try:
        data = read_json(sys.stdin)
        if isinstance(data, dict) and data.get("schema") == "shopping-membership/1":
            report = compare_memberships(data)
        else:
            report = compare_spending(data)
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    except ValueError as exc:
        cli.error(str(exc))
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError):
        cli.error("请检查完整的商品报价、核算条件和字段类型")


if __name__ == "__main__":
    main()
