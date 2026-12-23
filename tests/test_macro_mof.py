"""用合成公报检查财政部口径、目录翻页和日期边界。"""

import unittest
from datetime import date

from sources.macro import mof


def index(*titles):
    return "var countPage = 2\n" + "".join(
        f'<a href="./report{i}.htm" title="{title}">{title}</a>' for i, title in enumerate(titles))


def report(title, published, body):
    return (f'<meta name="ArticleTitle" content="{title}"/>'
            f'<meta name="PubDate" content="{published} 15:00:00"/>{body}')


class MofTests(unittest.TestCase):
    def test_period_filter_and_pagination(self):
        base = "https://gks.mof.gov.cn/tongjishuju/"
        title = "2025年一季度财政收支情况"
        pages = {
            base: index("2025年上半年财政收支情况", "2025年1-4月财政收支情况"),
            base + "index_1.htm": index(title, "2025年1-2月财政收支情况"),
            base + "report0.htm": report(title, "2025-04-22", """
                一季度，全国一般公共预算收入<span>100</span>亿元，全国税收收入80亿元；
                非税收入20亿元。地方一般公共预算本级收入60亿元。国内增值税30亿元。
                证券交易印花税2亿元。出口货物退增值税、消费税3.5亿元。
                全国一般公共预算支出105亿元，债务付息支出4亿元。
                全国政府性基金预算收入21亿元。国有土地使用权出让收入相关支出9亿元。
            """),
        }
        rows = list(mof.fetch("mof_fiscal", date(2025, 3, 31), date(2025, 4, 29), pages.pop))
        self.assertFalse(pages)
        self.assertEqual(rows, [dict(period="2025-03", published="2025-04-22", url=base + "report0.htm",
                                     values=dict(fiscal_revenue=100, tax_revenue=80, non_tax=20,
                                                 local_revenue=60, vat=30, securities_stamp_tax=2,
                                                 export_rebate=3.5, fiscal_spending=105, interest=4,
                                                 fund_revenue=21, land_spending=9))])

    def test_january_gap_and_year_end(self):
        day = date(2025, 1, 31)
        page = index("2025年1-2月财政收支情况", "2024年财政收支情况")
        self.assertEqual(list(mof.fetch("mof_fiscal", day, day, lambda _: page)), [])
        self.assertEqual(mof._period("2024年财政收支情况", "财政收支情况"), date(2024, 12, 31))
        self.assertEqual(mof._period("2024年前三季度财政收支情况", "财政收支情况"), date(2024, 9, 30))
        self.assertEqual(mof._period("2024年1-2月财政收支情况", "财政收支情况"), date(2024, 2, 29))

    def test_debt_flows_are_monthly(self):
        day = date(2025, 2, 28)
        title = "2025年2月地方政府债券发行和债务余额情况"
        body = """
            2025年2月，全国发行新增债券5亿元。全国发行再融资债券7亿元。合计，全国发行地方政府债券12亿元。
            2025年1-2月，全国发行新增地方政府债券11亿元。全国发行地方政府债券合计24亿元。
            2025年1-2月，地方政府债券到期偿还本金9亿元。2月当月到期偿还本金4亿元。
            2025年1-2月，地方政府债券支付利息3亿元。其中，2月当月地方政府债券支付利息1亿元。
            截至2025年2月末，全国地方政府债务余额100亿。其中，一般债务30亿元，专项债务70亿元。
        """
        pages = iter([index(title), report(title, "2025-03-25", body)])
        row, = mof.fetch("mof_debt", day, day, lambda _: next(pages))
        self.assertEqual(row["values"], dict(local_debt=100, general_debt=30, special_debt=70,
                                             local_new=5, local_issuance=12, local_refinancing=7,
                                             local_interest=1, local_principal=4))
        with self.assertRaises(ValueError):
            mof._debt(body.replace("100亿", "100万元"), day)
        with self.assertRaises(ValueError):
            mof._debt(body.replace("12亿元", "12万元"), day)

    def test_january_debt_service(self):
        values = mof._debt("2025年1月，全国发行新增地方政府债券1亿元。全国发行地方政府债券合计3亿元。"
                           "2025年1月，地方政府债券到期偿还本金2亿元。2025年1月，地方政府债券支付利息1亿元。"
                           "截至2025年1月末，全国地方政府债务余额99亿元。", date(2025, 1, 31))
        self.assertEqual((values["local_principal"], values["local_interest"]), (2, 1))

    def test_reject_invalid_release_or_index(self):
        day = date(2025, 6, 30)
        title = "2025年上半年财政收支情况"
        body = "1-6月，全国一般公共预算收入9亿元，全国税收收入7亿元。全国一般公共预算支出10亿元。"
        for detail in (report(title, "2025-06-01", body), report("其他标题", "2025-07-01", body),
                       report(title, "2025-07-01", body.replace("1-6月", "1-5月")),
                       report(title, "2025-07-01", body.replace("9亿元", "9万元"))):
            pages = iter([index(title), detail])
            with self.assertRaises(ValueError):
                list(mof.fetch("mof_fiscal", day, day, lambda _: next(pages)))
        with self.assertRaises(ValueError):
            list(mof.fetch("mof_fiscal", day, day, lambda _: "<html>异常</html>"))
