"""Compare one membership at a time against the same all-in, no-new-fee order."""

from comparison import fen, text, yuan


def _signed(amount):
    return "-" + yuan(-amount) if amount < 0 else yuan(amount)


def _count(value, field):
    if value is not None and (type(value) is not int or not 0 <= value < 10 ** 7):
        raise ValueError(f"{field} 须为小于一千万的非负整数，未知用 null")
    return value


def _threshold(count, limit):
    return count if limit == "unlimited" or count <= limit else None


def compare_memberships(data):
    """Only eligible, already planned orders earn benefits. A dearer benefit can be skipped."""
    if not isinstance(data, dict) or data.get("schema") != "shopping-membership/1":
        raise ValueError("需要 shopping-membership/1")
    period = text(data.get("period"), 80)
    orders = _count(data.get("orders"), "orders")
    minimum = fen(data.get("min_saving", 0))
    if minimum is None:
        raise ValueError("请填写最低节省金额或省略 min_saving")
    baseline = fen(data.get("baseline"))
    if data.get("baseline_verified") is not True:
        baseline = None
    ordinary = baseline * orders if baseline is not None and orders is not None else None
    candidates = data.get("plans")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("plans 须为非空会员方案列表")
    plans, pending, names = [], [], set()
    best_saving, recommend = 0, []
    for plan in candidates:
        if not isinstance(plan, dict):
            raise ValueError("每个会员方案须为对象")
        name = text(plan.get("name"), 40)
        if name in names:
            raise ValueError("会员方案名称重复")
        names.add(name)
        fee, price = fen(plan.get("fee")), fen(plan.get("price"))
        limit = plan.get("limit")
        if limit != "unlimited":
            _count(limit, "limit")
        blockers = []
        if baseline is None:
            blockers.append("未核实不新增会员时同需求的最低可用到手价")
        if fee is None or price is None:
            blockers.append("缺少核算期内新增会费或权益单到手价")
        if limit is None:
            blockers.append("有效使用次数上限未核实")
        if plan.get("verified") is not True:
            blockers.append("未核实会费、价格、资格、门槛或有效期")
        if blockers:
            pending.append({"name": name, "blockers": blockers})
            continue

        saving = baseline - price
        even = 0 if fee == 0 else None
        ahead = target = None
        if saving > 0:
            even = _threshold((fee + saving - 1) // saving, limit)
            ahead = _threshold(fee // saving + 1, limit)
            target = _threshold((fee + max(1, minimum) + saving - 1) // saving, limit)
        uses = total = net = None
        if orders is not None:
            uses = orders if limit == "unlimited" else min(orders, limit)
            if saving <= 0:
                uses = 0
            net = uses * saving - fee
            total = ordinary - net
            if net >= minimum and net > best_saving:
                best_saving, recommend = net, [name]
            elif net == best_saving and net > 0:
                recommend.append(name)
        plans.append({"name": name, "fee": yuan(fee), "price": yuan(price), "limit": limit,
                      "per_order_saving": _signed(saving), "break_even_orders": even,
                      "first_saving_orders": ahead, "target_orders": target, "uses": uses, "total": yuan(total),
                      "net_saving": None if net is None else _signed(net)})

    return {"schema": "shopping-membership-report/1", "currency": "CNY", "period": period,
            "orders": orders, "min_saving": yuan(minimum), "baseline": yuan(baseline), "baseline_total": yuan(ordinary),
            "plans": plans, "pending": pending, "recommend": recommend}
