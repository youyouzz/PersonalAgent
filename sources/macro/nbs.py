"""国家统计局经济运行发布会。取初次发布值，按统计期末筛选。

人口自 2021 年、月季自 2024 年起。12 月、四季度和人口取次年 1 月的全年稿。综合稿无单独
1 月（含价格），2 月工业和社零仅录 1—2 月累计，不把累计当作当月。
"""
import re
from datetime import date, timedelta
from html import unescape

URL = "https://www.stats.gov.cn/sj/xwfbh/fbhwd/"

FEEDS = {
    "nbs_year": {"lag": 10, "freq": "Y", "history": 5, "retain_from": 2025, "fields": {
        "births": ("出生人口", "万人", "population"),
        "deaths": ("死亡人口", "万人", "population"),
        "population": ("年末全国人口", "万人", "population"),
        "birth_rate": ("人口出生率", "‰", "population"),
        "death_rate": ("人口死亡率", "‰", "population"),
        "natural_growth": ("人口自然增长率", "‰", "population"),
        "population_16_59": ("16—59岁人口", "万人", "population"),
        "population_60_plus": ("60岁及以上人口", "万人", "population"),
        "population_65_plus": ("65岁及以上人口", "万人", "population"),
        "urbanization": ("常住人口城镇化率", "%", "population"),
    }},
    "nbs_quarter": {"lag": 10, "freq": "Q", "fields": {
        "gdp": ("国内生产总值（现价累计）", "亿元", "economy"),
        "gdp_yoy": ("国内生产总值（实际累计同比）", "%", "economy"),
        "income": ("全国居民人均可支配收入（累计）", "元", "income"),
        "income_median": ("全国居民人均可支配收入中位数（累计）", "元", "income"),
        "consumption": ("全国居民人均消费支出（累计）", "元", "income"),
    }},
    "nbs_month": {"lag": 10, "freq": "M", "skip_months": (1,),
                  "optional": {"02": ("industrial_yoy", "retail", "retail_yoy")}, "fields": {
        "cpi_yoy": ("居民消费价格当月同比", "%", "prices"),
        "ppi_yoy": ("工业生产者出厂价格当月同比", "%", "prices"),
        "industrial_yoy": ("规模以上工业增加值当月同比", "%", "economy"),
        "industrial_ytd_yoy": ("规模以上工业增加值累计同比", "%", "economy"),
        "retail": ("社会消费品零售总额（当月）", "亿元", "economy"),
        "retail_yoy": ("社会消费品零售总额当月同比", "%", "economy"),
        "retail_ytd": ("社会消费品零售总额（累计）", "亿元", "economy"),
        "retail_ytd_yoy": ("社会消费品零售总额累计同比", "%", "economy"),
        "investment": ("固定资产投资（不含农户，累计）", "亿元", "economy"),
        "investment_yoy": ("固定资产投资（不含农户）累计同比", "%", "economy"),
        "property_investment": ("房地产开发投资（累计）", "亿元", "property"),
        "property_investment_yoy": ("房地产开发投资累计同比", "%", "property"),
        "home_sales_area": ("新建商品房销售面积（累计）", "万平方米", "property"),
        "home_sales_area_yoy": ("新建商品房销售面积累计同比", "%", "property"),
        "home_sales": ("新建商品房销售额（累计）", "亿元", "property"),
        "home_sales_yoy": ("新建商品房销售额累计同比", "%", "property"),
        "unemployment": ("全国城镇调查失业率（当月）", "%", "employment"),
    }},
}


def _text(fragment):
    return "".join(unescape(re.sub(r"<[^>]+>", "", fragment)).split()).replace("—", "-").replace("－", "-")


def table_rows(page, last):
    # 前面可能另有环比表，移动版也会重复整张表。
    for table in re.finditer(r"<table\b.*?</table>", page, re.S | re.I):
        rows = [[_text(c) for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.S | re.I)]
                for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table[0], re.S | re.I)]
        if len(rows) < 2 or rows[0] != ["指标", f"{last.month}月", f"1-{last.month}月"]:
            continue
        if rows[1] != ["绝对量", "同比增长（%）"] * 2:
            raise ValueError("统计局主要指标表单位或列顺序变化")
        caption = _text(page[:table.start()])[-60:]
        if not re.search(fr"{last.year}年(?:1-)?{last.month}月", caption):
            raise ValueError("统计局附表年份或月份不符")
        return {row[0].split("、")[-1]: row[1:] for row in rows if len(row) == 5}
    raise ValueError(f"未找到统计局 {last:%Y-%m} 主要指标表")


