"""财政部国库司、债务管理司。财政收支为年内累计，地方债为当月流量或月末存量。"""

import re
from calendar import monthrange
from datetime import date
from html import unescape
from urllib.parse import urljoin


_FISCAL = {
    "fiscal_revenue": "全国一般公共预算收入", "fiscal_spending": "全国一般公共预算支出",
    "central_revenue": "中央一般公共预算收入", "local_revenue": "地方一般公共预算本级收入",
    "central_spending": "中央一般公共预算本级支出", "local_spending": "地方一般公共预算支出",
    "non_tax": "非税收入", "interest": "债务付息支出",
    "fund_revenue": "全国政府性基金预算收入", "fund_spending": "全国政府性基金预算支出",
    "central_fund_revenue": "中央政府性基金预算收入", "local_fund_revenue": "地方政府性基金预算本级收入",
    "central_fund_spending": "中央政府性基金预算本级支出", "local_fund_spending": "地方政府性基金预算支出",
    "land_revenue": "国有土地使用权出让收入", "land_spending": "国有土地使用权出让收入相关支出",
}
_TAX = {
    "tax_revenue": "税收收入", "vat": "国内增值税", "consumption_tax": "国内消费税",
    "corporate_tax": "企业所得税", "personal_tax": "个人所得税",
    "import_tax": "进口货物增值税、消费税", "tariff": "关税", "export_rebate": "出口退税",
    "urban_tax": "城市维护建设税", "vehicle_tax": "车辆购置税",
    "stamp_tax": "印花税", "securities_stamp_tax": "证券交易印花税",
    "resource_tax": "资源税", "deed_tax": "契税", "property_tax": "房产税",
    "land_use_tax": "城镇土地使用税", "land_vat": "土地增值税",
    "farmland_tax": "耕地占用税", "environment_tax": "环境保护税",
    "other_tax": "车船税、船舶吨税、烟叶税等其他各项税收收入合计",
}
_DEBT = {
    "local_debt": "地方政府债务余额（月末）", "general_debt": "地方政府一般债务余额（月末）",
    "special_debt": "地方政府专项债务余额（月末）", "local_issuance": "地方政府债券发行（当月）",
    "local_new": "新增地方政府债券发行（当月）", "local_refinancing": "再融资债券发行（当月）",
    "local_principal": "地方政府债券到期偿还本金（当月）", "local_interest": "地方政府债券支付利息（当月）",
}
FEEDS = {
    "mof_fiscal": {"lag": 12, "freq": "M", "history": 24, "skip_months": (1,), "fields": {
        key: (name + "（累计）", "亿元", group)
        for group, fields in (("fiscal", _FISCAL), ("tax", _TAX)) for key, name in fields.items()
    }},
    "mof_debt": {"lag": 15, "freq": "M", "history": 24, "fields": {
        key: (name, "亿元", "debt") for key, name in _DEBT.items()
    }},
}

_INDEX = {
    "mof_fiscal": ("https://gks.mof.gov.cn/tongjishuju/", "财政收支情况"),
    "mof_debt": ("https://zwgls.mof.gov.cn/tjsj/", "地方政府债券发行和债务余额情况"),
}
_MONTHS = {"一季度": 3, "第一季度": 3, "上半年": 6, "前三季度": 9, "全年": 12, "": 12}
_AMOUNT = r"(\d+(?:\.\d+)?)亿元"


def _period(title, suffix):
    year, label = title[:-len(suffix)].split("年", 1)
    month = _MONTHS.get(label)
    if month is None:
        match = re.fullmatch(r"(?:1[-—－至])?(\d{1,2})月", label)
        if not match:
            raise ValueError(f"无法识别财政部期别：{title}")
        month = int(match[1])
    return date(int(year), month, monthrange(int(year), month)[1])


