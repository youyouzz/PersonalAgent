"""Query public cost examples, apply one-off shopping quotes and replay variants."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

from core.receipts import read_json
from lifecycle import compare

DATA = Path(__file__).resolve().parents[1] / "costs"


def register(commands):
    cli = commands.add_parser("cost", help="生活成本研究所，按同一需求比较长期净支出", allow_abbrev=False)
    cli.add_argument("query", nargs="?", help="中文品类、问题或代号。省略列目录，- 从标准输入读完整案例")
    cli.add_argument("--months", type=int, help="统一比较月数，默认 36")
    cli.add_argument("--baseline", help="改用指定方案代号作参照")
    cli.add_argument("--set", dest="changes", action="append", default=[], help="代号.字段=值，可重复")
    cli.add_argument("--quote", action="append", default=[], help="代号=buy.id，标准输入读带 savings 的原始报价")
    output = cli.add_mutually_exclusive_group()
    output.add_argument("--show", action="store_true", help="输出可修改、可回放的完整输入")
    output.add_argument("--json", action="store_true", help="输出输入、依据、逐项费用和情景结果")


def catalog():
    cases = {}
    for path in sorted(DATA.glob("*.json")):
        with path.open(encoding="utf-8") as stream:
            cases[path.stem] = read_json(stream)
    return cases


def lookup(cases, query):
    if query in cases:
        return cases[query]
    # 手机卡 is one product. Prefer specific names over generic repair actions.
    query = query.lower().replace("手机卡", "电话卡")
    hits = {k: {w for w in c["keywords"] if w.lower() in query} for k, c in cases.items()}
    if len(query.strip()) >= 2:
        for key, case in cases.items():
            if any(query in row["label"].lower() for row in case["plans"].values()):
                hits[key].add(query)
    keys = [k for k, words in hits.items() if words - {"维修", "换新"}] or [k for k in hits if hits[k]]
    if len(keys) != 1:
        raise ValueError("请指定一个品类，候选为 " + "、".join(keys or cases))
    return cases[keys[0]]


def period(query):
    # Never truncate a multi-digit number to its last digit.
    prefix = r"(未来|接下来|统一看|每隔|每)?"
    number = r"([0-9.]+|[零一二两三四五六七八九十百半]+)"
    spans = re.findall(prefix + number + r"\s*(年半|年|个月)(?!一换)", query)
    explicit = [(n, unit) for p, n, unit in spans if p and not p.startswith("每")]
    spans = explicit or [(n, unit) for p, n, unit in spans if not p]
    if len(spans) != 1:
        return None
    n, unit = spans[0]
    digits = "零一二三四五六七八九"
    n = n.replace("两", "二")
    if n == "半" and unit == "年":
        return 6
    if re.fullmatch("[0-9]+", n):
        value = int(n)
    elif n in digits and len(n) == 1:
        value = digits.index(n)
    elif re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", n):
        tens, ones = n.split("十")
        value = 10 * digits.index(tens or "一") + digits.index(ones or "零")
    else:
        raise ValueError("请用 --months 指定完整月数")
    return value if unit == "个月" else 12 * value + (6 if unit == "年半" else 0)


def assign(case, field, value):
    if field == "months":
        case["months"] = value
        return
    name, _, key = field.partition(".")
    common = case["common"]
    plan = common if name == "common" else case["plans"].get(name)
    age = case["model"] == "phone" and re.fullmatch("resale_[1-9][0-9]*", key)
    if (plan is None or key == "label" or not (key in plan or key in common or age)
            or not (value is None or type(value) in (str, int, bool))):
        raise ValueError("请用 --show 核对方案代号与参数")
    plan[key] = value


def override(case, changes):
    for change in changes:
        field, sep, value = change.partition("=")
        if not sep or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?|true|false|null", value):
            raise ValueError("用 --set 代号.参数=非负数、true、false 或 null")
        assign(case, field, value if "." in value else json.loads(value))


def apply_quotes(case, quotes, batch):
    from savings import compare_spending
    report = compare_spending(batch)
    if case["model"] not in ("clothes", "supplies", "phone") or report["need"] != 1:
        raise ValueError("仅衔接单件衣服、单套主机或单台手机。其他费用请逐项核对")
    verified = {r["id"]: r for k in ("same", "alternatives") for r in report[k]}
    for pair in quotes:
        name, _, offer = pair.partition("=")
        if name not in case["plans"] or offer not in verified:
            raise ValueError("请核对方案代号，只用已核整单同款或满足同一用途的替代")
        row = verified[offer]
        plan = case["plans"][name]
        model = row["match"]["model"].casefold()
        models = case.get("quote_models", {}).get(name, [])
        if model not in {m.casefold() for m in models}:
            raise ValueError("报价型号与案例名称未对齐，请核对后用自定义输入，勿移用其他型号的寿命与耗材")
        plan.update(price=row["spend"], shipping=0)
        case.setdefault("quotes", {})[name] = {k: row[k] for k in
                                               ("id", "url", "observed_at", "match", "spend", "alternative")}


def report(case):
    main = compare(case)
    variants = []
    for title, changes in case.get("variants", {}).items():
        other = deepcopy(case)
        for field, value in changes.items():
            name, _, key = field.partition(".")
            if key == "eligible" and case["plans"][name].get(key) is False:
                continue
            assign(other, field, value)
        variant = compare(other)
        variants.append(dict(title=title, changes=changes, **variant))
    return dict(schema="shopping-cost-report/1", currency="CNY", scenario=True, input=case,
                variants=variants, **main)


LABELS = {"used": "用量", "refill": "需补", "packs": "整包", "orders": "运费笔数", "spare": "剩余",
          "wears": "穿着次数", "units": "购买数", "per_wear": "每次", "pairs": "配镜次数", "kWh": "度电",
          "hours": "通勤小时", "time_value": "时间折价", "services": "预设维护次数", "partial_months": "末台未满周期月数",
          "renewal_months": "续约月数"}
FOCUS = {"pack_price": "每包货价", "price": "首次商品价", "frame": "每副镜架",
         "mobile": "首期每月卡费或融合费", "all_in": "本次含件及送装交通总价", "rent": "月租",
         "parts": "备件", "postage": "每单补货运费", "gb_price": "每超 1 GB", "shipping": "首单运费"}


def limits(row):
    lines = []
    if "threshold" in row:
        t = row["threshold"]
        bound = t["max_to_save"]
        lines.append("  其余不变要省钱，" + FOCUS.get(t["field"], t["field"]) +
                     (f'最多 {bound}' if bound else "降到零也不够"))
    if row.get("max_each_delivered"):
        lines.append(f'  若每台含运同价，每台最多 {row["max_each_delivered"]}')
    if "commute" in row:
        def drop(value):
            return f'月租至少降 {value}' if Decimal(value) > 0 else f'月租最多可涨 {abs(Decimal(value))}'
        c = row["commute"]
        lines.append("  只算现金，" + drop(c["min_rent_drop"]))
        if "extra_hours" in c:
            lines.append(f'  通勤时间变化 {Decimal(c["extra_hours"]):+} 小时')
        if "min_drop_with_time" in c:
            lines.append("  计入时间后，" + drop(c["min_drop_with_time"]))
        if "saved_with_time" in c:
            lines.append(f'  计时净省 {c["saved_with_time"]}')
    return lines


def readable(data):
    case = data["input"]
    lines = [f'{case["title"]} · {case["region"]} · {data["months"]} 个月 · 人民币',
             f'条件试算，非实时报价。原例需求　{case["need"]}', f'原例假设　{case["assumptions"]}']
    if data.get("overrides"):
        lines.append("本轮以这些改动为准　" + "，".join(data["overrides"]))
    if data.get("notice"):
        lines.append(data["notice"])
    for key, row in data["results"].items():
        title = f'{key} {row["label"]}'
        if row["total"] is None:
            lines.append(f'{title}　{row["pending"]}')
            lines.extend(limits(row))
            continue
        decision = row.get("pending", "参照" if key == data["baseline"] else "参照待核")
        if key != data["baseline"] and row["saved"] is not None:
            delta = Decimal(row["saved"])
            decision = f'{"净省" if delta > 0 else "净多花"} {abs(delta)}' if delta else "持平"
        lines.append(f'{title}　净支出 {row["total"]}，月均 {row["monthly"]}，{decision}')
        detail = [f'{k} {v}' for k, v in row["items"].items() if v != "0.00"]
        if row["credit"] != "0.00":
            detail.append(f'支出 {row["outlay"]}，扣回收 {row["credit"]}')
        detail.extend(f'{LABELS[k]} {v}' for k, v in row["detail"].items() if k in LABELS)
        if detail:
            lines.append("  " + "，".join(detail))
        lines.extend(limits(row))
    if data["cheaper_in_scenario"]:
        best = "、".join(data["cheaper_in_scenario"])
        lines.append(f'在本轮可比假设下，净支出最低且低于参照的是 {best}。')
    for variant in data["variants"]:
        def summary(k, r):
            return f'{k} ' + (r["pending"] if r["total"] is None else
                              r["total"] + ("（仅试算）" if r.get("pending") else ""))
        lines.append(f'若{variant["title"]}　' + "，".join(summary(k, r) for k, r in variant["results"].items()))
    lines.extend([f'核对　{case["check"]}', f'采集 {case["observed"]}，用 --show 看证据、参数和缺口'])
    return "\n".join(lines)


def run(args):
    if not args.query:
        if args.show or args.months is not None or args.changes or args.quote or args.baseline:
            raise ValueError("请先指定品类")
        rows = {k: c["title"] for k, c in catalog().items()}
        if args.json:
            return json.dumps(rows, ensure_ascii=False)
        return "\n".join(f"{k}　{title}" for k, title in rows.items())
    if args.query == "-":
        if args.quote:
            raise ValueError("标准输入一次只读一份材料")
        case = read_json(sys.stdin)
    else:
        case = lookup(catalog(), args.query)
        duration = period(args.query) if args.months is None else None
        if duration is not None:
            case["months"] = duration
    if args.months is not None:
        case["months"] = args.months
    if args.baseline:
        case["baseline"] = args.baseline
    override(case, args.changes)
    if args.quote:
        apply_quotes(case, args.quote, read_json(sys.stdin))
    data = report(case)
    data["overrides"] = args.changes + args.quote
    if args.query not in ("-", *case.get("keywords", [])) and not re.fullmatch("[a-z]+", args.query):
        data["notice"] = "问句只定位品类和单个期限，价格、用量等请用 --set 改写。多个期限以标题月数为准。"
    if args.json or args.show:
        return json.dumps(case if args.show else data, ensure_ascii=False, indent=2, allow_nan=False)
    return readable(data)
