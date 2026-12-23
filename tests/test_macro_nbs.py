"""Synthetic releases only. Exercise the public fetch interface without network access."""
import unittest
from datetime import date, timedelta

from sources.macro import nbs


def release(when, rows, body=""):
    stamp = when.strftime("%Y%m%d")
    last = when.replace(day=1) - timedelta(days=1)
    link = f"{stamp[:6]}/t{stamp}_123.html"
    item = f'<li><a href="./{link}">国民经济运行</a><span>{when}</span></li>'
    header = [["指标", f"{last.month}月", f"1—{last.month}月"], ["绝对量", "同比增长（%）"] * 2]
    table = "".join("<tr>" + "".join(f"<td><span>{c}</span></td>" for c in row) + "</tr>"
                    for row in header + rows)
    page = (f'<title>{last.year}年经济运行</title><meta name="PubDate" content="{when:%Y/%m/%d} 10:00">{body}'
            f'<p>附表 {last.year}年1—{last.month}月份主要指标数据</p><table>{table}</table>')
    return {nbs.URL: item, nbs.URL + link: page}


def fetch(feed, pages, start, end=None):
    return list(nbs.fetch("nbs_" + feed, start, end or start, pages.__getitem__))


class NbsTest(unittest.TestCase):
    def test_new_year_release_and_cumulative_quarter(self):
        body = ("年末全国人口（说明）130000万人，出生人口900万人，人口出生率为6.92‰；"
                "死亡人口1040万人，人口死亡率为8.00‰；人口自然增长率为-1.08‰。"
                "16—59岁人口81000万人，60岁及以上人口32000万人，其中65岁及以上人口22000万人。"
                "城镇人口占全国人口的比重（城镇化率）为65.0%。")
        rows = [["一、国内生产总值（亿元）", "150（四季度）", "3.2", "540", "4.1"],
                ["十四、居民收入和支出（元/人）", "", "", "", ""],
                ["全国居民人均可支配收入", "…", "…", "50000", "3.7"],
                ["全国居民人均可支配收入中位数", "…", "…", "42000", "4.5"],
                ["全国居民人均消费支出", "…", "…", "30000", "2.0"]]
        pages = release(date(2026, 1, 17), rows, body)
        last = date(2025, 12, 31)
        annual, = fetch("year", pages, last)
        self.assertEqual((annual["period"], annual["published"]), ("2025", "2026-01-17"))
        self.assertEqual(annual["values"]["natural_growth"], -1.08)
        self.assertEqual(annual["values"]["population_65_plus"], 22000)
        self.assertEqual(annual["values"].keys(), nbs.FEEDS["nbs_year"]["fields"].keys())
        quarter, = fetch("quarter", pages, last)
        self.assertEqual(quarter["period"], "2025-Q4")
        self.assertEqual(quarter["values"], dict(gdp=540, gdp_yoy=4.1, income=50000,
                                                 income_median=42000, consumption=30000))
        rows.pop(1)
        for row in rows[1:]:
            row[0] += "（元）"
        half = release(date(2026, 7, 16), rows)
        self.assertEqual(fetch("quarter", half, date(2026, 6, 30))[0]["values"], quarter["values"])
        self.assertEqual(fetch("quarter", half, date(2026, 7, 1), date(2026, 9, 17)), [])

    def test_separate_month_and_ytd_columns(self):
        rows = [["一、规模以上工业增加值", "…", "3.0", "…", "4.1"],
                ["居民消费价格", "…", "0.0", "…", "0.9"],
                ["工业生产者出厂价格", "…", "-1.1", "…", "-1.9"],
                ["全国城镇调查失业率（%）", "5.0", "-0.1（百分点）", "5.2", "…"],
                ["社会消费品零售总额（亿元）", "4000", "3.6", "8100", "4.7"],
                ["固定资产投资（不含农户）（亿元）", "…", "…", "9999", "-0.5"],
                ["房地产开发投资（亿元）", "…", "…", "1500", "-3.0"],
                ["新建商品房销售面积（万平方米）", "…", "…", "700", "-5.1"],
                ["新建商品房销售额（亿元）", "…", "…", "720", "-4.9"]]
        pages = release(date(2026, 4, 15), rows)
        month, = fetch("month", pages, date(2026, 3, 31))
        values = month["values"]
        self.assertEqual(values.keys(), nbs.FEEDS["nbs_month"]["fields"].keys())
        self.assertEqual((values["retail_yoy"], values["retail_ytd_yoy"]), (3.6, 4.7))
        self.assertEqual((values["ppi_yoy"], values["cpi_yoy"], values["unemployment"]), (-1.1, 0, 5))
        rows[0][2] = rows[4][1] = rows[4][2] = "…"
        feb = release(date(2026, 3, 15), rows)
        month, = fetch("month", feb, date(2026, 2, 28))
        self.assertEqual(month["values"]["industrial_ytd_yoy"], 4.1)
        self.assertFalse({"industrial_yoy", "retail", "retail_yoy"} & month["values"].keys())
        self.assertEqual(month["period"], "2026-02")

    def test_pagination_skips_census_and_navigation(self):
        pages = release(date(2025, 12, 15), [])
        pages[nbs.URL] += ('<li><a href="./202412/t20241226_1.html">全国经济普查</a>2024-12-26</li>'
                           '<li><a href="https://example.org">经济事务部</a></li>')
        pages[nbs.URL + "index_1.html"] = release(date(2025, 1, 17), [])[nbs.URL]
        self.assertEqual(fetch("month", pages, date(2025, 1, 31)), [])

    def test_invalid_page_date_headers_and_units_raise(self):
        last = date(2025, 12, 31)
        pages = release(date(2026, 1, 16), [["国内生产总值（亿元）", "…", "…", "50", "1"]])
        for before, after, message in [("2026/01/16", "2026/01/15", "发布日期"),
                                       ("2025年", "2024年", "年份"),
                                       ("同比增长", "环比增长", "列顺序"),
                                       ("亿元", "万元", "国内生产总值")]:
            bad = {k: v.replace(before, after) for k, v in pages.items()}
            with self.subTest(before=before), self.assertRaisesRegex(ValueError, message):
                fetch("quarter", bad, last)
        with self.assertRaisesRegex(ValueError, "目录"):
            fetch("month", {nbs.URL: "<noscript>验证</noscript>"}, last)
