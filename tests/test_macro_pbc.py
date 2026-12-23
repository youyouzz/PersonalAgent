import unittest
from datetime import date
from urllib.parse import urljoin

from sources.macro import pbc


def _fetch(pages, start, end):
    urls = {urljoin(pbc.INDEX, path): page for path, page in pages.items()}
    return list(pbc.fetch("pbc_money", start, end, urls.pop))


class PbcTest(unittest.TestCase):
    def test_combined_report_uses_observation_end_and_published_yoy(self):
        day = date(2026, 3, 31)
        rows = _fetch({
            "index.html": """
                <a href="later">2026年4月金融统计数据报告</a>
                <a href="q1" title="2026年一季度金融统计数据报告">摘要</a>
                <a href="other">2026年一季度地区社会融资规模增量统计表</a>
                <a href="older">2026年2月金融统计数据报告</a>
                <a tagname="unused">下一页</a>""",
            "q1": """
                <meta content="2026-04-10" name="PubDate">
                <meta name="ArticleTitle" content="2026年一季度金融统计数据报告">
                社会融资规模存量为500万亿元，同比增长7%。
                对实体经济发放的人民币贷款余额为210万亿元，同比增长5%；
                政府债券余额为90万亿元，同比增长10%。
                广义货币（<b>M2</b>）余额&nbsp;300万亿元,同比增长8%。
                狭义货币(M1)余额100万亿元，同比下降0.2%。
                流通中货币(M0)余额15万亿元，同比增长9.5%。
                本外币存款余额360万亿元。月末人民币存款余额350万亿元，同比增长6%。
                月末人民币贷款余额260万亿元，同比增长4%。
                一季度人民币贷款增加5万亿元。分部门看，住户贷款减少2500亿元。
                同业拆借月加权平均利率为1.3%，质押式债券回购月加权平均利率为1.45%。
                国家外汇储备余额为3.1万亿美元。""",
        }, day, day)
        self.assertEqual(rows, [dict(period="2026-03", published="2026-04-10",
                                     url=urljoin(pbc.INDEX, "q1"), values={
            "tsf": 500, "tsf_yoy": 7, "gov_bonds": 90, "gov_bonds_yoy": 10,
            "m0": 15, "m0_yoy": 9.5, "m1": 100, "m1_yoy": -0.2, "m2": 300, "m2_yoy": 8,
            "loans": 260, "loans_yoy": 4, "deposits": 350, "deposits_yoy": 6,
            "household_loans_ytd": -0.25, "fx_reserves": 3.1, "interbank_rate": 1.3,
            "repo_rate": 1.45,
        })])
        self.assertEqual(set(rows[0]["values"]), set(pbc.FEEDS["pbc_money"]["fields"]))

    def test_pagination_and_financial_report_only(self):
        rows = _fetch({
            "index.html": '<a href="first">2025年上半年金融统计数据报告</a>'
                          '<a tagname="page2.html">下一页</a>',
            "page2.html": '<a href="first">2025年上半年金融统计数据报告</a>'
                          '<a href="stock">2025年6月社会融资规模存量统计数据报告</a>'
                          '<a href="flow">2025年上半年社会融资规模增量统计数据报告</a>'
                          '<a href="second">2025年5月金融统计数据报告</a>'
                          '<a tagname="unused">下一页</a>',
            "first": '<meta name="PubDate" content="2025-07-08">(M2)余额320万亿元。'
                     '上半年人民币贷款增加10万亿元。分部门看，住户贷款增加1.2万亿元。',
            "second": '<meta name="PubDate" content="2025-06-09">(M2)余额310万亿元。',
        }, date(2025, 5, 31), date(2025, 6, 30))
        self.assertEqual([r["period"] for r in rows], ["2025-06", "2025-05"])
        self.assertEqual([r["published"] for r in rows], ["2025-07-08", "2025-06-09"])
        self.assertEqual(rows[0]["values"], {"m2": 320, "household_loans_ytd": 1.2})
        self.assertEqual(rows[1]["values"], {"m2": 310})

    def test_old_m1_and_monthly_loan_change_are_excluded(self):
        rows = _fetch({
            "index.html": '<a href="annual">2024年金融统计数据报告</a>',
            "annual": '<meta name="PubDate" content="2025-01-10">(M2)余额300万亿元。'
                      '(M1)余额60万亿元，同比下降2%。11月份人民币贷款增加1万亿元。'
                      '分部门看，住户贷款增加100亿元。',
        }, date(2024, 12, 1), date(2024, 12, 31))
        self.assertEqual(rows[0]["period"], "2024-12")
        self.assertEqual(rows[0]["values"], {"m2": 300})

    def test_unpublished_is_distinct_from_bad_pages(self):
        day = date(2026, 9, 30)
        index = '<a href="q3">2026年前三季度金融统计数据报告</a>'
        self.assertEqual(_fetch({"index.html": index}, date(2026, 10, 1), date(2026, 10, 31)), [])
        with self.assertRaises(ValueError):
            _fetch({"index.html": "访问失败"}, day, day)
        for article in ("", '<meta name="PubDate" content="2026-10-12">无正文',
                        '<meta name="PubDate" content="2026-10-12">'
                        '<meta name="ArticleTitle" content="2026年8月金融统计数据报告">(M2)余额1万亿元'):
            with self.subTest(article=article), self.assertRaises(ValueError):
                _fetch({"index.html": index, "q3": article}, day, day)
        with self.assertRaises(ValueError):
            _fetch({"index.html": index.replace('href="q3"', 'href="https://example.org/q3"')}, day, day)
