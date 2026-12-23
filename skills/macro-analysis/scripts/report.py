"""Markdown report assembled from independently cached sections."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

import cohort_factors
import demography
from models import backtest, baselines, forward, fx_return, fx_stats, growth, store_baselines

TITLES = {
    "safe_fx": "美元与港元", "safe_reserves": "外汇储备", "safe_flows": "银行结售汇",
    "nbs_year": "人口", "nbs_quarter": "经济与居民收入", "nbs_month": "物价、需求、就业与住房",
    "pbc_money": "货币与信用", "mof_debt": "地方政府债务",
    "mof_fiscal": "财政与税收", "customs_trade": "货物贸易",
}


def flatten(data):
    series = {}
    for rows in data.values():
        for period, row in rows.items():
            for key, value in row["values"].items():
                series.setdefault(key, {})[period] = value
    return series


def fmt(value):
    return f"{value:,.5f}".rstrip("0").rstrip(".")


def change(rows, key, p):
    old = rows.get(forward(p, -1), {}).get("values", {}).get(key)
    current = rows[p]["values"].get(key)
    return growth(current, old) if current is not None and old and old > 0 else None


def rate_table(rows):
    series = flatten({"fx": rows})
    p = max(rows)
    v = rows[p]["values"]
    yield "银行实际成交需另外计入点差和费用。正变动表示外币相对人民币升值。"
    yield "\n|中间价|人民币元|7日|30日|90日|1年|3年分位|5年分位|10年分位|"
    yield "|---|---:|---:|---:|---:|---:|---:|---:|---:|"
    for key, name in (("usd_cny", "美元"), ("hkd_cny", "港元")):
        stats = fx_stats(series[key])
        values = [f"{stats['changes'][k]:+.2f}%" if k in stats["changes"] else "—"
                  for k in ("7日", "30日", "90日", "1年")]
        values += [f"{stats['ranks'][k]:.1f}%" if k in stats["ranks"] else "—" for k in (3, 5, 10)]
        yield f"|{name}|{fmt(v[key])}|" + "|".join(values) + "|"
    cross = v["usd_cny"] / v["hkd_cny"]
    yield f"\n两项中间价折算约 **{cross:.4f} 港元/美元**。两种资产都承受人民币升值风险。分位为历史报价不高于当前价的比例。"
    yield "\n#### 同一持有期的换汇压力测试\n"
    yield "示例假设外币资产收益 3%，人民币收益 1.5%，往返综合成本 0.4%。两种外币分别测算，不代表可成交利率。"
    yield "\n|币种|外币跌 5%|汇率不变|外币涨 5%|追平人民币收益的期末汇率|"
    yield "|---|---:|---:|---:|---:|"
    for key, name in (("usd_cny", "美元"), ("hkd_cny", "港元")):
        q = v[key]
        sims = [fx_return([q], q * ratio, 3, 1.5, .4, 1) for ratio in (.95, 1, 1.05)]
        yield f"|{name}|" + "|".join(f"{s['cny_return']:+.2f}%" for s in sims) + f"|{sims[1]['break_even']:.5f}|"
    yield "\n表内为人民币计价的名义总回报。汇率下跌时，外币收益可能不足以抵消汇兑损失。"
    threshold = (1.015 / 1.03 - 1) * 100
    yield (f"\n若比较立即换汇与先持有人民币一个周期，假设两方案换汇成本相同，此后外币收益也相同，"
           f"等待结束时的购汇价格需比今天低约 {abs(threshold):.2f}%，才能弥补示例中的利差。")


def insights(feed, rows):
    p = max(rows)
    v = rows[p]["values"]
    def has(*names):
        return all(k in v for k in names)
    if feed == "safe_fx" and has("usd_cny", "hkd_cny"):
        yield from rate_table(rows)
    if has("settled", "sold"):
        diff = v["settled"] - v["sold"]
        yield f"当月银行结汇减售汇为 **{diff:+,.0f} 亿元**。这个差额还受企业结汇时点影响，无法单独推断资本流动。"
    if has("reserves"):
        yield f"月末外储 {v['reserves']:,.0f} 亿美元，汇率折算和资产价格变化也会影响余额。"
    if has("births", "deaths", "population") and v["population"] > 0:
        yield f"出生 {v['births']:g} 万人，死亡 {v['deaths']:g} 万人，自然增减 **{v['births']-v['deaths']:+g} 万人**。"
        yield "若公布数相对实际数高估 5% 或 10%，对应出生基数为 " + "、".join(
            f"{v['births']/k:.1f} 万人" for k in (1.05, 1.10)) + "。两者都是假设，单一公报无法识别高报幅度。"
        if has("population_65_plus"):
            yield f"65 岁及以上占年末人口 {100*v['population_65_plus']/v['population']:.1f}%。"
        if v["births"] > 0 and all("births" in rows.get(forward(p,-n),{}).get("values",{}) for n in (1,2)):
            base = sum(rows[forward(p,-n)]["values"]["births"] for n in (0,1,2))
            out = rows[forward(p,-2)]["values"]["births"]
            cases = [f"{r:+.0%} 时 {100*(v['births']*(1+r)-out)/base:+.1f}%" for r in (-.10, 0, .05)]
            yield "以连续三届出生合计近似婴幼儿需求基数。若下年出生同比变化为 " + "、".join(cases) + "。未调整死亡及迁移。"
    if has("income", "income_median", "consumption") and v["income"] > 0:
        yield (f"可支配收入中位数为平均数的 **{100*v['income_median']/v['income']:.1f}%**，"
               f"人均消费支出占人均收入 {100*v['consumption']/v['income']:.1f}%。均值变化不一定代表典型家庭。")
    if has("cpi_yoy", "ppi_yoy"):
        yield f"CPI 同比 {v['cpi_yoy']:+g}%，PPI 同比 {v['ppi_yoy']:+g}%，相差 {v['cpi_yoy']-v['ppi_yoy']:+.1f} 个百分点。"
        if v["cpi_yoy"] * v["ppi_yoy"] < 0:
            yield "消费端与出厂价格方向不同，需要分开判断居民购买力和工业企业的价格压力。"
    if has("industrial_yoy", "retail_yoy"):
        yield f"当月规上工业增加值实际同比 {v['industrial_yoy']:+g}%，社零名义同比 {v['retail_yoy']:+g}%。价格口径和行业范围不同。"
    if has("home_sales", "home_sales_area") and v["home_sales_area"] > 0:
        yield f"累计商品房成交均价约 {10000*v['home_sales']/v['home_sales_area']:,.0f} 元/平方米，城市与户型构成会改变均价。"
    if has("m1_yoy", "m2_yoy"):
        yield f"M1 与 M2 同比增速相差 **{v['m1_yoy']-v['m2_yoy']:+.1f} 个百分点**。仅用新口径 M1，不能据此直接推断资金去向。"
    if has("gov_bonds", "tsf") and v["tsf"] > 0:
        yield f"社融存量中政府债券占 {100*v['gov_bonds']/v['tsf']:.1f}%。此余额已包含地方政府债券，不与地方债务余额相加。"
    if has("local_refinancing", "local_issuance") and v["local_issuance"] > 0:
        yield f"再融资债券占当月地方债发行的 **{100*v['local_refinancing']/v['local_issuance']:.1f}%**，续债情况还需对照到期本金。"
    if has("local_debt"):
        yield f"若地方债余额的 20% 以低 50 个基点的利率重新定价，一年少付约 {v['local_debt']*.2*.005:,.1f} 亿元。该情景不减少本金。"
    if has("fiscal_revenue", "fiscal_spending", "tax_revenue", "interest") and v["fiscal_revenue"] > 0:
        rev, spend, interest = v["fiscal_revenue"], v["fiscal_spending"], v["interest"]
        yield (f"累计支出减收入为 **{spend-rev:,.0f} 亿元**，未计调入资金及结转，不能等同法定赤字。"
               f"税收占收入 {100*v['tax_revenue']/rev:.1f}%，付息占收入 {100*interest/rev:.1f}%。")
        yield (f"同口径收入若减少 5%，付息与其他支出不变，收支差额将扩大 {rev*.05:,.0f} 亿元，"
               f"付息占比升至 {100*interest/(rev*.95):.1f}%。卖地收入属于政府性基金预算，未并入这一计算。")
    if has("exports", "imports"):
        yield f"当月货物贸易差额为 **{v['exports']-v['imports']:+,.0f} 亿元**。出口额变化同时包含价格、数量和汇率因素。"
    if feed == "nbs_month":
        divergences = []
        for k in ("investment", "property_investment", "home_sales", "home_sales_area"):
            calc = change(rows, k, p)
            announced = v.get(k + "_yoy")
            if calc is not None and announced is not None and abs(calc-announced) >= .5:
                title = {"investment":"固定资产投资", "property_investment":"房地产投资",
                         "home_sales":"商品房销售额", "home_sales_area":"商品房销售面积"}[k]
                divergences.append(f"|{title}|{calc:+.2f}%|{announced:+.1f}%|{calc-announced:+.2f}|")
        if divergences:
            yield ("**口径核查**　下列增速相差至少 0.5 个百分点，可能涉及基期修订或统计范围变化。"
                   "趋势优先采用公报可比同比，差异本身不能证明造假。")
            yield "|指标|按原值重算|公报可比同比|差值（百分点）|\n|---|---:|---:|---:|\n" + "\n".join(divergences)
    for total, a, b in (("population", "population_16_59", "population_60_plus"),
                        ("fiscal_revenue", "tax_revenue", "non_tax"), ("fiscal_revenue", "central_revenue", "local_revenue"),
                        ("local_debt", "general_debt", "special_debt"), ("trade_total", "exports", "imports")):
        if has(total, a, b) and (v[a]+v[b] > v[total]+1 if total == "population" else abs(v[total]-v[a]-v[b]) > 1):
            yield f"**需复核**　{total} 与 {a}、{b} 的分项关系异常，先检查单位与范围。"


def section(feed, spec, rows, day):
    if not rows:
        return "没有可用观测，本节不作推断。"
    p = max(rows)
    row = rows[p]
    lines = [f"观察期 **{p}**　[原始发布]({row['url']}) · {row['published']}"]
    notes = list(insights(feed, rows))
    if feed == "safe_fx":
        return lines[0] + "\n\n" + "\n".join(notes)
    lines += notes
    table = ["|指标|本期|上年同期|变动|", "|---|---:|---:|---:|"]
    prior = rows.get(forward(p,-1), {}).get("values", {})
    for key, (name, unit, _) in spec["fields"].items():
        if key not in row["values"]:
            continue
        v, old = row["values"][key], prior.get(key)
        delta = "—"
        if old is not None:
            if unit in ("%", "‰"):
                delta = f"{v-old:+.2f}" + (" 个百分点" if unit == "%" else " 千分点")
            elif old <= 0 or v < 0:
                delta = f"{v-old:+,.2f} {unit}"
            else:
                delta = f"{growth(v,old):+.2f}%"
        table.append(f"|{name}（{unit}）|{fmt(v)}|{fmt(old) if old is not None else '—'}|{delta}|")
    lines.append("\n".join(table))
    if feed == "nbs_year":
        lines.append(demography.analysis(rows, day))
    return "\n\n".join(lines)


def synthesis(data):
    def pair(feed, key):
        rows = data.get(feed)
        if rows:
            p = max(rows)
            return p, rows[p]["values"].get(key)
        return "", None
    # Comparable periods only, including cross-feed comparisons.
    def comparable(left, right):
        return max(data.get(left, {}).keys() & data.get(right, {}).keys(), default=None)
    p = comparable("mof_fiscal", "nbs_month")
    if p:
        a = change(data["mof_fiscal"], "tax_revenue", p)
        b = data["nbs_month"][p]["values"].get("retail_ytd_yoy")
        if a is not None and b is not None:
            yield f"{p} 累计税收按两期原值计算同比 {a:+.1f}%，同期社零名义同比 {b:+.1f}%。税率、退税、征管及消费结构均会影响两者的差距。"
        land = change(data["mof_fiscal"], "land_revenue", p)
        sales = data["nbs_month"][p]["values"].get("home_sales_yoy")
        if None not in (land, sales):
            result = "地产回款与地方卖地收入同时承压" if max(land, sales) < 0 else "两者传导还要看供地节奏与回款时滞"
            yield f"{p} 商品房销售额累计同比 {sales:+.1f}%，土地出让收入累计同比 {land:+.1f}%。{result}。"
    p = comparable("customs_trade", "safe_flows")
    if p:
        trade, flows = data["customs_trade"][p]["values"], data["safe_flows"][p]["values"]
        if "trade_balance" in trade and {"settled", "sold"} <= flows.keys():
            yield (f"{p} 货物贸易差额 {trade['trade_balance']:+,.0f} 亿元，银行结售汇差额 {flows['settled']-flows['sold']:+,.0f} 亿元。"
                   "贸易与换汇的时间、主体和项目不同，不能据此直接估算资本外逃。")
    q, gdp = pair("nbs_quarter", "gdp")
    if gdp:
        income = change(data["nbs_quarter"], "income_median", q)
        nominal = change(data["nbs_quarter"], "gdp", q)
        if None not in (income, nominal):
            yield f"{q} 累计名义 GDP 与人均收入中位数分别变化 {nominal:+.1f}%、{income:+.1f}%。按原发布数计算，未校正历史修订与人口变化。"

        if int(q[-1]) < 4:
            prev = data["nbs_quarter"].get(forward(q, -1), {}).get("values", {}).get("gdp")
            annual = data["nbs_quarter"].get(forward(q, -1)[:4]+"-Q4", {}).get("values", {}).get("gdp")
            gdp = annual - prev + gdp if annual and prev else None
        end = f"{q[:4]}-{3*int(q[-1]):02}"
        money = data.get("pbc_money", {}).get(end, {}).get("values", {})
        debt = data.get("mof_debt", {}).get(end, {}).get("values", {})
        if gdp and gdp > 0 and "m2" in money and "local_debt" in debt:
            yield (f"{end} 末 M2 为近四季名义 GDP 的 {10000*money['m2']/gdp:.2f} 倍，"
                   f"地方政府显性债务相当于近四季 GDP 的 {100*debt['local_debt']/gdp:.1f}%。"
                   "GDP 按累计金额拼接，债务仅含地方显性余额。")


def release_summary(db, keys, data):
    previous = db.execute("SELECT body FROM cache WHERE name='reported'").fetchone()
    if not previous:
        return "初次建立本地观察基线。"
    old = json.loads(previous[0])
    news = []
    for k, end in keys.items():
        if end <= old.get(k, 0):
            continue
        periods = [p for p, row in data[k].items() if row["id"] > old.get(k, 0)]
        prior = db.execute("SELECT max(period) FROM releases WHERE feed=? AND id<=?", (k, old.get(k, 0))).fetchone()[0]
        revised = sum(1 for p in periods if p <= (prior or ""))
        news.append(f"{TITLES[k]}更新 {len(periods)} 期（其中历史补录或修订 {revised} 期），最新到 {max(data[k])}")
    return "。".join(news) + "。" if news else "本次没有新增或修订的观测。"


def _write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
        f.write(body)
    os.replace(f.name, path)


def make_report(db, folder, feeds, data, coverage, now, *, historical=False, selected=False):
    """Recompute changed sections only. Do not append a report for an identical snapshot."""
    day = now.date().isoformat()
    fields = {k: v for spec in feeds.values() for k, v in spec["fields"].items()}
    name = "as-of-" + day if historical else "latest"
    if selected:
        name += "-" + "-".join(sorted(feeds))
    latest = folder / (name + ".md")
    keys = {k: max((r["id"] for r in data.get(k, {}).values()), default=0) for k in feeds}
    # Updating a calculation must also invalidate cached text even without new data.
    common = Path(__file__).read_bytes() + Path(__file__).with_name("models.py").read_bytes()
    versions = {}
    for feed, spec in feeds.items():
        code = common + repr(spec["fields"]).encode()
        if feed == "nbs_year":
            code += Path(demography.__file__).read_bytes() + Path(cohort_factors.__file__).read_bytes()
            code += str(day >= cohort_factors.VINTAGE).encode()
        versions[feed] = hashlib.sha256(code).hexdigest()
    signature = json.dumps([versions, keys, coverage], sort_keys=True)
    cache = db.execute("SELECT * FROM cache WHERE name=?", (name,)).fetchone()
    if (not historical and cache and cache["signature"] == signature and latest.is_file()
            and hashlib.sha256(latest.read_bytes()).hexdigest() == cache["body"]):
        return dict(path=str(latest), reused=True, recalculated=[])
    parts = ["# 中国宏观经济观察", f"报告日期 {day}（北京时间）。各表使用各自最新统计期，跨表比较取最近共同期。"]
    if historical:
        parts.append("仅显示截至当日已在本地留存且已公开的版本。首次采集前的发布历史不能完整重建。")
    if not selected and not historical:
        parts += ["## 相对上份综合报告", release_summary(db, keys, data)]
    warnings = []
    for k, c in coverage.items():
        if c.get("unquoted_weekdays") and c["latest"]:
            warnings.append(f"汇率区间内周一至周五共有 {c['unquoted_weekdays']} 天无报价，包含节假日。"
                            "休市与漏报暂未逐日区分，不补零。")
        if c["error"]:
            warnings.append(f"{TITLES[k]}更新受阻，{c['error']}。有历史数据时沿用旧值。")
        elif not c["latest"]:
            warnings.append(f"{TITLES[k]}尚无可用数据。")
        elif c["missing"]:
            warnings.append(f"{TITLES[k]}未取得 " + "、".join(c["missing"]) + "，可能尚未发布或目录覆盖不全。")
        if c["latest"] and c["missing_fields"]:
            warnings.append(f"{TITLES[k]}最新一期未列出 " + "、".join(fields[f][0] for f in c["missing_fields"]) + "。")
    if warnings:
        parts += ["## 覆盖与缺口", "\n".join("- " + line for line in warnings)]
    combined = list(synthesis(data))

    changed = []
    with db:
        for feed in TITLES:
            if feed not in feeds:
                continue
            key = f"{versions[feed]}/{keys[feed]}"
            saved = db.execute("SELECT * FROM cache WHERE name=?", (feed,)).fetchone()
            if saved and saved["signature"] == key:
                block = saved["body"]
            else:
                block = section(feed, feeds[feed], data.get(feed, {}), day)
                changed.append(feed)
                if not historical:
                    db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (feed, key, block))
            parts.extend(["## " + TITLES[feed], block])
            if combined and (feed == "safe_fx" or "safe_fx" not in feeds):
                parts += ["## 同期交叉观察", "\n".join("- " + line for line in combined)]
                combined = []
        series = flatten(data)
        projections = list(baselines(series))
        if projections:
            parts += ["## 下一年同期间的机械基线",
                      "下表只延续历史变化，未估计政策冲击、统计偏差或概率。实绩按后续首次取得的公布值复核。",
                      "|指标|基期|目标期|推算|假设|\n|---|---|---|---:|---|\n" +
                      "\n".join(f"|{fields[k][0]}|{p}|{t}|{fmt(round(v,2))} {fields[k][1]}|{method}|"
                                for k, p, t, v, method in projections)]
            if not historical:
                store_baselines(db, series, now.isoformat(timespec="microseconds"))
            scored = [r for r in backtest(db, day) if r["metric"] in fields and "actual" in r]
            parts.append("### 历史预测复盘")
            parts.append("\n".join(f"- {r['target']} {fields[r['metric']][0]}，估计 {r['estimate']:.2f}，"
                                   f"首次取得值 {r['actual']:.2f}，误差 {r['error']:+.2f}。"
                                   for r in scored[:6]) or "尚无预测目标期已发布的可比样本。")
        parts += ["## 口径与证据限制",
                  "同一公报的分项校验只能发现不一致。海关数据取自统计局附表，央行及外汇局披露的外储同源。"
                  "月度是自然月，累计从年初起算。金额同比按原值重算时可能受修订、舍入及口径调整影响。"
                  "未取得的值不填零。汇率变化取基准日或之前最近报价，超过十天不使用。"]
        body = "\n\n".join(parts) + "\n"
        if not selected and not historical:
            db.execute("INSERT OR REPLACE INTO cache VALUES('reported', '', ?)", (json.dumps(keys),))
            stamp = now.strftime("%Y%m%d-%H%M%S-%f")
            _write(folder / "reports" / (stamp + ".md"), body)
        _write(latest, body)
        if not historical:
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (name, signature, hashlib.sha256(body.encode()).hexdigest()))
    return dict(path=str(latest), reused=False, recalculated=changed)