def _annual(page):
    body = _text(page)
    patterns = {
        "population": r"年末全国人口(?:（[^）]*）)?(\d+)万人",
        "births": r"出生人口(\d+)万人", "deaths": r"死亡人口(\d+)万人",
        "population_16_59": r"16-59岁(?:的?劳动年龄)?人口(?:为)?(\d+)万人",
        "population_60_plus": r"60岁及以上人口(?:为)?(\d+)万人",
        "population_65_plus": r"65岁及以上人口(?:为)?(\d+)万人",
        "birth_rate": r"人口出生率为([\d.]+)‰", "death_rate": r"人口死亡率为([\d.]+)‰",
        "natural_growth": r"人口自然增长率为(-?[\d.]+)‰",
        "urbanization": r"城镇化率）为([\d.]+)%",
    }
    values = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, body)
        if not match:
            raise ValueError(f"统计局全年稿人口指标或单位未识别：{key}")
        values[key] = float(match[1])
    return values


def _values(freq, page, last):
    if freq == "Y":
        if not re.search(fr"<title>\s*{last.year}年", page, re.I):
            raise ValueError("统计局全年稿标题年份不符")
        return _annual(page)
    data = table_rows(page, last)

    def number(label, col):
        row = data.get(label)
        if not row or not re.fullmatch(r"-?\d+(?:\.\d+)?", row[col]):
            raise ValueError(f"统计局附表指标、单位或数值异常：{label}")
        return float(row[col])

    # 列顺序依次为当月量、当月同比、累计量、累计同比。失业率取水平。
    if freq == "Q":
        # 部分期次把“元”分列在各行，而非统一标在分组标题。
        unit = "" if "居民收入和支出（元/人）" in data else "（元）"
        return dict(gdp=number("国内生产总值（亿元）", 2), gdp_yoy=number("国内生产总值（亿元）", 3),
                    income=number("全国居民人均可支配收入" + unit, 2),
                    income_median=number("全国居民人均可支配收入中位数" + unit, 2),
                    consumption=number("全国居民人均消费支出" + unit, 2))

    industry, retail = "规模以上工业增加值", "社会消费品零售总额（亿元）"
    values = dict(cpi_yoy=number("居民消费价格", 1), ppi_yoy=number("工业生产者出厂价格", 1),
                  unemployment=number("全国城镇调查失业率（%）", 0),
                  industrial_ytd_yoy=number(industry, 3), retail_ytd=number(retail, 2),
                  retail_ytd_yoy=number(retail, 3))
    if last.month != 2:
        values.update(industrial_yoy=number(industry, 1), retail=number(retail, 0),
                      retail_yoy=number(retail, 1))
    for key, label in (("investment", "固定资产投资（不含农户）（亿元）"),
                       ("property_investment", "房地产开发投资（亿元）"),
                       ("home_sales_area", "新建商品房销售面积（万平方米）"),
                       ("home_sales", "新建商品房销售额（亿元）")):
        values[key] = number(label, 2)
        values[key + "_yoy"] = number(label, 3)
    return values


def fetch(feed_id, start, end, get):
    return releases(FEEDS[feed_id]["freq"], start, end, get, _values)


def releases(freq, start, end, get, parse):
    first = date(2021, 12, 31) if freq == "Y" else date(2024, 1, 1)
    if end < first:
        raise ValueError(f"统计局该序列仅支持 {first.year} 年起")
    start = max(start, first)
    step = {"M": 1, "Q": 3, "Y": 12}[freq]
    page = 0
    previous = date.max
    while start <= end:
        index = get(URL + (f"index_{page}.html" if page else ""))
        found = False
        for item in re.findall(r"<li\b[^>]*>(.*?)</li>", index, re.I | re.S):
            if "经济" not in item or "经济普查" in item:
                continue
            link = re.search(r'''href=["']\./(\d{6}/t\d{8}_\d+\.html)["']''', item)
            stamp = re.search(r"\d{4}-\d{2}-\d{2}", item)
            if not link and not stamp:  # 页脚的国际组织导航
                continue
            if not link or not stamp:
                raise ValueError("统计局经济运行稿目录缺少链接或发布日期")
            found = True
            published = date.fromisoformat(stamp[0])
            last = published.replace(day=1) - timedelta(days=1)
            if last >= previous:
                raise ValueError("统计局经济运行稿目录期次重复或顺序异常")
            previous = last
            if last < start:
                return
            if last > end or last.month % step or last.month == 1:
                continue
            url = URL + link[1]
            article = get(url)
            # 旧版只有正文时间戳，迁站后的网址日期可能晚于实际发布日期。
            if not re.search(fr'(?:name="PubDate" content="|>\s*){published:%Y/%m/%d} \d{{2}}:\d{{2}}', article):
                raise ValueError(f"统计局稿件发布日期不符或访问受阻：{url}")
            period = {"Y": str(last.year), "Q": f"{last.year}-Q{last.month // 3}",
                      "M": last.strftime("%Y-%m")}[freq]
            yield dict(period=period, published=stamp[0], url=url, values=parse(freq, article, last))
            if last == start:
                return
        if not found:
            raise ValueError("未读到统计局经济运行发布会目录")
        page += 1
