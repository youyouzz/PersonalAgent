"""中国人口五岁组情景。人数单位为万人，人口出生率用千分数。"""
import math

from cohort_factors import (AGE_URL, ASFR, FACTORS, FERTILITY_URL, SAMPLE, UN_65_SHARE,
                            UN_URL, VINTAGE, WORKING_2025, WORKING_URL)

BASE = 2025
SCENARIOS = (0.8, 1.0, 1.2)


def _count(pop, start=0, stop=None):
    return sum(sum(row[start:stop]) for row in pop)


def _calibrate(pop, year, values):
    """按年末大组总量校准男女人数，保留各大组内部的年龄和性别分布。"""
    total, older, senior = (values[k] for k in ("population", "population_60_plus", "population_65_plus"))
    if year == BASE:
        adults = WORKING_2025 - (older - senior)
    else:
        # 其他年份从 16—59 岁反推 15—59 岁，假设 15 岁占 15—19 岁的五分之一。
        adults = values["population_16_59"] / (1 - _count(pop, 3, 4) / (5 * _count(pop, 3, 12)))
    groups = ((0, 3, total - older - adults), (3, 12, adults), (12, 13, older - senior), (13, 20, senior))
    weights = []
    for start, stop, target in groups:
        if not math.isfinite(target) or target <= 0:
            raise ValueError(f"{year} 年人口大组不一致")
        ratio = target / _count(pop, start, stop)
        weights.extend([ratio] * (stop - start))
        for row in pop:
            row[start:stop] = [n * ratio for n in row[start:stop]]
    if not 0 <= adults - values["population_16_59"] <= _count(pop, 3, 4):
        raise ValueError(f"{year} 年劳动年龄人口口径不一致")
    return weights


def _advance(pop, end):
    """只对已有队列做一次完整五年递推，当期新生儿另计。"""
    result = []
    for row, ratios in zip(pop, FACTORS[end]):
        shifted = [0] + [n * r for n, r in zip(row[:18], ratios)]
        shifted.append(sum(row[18:]) * ratios[-1])
        result.append(shifted)
    return result


def _newborns(pop, births):
    for row, share in zip(pop, (0.52, 0.48)):
        row[0] += births * .995 * share


def _anchor(rows, year):
    pop = [list(row) for row in SAMPLE]
    _calibrate(pop, BASE, rows[str(BASE)]["values"])
    start = BASE
    for end in FACTORS:
        if start >= year:
            break
        target = min(year, end)
        future = _advance(pop, end)
        births = sum(rows[str(y)]["values"]["births"] for y in range(start + 1, target + 1))
        if target < end:
            # 批次中途有新年报时，分开保留已跨组与尚未跨组者，防止同一人五年内跨两组。
            f = (target - start) / 5
            current = [[a * (1 - f) + b * f for a, b in zip(old, new)] for old, new in zip(pop, future)]
            _newborns(current, births)
            weights = _calibrate(current, target, rows[str(target)]["values"])
            _newborns(future, births * weights[0])
            for row in future:
                for i in range(1, len(row)):
                    row[i] *= (1 - f) * weights[i-1] + f * weights[i]
            return current, future
        pop = future
        _newborns(pop, births)
        _calibrate(pop, end, rows[str(end)]["values"])
        start = target
    return pop, None


def _exposure(pop):
    return sum(n * rate for n, rate in zip(pop[1][3:10], ASFR))


def _point(year, pop, births, rate):
    total, senior, working = _count(pop), _count(pop, 13), _count(pop, 3, 13)
    return dict(year=year, total=total, births=births, rate=rate, women=sum(pop[1][5:7]),
                age60=_count(pop, 12), age65=senior, age80=_count(pop, 16),
                share=100 * senior / total, dependency=100 * senior / working, support=working / senior)


def _path(pop, base, factor, pending):
    points = [base]
    intensity = factor * base["births"] / _exposure(pop)
    for end in FACTORS:
        prev = points[-1]
        years = end - prev["year"]
        if years <= 0:
            continue
        pop = [row[:] for row in pending] if years < 5 else _advance(pop, end)
        births = intensity * _exposure(pop)
        # 线性插值后逐年求和，左端已计入上期。完整五年即 2 × 上期 + 3 × 本期。
        _newborns(pop, ((years - 1) * prev["births"] + (years + 1) * births) / 2)
        total = _count(pop)
        average = total + (prev["total"] - total) / (2 * years)
        points.append(_point(end, pop, births, 1000 * births / average))
    return points


def project(rows):
    """从可见的年报重建基期，缺年时不使用未来值回填。"""
    if not rows:
        raise ValueError("缺少人口年报")
    year = int(max(rows))
    if not BASE <= year < max(FACTORS):
        raise ValueError(f"最新年报 {year} 年超出本版分龄模型的基期范围")
    for y in range(BASE, year + 1):
        v = rows.get(str(y), {}).get("values", {})
        required = ("births", "birth_rate", "population", "population_16_59",
                    "population_60_plus", "population_65_plus")
        if not all(type(v.get(k)) in (int, float) and math.isfinite(v[k]) and v[k] > 0 for k in required):
            raise ValueError(f"{y} 年人口年报缺失或关键指标不完整")
        if v["population_16_59"] + v["population_60_plus"] >= v["population"]:
            raise ValueError(f"{y} 年劳动年龄和老年人口合计异常")
    pop, pending = _anchor(rows, year)
    v = rows[str(year)]["values"]
    base = _point(year, pop, v["births"], v["birth_rate"])
    return pop, [_path(pop, base, factor, pending) for factor in SCENARIOS]


