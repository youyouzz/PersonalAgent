"""Offline, equal-horizon household comparisons. All examples are conditional."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
import re

from comparison import fen

CENT = Decimal("0.01")


def money(value):
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def count(value, name, low=1, high=10**6):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} 须为 {low} 到 {high} 的整数")
    return value


class Missing(ValueError):
    """A needed fact is absent. Do not rank an incomplete scenario."""


class Plan:
    def __init__(self, values, months):
        self.p = values
        self.months = months
        self.items = {}
        self.detail = {}
        self.unknown = {}
        self.credit = Decimal(0)
        self.time = Decimal(0)
        self.focus = None

    def number(self, key, low=0, high=10**6):
        value = self.p.get(key)
        if value is None:
            raise Missing(f"待核 {key}")
        return count(value, key, low, high)

    def rate(self, key, high=10**6):
        value = self.p.get(key)
        if value is None:
            raise Missing(f"待核 {key}")
        if type(value) not in (int, str) or not re.fullmatch(r"\d{1,9}(?:\.\d{1,8})?", str(value)):
            raise ValueError(f"{key} 用非负整数或小数字符串")
        if Decimal(value) > high:
            raise ValueError(f"{key} 超出范围")
        return Decimal(value)

    def fee(self, key):
        amount = fen(self.p.get(key))
        if amount is None:
            raise Missing(f"待核 {key}")
        return Decimal(amount) / 100

    def add(self, label, key, units=1, *, focus=False):
        if units:
            # Keep unknown charges as coefficients, never as free line items.
            if self.p.get(key) is None:
                self.unknown[key] = units
                return
            value = self.fee(key)
            self.items[label] = value * units
            if focus:
                self.focus = (key, units, value)

    def energy(self, kwh):
        self.detail["kWh"] = str(kwh.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))
        self.items["电费"] = kwh * self.rate("tariff")

    def supplies(self):
        # Original and replacement filters may have different lifetimes.
        initial = self.number("included")
        initial_life = self.number("initial_life", 1) if initial else 0
        left = max(0, self.months - initial * initial_life)
        needed = (left - 1) // self.number("interval", 1) + 1 if left else 0
        size = self.number("pack", 1) if needed else 0
        packs = (needed + size - 1) // size if needed else 0
        used = (min(initial, (self.months - 1) // initial_life + 1) if initial else 0) + needed
        self.detail.update(used=used, refill=needed, packs=packs, spare=initial + packs * size - used)
        self.add("主机或套装", "price", focus=True)
        self.add("首单运费", "shipping")
        self.add("耗材", "pack_price", packs, focus="watts" in self.p)
        if packs:
            orders = (packs - 1) // self.number("packs_per_order", 1) + 1
            self.detail["orders"] = orders
            self.add("补货运费", "postage", orders)
        self.add("自费维修", "repair")
        self.credit = self.fee("resale")
        if "watts" in self.p or "hours" in self.p:
            self.energy(self.rate("watts") * self.rate("hours", 24) * 365 * self.months / 12000)

    def clothes(self):
        wears = self.number("wears_month", 1) * self.months
        units = (wears - 1) // self.number("durability", 1) + 1
        self.detail.update(wears=wears, units=units)
        self.add("首件", "price", focus=True)
        self.add("首单运费", "shipping")
        self.add("换码损失", "exchange")
        self.add("复购含运", "repeat", units - 1)
        self.add("洗护增量", "care", wears)

    def glasses(self):
        units = (self.months - 1) // self.number("life", 1) + 1
        self.detail["pairs"] = units
        for label, key in (("套装", "price"), ("镜架", "frame"), ("两片", "lenses"),
                           ("验光", "exam"), ("加工调校", "fitting"), ("往返运费", "shipping")):
            self.add(label, key, units, focus=key == "frame")
        self.add("额外返工", "redo")

    def phone(self):
        cycle = self.number("life", 1)
        full, tail = divmod(self.months, cycle)
        units = full + bool(tail)
        service = self.number("service_month", 1)
        times = full * (cycle >= service) + (tail >= service)
        self.detail.update(units=units, full_cycles=full, partial_months=tail, services=times)
        self.add("首台", "price", focus=True)
        self.add("首单运费", "shipping")
        self.add("后续含运", "repeat", units - 1)
        self.add("电池及维修", "service", times)
        if full:
            self.credit += self.fee("resale") * full
        if tail:
            self.credit += self.fee(f"resale_{tail}")
        # A second threshold for a buyer expecting the same all-in price each cycle.
        self.detail["device_spend"] = money(sum(self.items.values()) - self.items.get("电池及维修", 0))

    def telecom(self):
        if self.number("mbps") < self.number("min_mbps"):
            raise Missing("带宽低于需求")
        if self.number("min_upload") and self.number("upload") < self.number("min_upload"):
            raise Missing("上行低于需求")
        term = self.number("term", 1)
        first = min(self.months, term)
        self.add("装机设备", "install")
        self.add("原约解约及转网", "switch")
        periods = (self.months - 1) // self.number("period", 1) + 1
        self.add("首期单宽带", "broadband")
        self.add("宽带续期", "broadband_renew", periods - 1)
        self.add("电话或融合月费", "mobile", first, focus=True)
        self.add("电话或融合续约", "renew", self.months - first)
        self.add("期末解约", "exit", int(self.months < self.number("commitment")))
        for label, key in (("超流量", "gb"), ("超通话", "minutes")):
            over = max(0, self.number("use_" + key) - self.number(key))
            self.add(label, key + "_price", over * self.months)
        self.detail["renewal_months"] = self.months - first
        self.detail["periods"] = periods

    def appliance(self):
        life = self.number("life", 1)
        self.add("新机或检修", "price")
        self.add("备件", "parts")
        self.add("送装或交通", "shipping")
        self.add("其余自费", "extra")
        self.credit = self.fee("resale")
        after = max(0, self.months - life)
        self.add("提前失效后换新含送装", "replacement", int(after > 0))
        if after and after > self.number("replacement_life", 1):
            raise Missing("需另核第二次换新")
        usage = self.rate("kwh_day") * (self.months - after)
        if after:
            usage += self.rate("replacement_kwh_day") * after
        self.energy(usage * 365 / 12)
        if not self.unknown:
            self.focus = ("all_in", 1, self.fee("price") + self.fee("parts") + self.fee("shipping"))

    def rent(self):
        trips = self.number("days", 0, 31) * 2 * self.months
        self.add("租金", "rent", self.months, focus=True)
        self.add("管理及每月杂费", "fees", self.months)
        self.add("通勤车费", "fare", trips)
        self.add("搬家", "move")
        self.add("违约", "penalty")
        self.add("重叠租期等", "other")
        self.detail["trips"] = trips
        self.time = self.hours = None
        if not trips or self.p.get("minutes") is not None:
            self.hours = Decimal(self.number("minutes", 0, 1440) * trips) / 60 if trips else Decimal(0)
            self.detail["hours"] = money(self.hours)
            if self.p.get("hour_value") is not None:
                self.time = Decimal(money(self.hours * self.fee("hour_value")))
                self.detail["time_value"] = money(self.time)

    def calculate(self, model):
        getattr(self, model)()
        self.items = {key: Decimal(money(v)) for key, v in self.items.items()}
        outlay = sum(self.items.values(), Decimal(0))
        self.known_net = outlay - self.credit
        items = {key: money(v) for key, v in self.items.items()}
        if self.unknown:
            return dict(pending="待核 " + "、".join(self.unknown), detail=self.detail, items=items)
        self.total = self.known_net
        if model == "clothes":
            self.detail["per_wear"] = money(self.total / self.detail["wears"])
        return dict(outlay=money(outlay), credit=money(self.credit), total=money(self.total),
                    monthly=money(self.total / self.months), detail=self.detail, items=items)


FIELDS = {
    "supplies": "price shipping included initial_life interval pack pack_price packs_per_order postage repair resale watts hours tariff",
    "clothes": "price shipping wears_month durability exchange repeat care",
    "glasses": "price shipping frame lenses exam fitting redo life",
    "phone": "price shipping repeat life service_month service resale",
    "telecom": ("min_mbps min_upload use_gb use_minutes mbps upload term commitment mobile broadband "
                "period broadband_renew install switch exit renew gb minutes gb_price minutes_price"),
    "appliance": "price shipping parts extra life replacement replacement_kwh_day replacement_life kwh_day tariff resale",
    "rent": "rent fees days fare minutes hour_value move penalty other",
}
# Holding these fixed is necessary for a fair comparison.
SHARED = {"clothes": {"wears_month"}, "telecom": {"min_mbps", "min_upload", "use_gb", "use_minutes"},
          "rent": {"days", "hour_value"}}


def limit_price(value):
    """Largest cent strictly below parity, including non-integral endpoints."""
    return money(value.quantize(CENT, rounding=ROUND_CEILING) - CENT) if value > 0 else None


def rent_limits(base, plan, months):
    # Both rent quotes can be missing. The necessary drop depends only on other costs.
    def nonrent(p):
        return p.known_net - p.items.get("租金", 0)

    def minimum(total):
        return money((total / months).quantize(CENT, rounding=ROUND_FLOOR) + CENT)

    extra = nonrent(plan) - nonrent(base)
    limits = {"min_rent_drop": minimum(extra)}
    if base.hours is not None and plan.hours is not None:
        limits["extra_hours"] = money(plan.hours - base.hours)
    if base.time is not None and plan.time is not None:
        diff = plan.time - base.time
        limits["min_drop_with_time"] = minimum(extra + diff)
        if not (base.unknown or plan.unknown):
            limits["saved_with_time"] = money(base.total - plan.total - diff)
    return limits


def compare(case):
    model = case["model"]
    if case.get("schema") != "shopping-cost/1" or model not in FIELDS:
        raise ValueError("需要 shopping-cost/1 和已支持的 model")
    months = count(case.get("months", 36), "months", 1, 600)
    common, rows, baseline = case["common"], case["plans"], case["baseline"]
    if not isinstance(rows, dict) or baseline not in rows or not 1 <= len(rows) <= 30:
        raise ValueError("请检查 plans 和 baseline")
    results, calculated = {}, {}
    for name, row in rows.items():
        if not re.fullmatch("[a-z][a-z0-9_]*", name) or name == "common":
            raise ValueError("方案代号请用小写英文开头，后接小写字母、数字或下划线")
        if row.keys() & SHARED.get(model, set()):
            raise ValueError("使用需求只在 common 中统一指定")
        values = {**common, **row}
        for key in values.keys() - set(FIELDS[model].split()) - {"label", "eligible"}:
            if not (model == "phone" and re.fullmatch("resale_[1-9][0-9]*", key)):
                raise ValueError(f"未知参数 {key}")
        result = results[name] = dict(label=row["label"], total=None, saved=None)
        if row.get("eligible") is False:
            result["pending"] = "不满足使用条件"
            continue
        plan = Plan(values, months)
        try:
            result.update(plan.calculate(model))
        except Missing as exc:
            result["pending"] = str(exc)
            continue
        calculated[name] = plan
        if row.get("eligible") is not True and not plan.unknown:
            result["pending"] = "适用性待核，仅列试算，不能推荐"
    base = calculated.get(baseline)
    if base and "pending" not in results[baseline]:
        for name, plan in calculated.items():
            result = results[name]
            if plan.unknown:
                if len(plan.unknown) == 1:
                    key, units = next(iter(plan.unknown.items()))
                    result["threshold"] = {"field": key, "max_to_save": limit_price(
                        (base.total - plan.known_net) / units)}
                continue
            delta = base.total - plan.total
            if "pending" not in result:
                result["saved"] = money(delta)
            if name == baseline:
                continue
            if plan.focus:
                key, units, value = plan.focus
                result["threshold"] = {"field": key, "max_to_save": limit_price(value + delta / units)}
            if model == "phone":
                result["max_each_delivered"] = limit_price(
                    (Decimal(plan.detail["device_spend"]) + delta) / plan.detail["units"])
    if model == "rent" and base and base.unknown.keys() <= {"rent"}:
        for name, plan in calculated.items():
            if name != baseline and plan.unknown.keys() <= {"rent"}:
                results[name]["commute"] = rent_limits(base, plan, months)
    cheaper = [k for k, r in results.items() if r["saved"] and Decimal(r["saved"]) > 0]
    best = [k for k in cheaper if calculated[k].total == min(calculated[i].total for i in cheaper)]
    return dict(months=months, baseline=baseline, results=results, cheaper_in_scenario=best)