def _fiscal(text, period):
    # 往年标题有时只写“11月”，正文须明确为 1-11 月累计。
    spans = [f"1-{period.month}月"] + [k for k, m in _MONTHS.items() if k and m == period.month]
    if period.month == 12:
        spans.append(f"{period.year}年")
    text = re.sub(r"1[—－至](?=\d+月)", "1-", text)
    if not any(span + "，全国一般公共预算收入" in text for span in spans):
        raise ValueError("财政收支正文累计期别不符")
    text = text.replace("出口货物退增值税、消费税", "出口退税")
    values = {}
    for key, name in {**_FISCAL, **_TAX}.items():
        # 证券交易印花税是印花税子项，不能代替总额。
        match = re.search(r"(?<!证券交易)" + name + _AMOUNT, text)
        if match:
            values[key] = float(match[1])
    if not {"fiscal_revenue", "fiscal_spending", "tax_revenue"} <= values.keys():
        raise ValueError("财政收支主要金额或单位缺失")
    return values


def _debt(text, period):
    month = f"{period.year}年{period.month}月"
    # 第二节也有相同字段，是累计值。只读取当月段内的发行额。
    issue = text.partition(month + "，全国发行")[2].partition(f"{period.year}年")[0]
    balance = text.partition(f"截至{month}末，全国地方政府债务余额")[2]
    paid = month + "，地方政府债券" if period.month == 1 else f"(?<!\\d){period.month}月当月"
    patterns = {
        "local_issuance": (issue, "全国发行地方政府债券(?:合计)?"),
        "local_new": (issue, "^新增(?:地方政府)?债券"),
        "local_refinancing": (issue, "全国发行再融资债券"),
        "local_principal": (text, paid + "到期偿还本金"),
        "local_interest": (text, paid + "(?:地方政府债券)?支付利息"),
        "general_debt": (balance, "一般债务"),
        "special_debt": (balance, "专项债务"),
    }
    values = {}
    for key, (section, pattern) in patterns.items():
        match = re.search(pattern + _AMOUNT, section)
        if match:
            values[key] = float(match[1])
    # 个别公报的余额简写为“亿。”，其余分项仍标明“亿元”。
    total = re.match(r"(\d+(?:\.\d+)?)亿(?:元|(?=。))", balance)
    if not total or "local_issuance" not in values:
        raise ValueError("地方债当月发行或月末余额的期别、金额或单位不符")
    values["local_debt"] = float(total[1])
    return values


def fetch(feed_id, start, end, get):
    """按目录从新到旧读取，范围只约束统计期末，发布日期取自公报元数据。"""
    base, suffix = _INDEX[feed_id]
    page = 0
    while True:
        index = get(base + (f"index_{page}.htm" if page else ""))
        links = re.findall(r'<a\s+href="([^"]+)"[^>]*>([^<]*?' + suffix + r')</a>', index)
        if not links:
            raise ValueError(f"未识别财政部目录：{base} 第{page + 1}页")
        for href, title in links:
            period = _period(title, suffix)
            if period < start:
                return
            if period > end:
                continue
            url = urljoin(base, href)
            if not url.startswith(base) or not url.endswith(".htm"):
                raise ValueError(f"财政部公报链接异常：{title}")
            raw = get(url)
            published = re.search(r'name="PubDate" content="(\d{4}-\d\d-\d\d)', raw)
            if (not published or date.fromisoformat(published[1]) < period
                    or f'name="ArticleTitle" content="{title}"' not in raw):
                raise ValueError(f"财政部公报标题或发布日期异常：{url}")
            text = re.sub(r"\s+", "", unescape(re.sub(r"<[^>]+>", "", raw)))
            parse = _fiscal if feed_id == "mof_fiscal" else _debt
            yield dict(period=period.strftime("%Y-%m"), published=published[1], url=url,
                       values=parse(text, period))
        page += 1
        if period == start:
            return
        pages = re.search(r"var\s+countPage\s*=\s*(\d+)", index)
        if not pages:
            raise ValueError(f"未识别财政部目录页数：{base}")
        if page >= int(pages[1]):
            return