def _age_table(pop):
    def group(i):
        label = f"{5*i}—{5*i+4}" if i < 19 else "95+"
        return f"{label}|{pop[0][i]+pop[1][i]:,.0f}|{pop[1][i]:,.0f}"
    yield "|年龄（岁）|总人数（万）|其中女性（万）|年龄（岁）|总人数（万）|其中女性（万）|"
    yield "|---|---:|---:|---|---:|---:|"
    for i in range(10):
        yield f"|{group(i)}|{group(i+10)}|"


def _birth_table(paths):
    yield "|年份|25—34 岁女性（万）|低情景（万）|基准出生（万）|高情景（万）|粗出生率（低 / 基准 / 高，‰）|"
    yield "|---|---:|---:|---:|---:|---:|"
    for i, (low, mid, high) in enumerate(zip(*paths)):
        rates = " / ".join(f"{p['rate']:.2f}" for p in (low, mid, high)) if i else f"{mid['rate']:.2f}"
        yield (f"|{mid['year']}|{mid['women']:,.0f}|{low['births']:,.0f}|**{mid['births']:,.0f}**|"
               f"{high['births']:,.0f}|{rates}|")


def _ageing_table(points):
    yield "|年份|60+（亿）|65+（亿）|65+ 占比|联合国 65+ 占比|80+（万）|老年抚养比|每位老人对应劳动年龄人数|"
    yield "|---|---:|---:|---:|---:|---:|---:|---:|"
    for p in points:
        ref = UN_65_SHARE.get(p["year"])
        compare = f"{ref:.1f}%" if ref is not None else "—"
        yield (f"|{p['year']}|{p['age60']/10000:.2f}|{p['age65']/10000:.2f}|{p['share']:.1f}%|"
               f"{compare}|{p['age80']:,.0f}|{p['dependency']:.1f}|{p['support']:.2f}|")


def _fastest(points, metric):
    rate, start, end = max(((b[metric] - a[metric]) / (b["year"] - a["year"]), a["year"], b["year"])
                           for a, b in zip(points, points[1:]))
    return f"{start}—{end} 年，年均净变化 {rate:+,.0f} 万人"


def _birth_trend(points):
    """只报趋势转向的节点，避免把五年采样点写成确切拐点。"""
    turns = [points[0]]
    for a, b, c in zip(points, points[1:], points[2:]):
        if (b["births"] - a["births"]) * (c["births"] - b["births"]) < 0:
            turns.append(b)
    return " → ".join(f"{p['year']} 年 {p['births']:,.0f} 万" for p in turns + [points[-1]])


def analysis(rows, day):
    """Render only the information available at the report date."""
    if day < VINTAGE:
        return "该日期尚未核对本版分龄参数，保留当时可见的年报，不回填长期情景。"
    try:
        pop, paths = project(rows)
    except ValueError as exc:
        return f"**分龄推算暂停**　{exc}。"
    low, mid, high = paths
    base, nxt = mid[:2]
    return "\n\n".join([
        f"### {base['year']} 年末人口年龄结构（估算）",
        f"按[2025 年抽样结构]({AGE_URL})和[15—64 岁口径]({WORKING_URL})校准，后续年份用年报更新。"
        f"0—4 岁女孩人数是 5—9 岁的 {pop[1][0]/pop[1][1]:.1%}，这一差异将在二十多年后影响主要育龄人群规模。"
        f"60—64 岁约 {base['age60']-base['age65']:,.0f} 万人，未来五年陆续满 65 岁，净增量还受死亡和迁移影响。",
        "\n".join(_age_table(pop)),
        "### 出生人口与出生率情景",
        f"沿用[2024 年分年龄生育率的相对权重]({FERTILITY_URL})，按 {base['year']} 年出生人数校准。"
        f"低、基准、高情景的各年龄生育率到 {nxt['year']} 年分别变化 −20%、0%、+20%，之后维持。"
        "首行为基期，后续为条件推算，不代表置信区间。粗出生率按每千名总人口计算。",
        "\n".join(_birth_table(paths)),
        f"各年龄生育率不变时，年度出生人数的主要节点为 {_birth_trend(mid)}。"
        f"到 {nxt['year']} 年，25—34 岁女性数量较基期变化 {nxt['women']/base['women']-1:+.1%}。"
        f"要维持基期出生数，各年龄生育率需整体变化 {base['births']/nxt['births']-1:+.1%}。"
        "育龄人数变化本身就能改变出生数，不能据此判断生育意愿。",
        "### 老龄化速度与照护压力（基准情景）",
        "\n".join(_ageing_table(mid)),
        f"按表内区间比较，65 岁及以上人口增长最快的是 {_fastest(mid, 'age65')}。"
        f"80 岁及以上人口增长最快的是 {_fastest(mid, 'age80')}。前者影响养老支出，后者尤其影响长期护理需求。",
        f"老年抚养比为每百名 15—64 岁人口对应的 65 岁及以上人数。实际缴费和养老金领取人数还取决于就业、参保和退休年龄。"
        f"{mid[-1]['year']} 年低、高生育情景的 65+ 占比分别为 {low[-1]['share']:.1f}% 和 {high[-1]['share']:.1f}%。"
        "新增出生人口至少需 15 年才进入上述劳动年龄口径。",
        f"分组递推和参照列均使用[联合国 WPP 2024 中方案]({UN_URL})。其年中人口与国内年末基数有差异，"
        "两者共享部分资料，不能视作独立验证。"
    ])
