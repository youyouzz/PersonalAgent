"""SAFE lists yuan per 100 units of USD and HKD, newest trading day first."""
import re
from datetime import date
from calendar import monthrange

URL = "https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do"
FEEDS = {"safe_fx": {"freq": "D", "fields": {
    "usd_cny": ("每美元人民币中间价", "元", "forex"),
    "hkd_cny": ("每港元人民币中间价", "元", "forex"),
}}, "safe_reserves": {"lag": 5, "freq": "M", "history": 13, "fields": {
    "reserves": ("月末外汇储备", "亿美元", "forex"),
}}, "safe_flows": {"lag": 9, "freq": "M", "history": 13, "fields": {
    "settled": ("银行结汇（当月）", "亿元", "forex"),
    "sold": ("银行售汇（当月）", "亿元", "forex"),
}}}


def fetch(feed_id, start, end, get):
    if feed_id != "safe_fx":
        return _monthly(feed_id, start, end, get)
    html = get(URL, data={"startDate": start.isoformat(), "endDate": end.isoformat(), "queryYN": "true"})
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    if "没有查询到符合条件的数据" in html and "人民币汇率中间价列表" not in html:
        return []
    table = re.search(r'<table\b[^>]*\bid=["\']InfoTable["\'][^>]*>(.*?)</table>', html, re.S | re.I)
    if not table:
        raise ValueError("外汇局未返回中间价表")
    headers = [s.strip() for s in re.findall(r"<th\b[^>]*>(.*?)</th>", table[1], re.S | re.I)]
    day, usd, hkd = (headers.index(name) for name in ("日期", "美元", "港元"))
    rows = []
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table[1], re.S | re.I):
        cols = re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.S | re.I)
        if not cols:
            continue
        if len(cols) <= max(day, usd, hkd):
            raise ValueError("中间价表列不完整")
        when = date.fromisoformat(cols[day].strip())
        u, h = (round(float(cols[i]) / 100, 8) for i in (usd, hkd))
        if not (start <= when <= end and 1 < u < 20 and h > 0 and 6 < u / h < 10):
            raise ValueError("中间价日期、单位或交叉汇率异常")
        rows.append(dict(period=when.isoformat(), published=when.isoformat(), url=URL,
                         values={"usd_cny": u, "hkd_cny": h}))
    if not rows or (end - start).days >= 28 and len(rows) < (end - start).days * .35:
        raise ValueError("中间价返回覆盖异常，暂不标记区间已检查")
    return rows


def _monthly(feed_id, start, end, get):
    root = "https://www.safe.gov.cn"
    path = "/safe/sjjd/index.html"
    reserve = feed_id == "safe_reserves"
    pattern = (r'href="(/safe/\d{4}/\d{4}/\d+\.html)"\s+title="国家外汇管理局公布'
               r'(\d{4})年(\d{1,2})月' + ("末外汇储备规模" if reserve else "银行结售汇"))
    for _ in range(8):
        index = get(root + path)
        if "数据解读" not in index:
            raise ValueError("外汇局数据解读栏目不可用")
        for link, year, month in re.findall(pattern, index):
            d = date(int(year), int(month), monthrange(int(year), int(month))[1])
            if d < start:
                return
            if d > end:
                continue
            raw = get(root + link)
            pub = re.search(r'name="PubDate" content="([\d-]+)', raw)
            body = re.sub(r"\s+|<[^>]+>", "", raw)
            label = f"{year}年{month}月"
            if reserve:
                match = re.search(label + r"末，我国外汇储备规模为([\d.]+)亿美元", body)
            else:
                match = re.search(label + r"，银行结汇([\d.]+)亿元人民币，售汇([\d.]+)亿元人民币", body)
            if not pub or not match:
                raise ValueError(f"外汇局{label}公告日期、金额或单位不符")
            names = ("reserves",) if reserve else ("settled", "sold")
            yield dict(period=d.strftime("%Y-%m"), published=pub[1], url=root + link,
                       values=dict(zip(names, map(float, match.groups()))))
            if d == start:
                return
        more = re.search(r'href="(/safe/sjjd/index_\d+\.html)" title="下一页"', index)
        if not more:
            return
        path = more[1]
