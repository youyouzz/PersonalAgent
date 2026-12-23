"""人民银行调查统计司月报。社融仅取金融统计报告中直接披露的存量。"""
import re
from calendar import monthrange
from datetime import date
from html.parser import HTMLParser
from unicodedata import normalize
from urllib.parse import urljoin

INDEX = "https://www.pbc.gov.cn/diaochatongjisi/116219/116225/index.html"
FEEDS = {"pbc_money": {"lag": 8, "freq": "M",
    "optional": {f"{i:02}": ("fx_reserves",) for i in range(1,13) if i % 3}, "fields": {
    "m0": ("M0余额", "万亿元", "money"),
    "m0_yoy": ("M0余额同比", "%", "money"),
    "m1": ("M1余额（新口径）", "万亿元", "money"),
    "m1_yoy": ("M1余额同比（新口径）", "%", "money"),
    "m2": ("M2余额", "万亿元", "money"),
    "m2_yoy": ("M2余额同比", "%", "money"),
    "loans": ("人民币贷款余额", "万亿元", "debt"),
    "loans_yoy": ("人民币贷款余额同比", "%", "debt"),
    "deposits": ("人民币存款余额", "万亿元", "money"),
    "deposits_yoy": ("人民币存款余额同比", "%", "money"),
    "household_loans_ytd": ("住户人民币贷款年内累计增减", "万亿元", "debt"),
    "tsf": ("社会融资规模存量", "万亿元", "debt"),
    "tsf_yoy": ("社会融资规模存量同比", "%", "debt"),
    "gov_bonds": ("社融中政府债券余额", "万亿元", "debt"),
    "gov_bonds_yoy": ("社融中政府债券余额同比", "%", "debt"),
    "fx_reserves": ("央行季末外汇储备余额", "万亿美元", "money"),
    "interbank_rate": ("同业拆借月加权平均利率", "%", "money"),
    "repo_rate": ("质押式回购月加权平均利率", "%", "money"),
}}}

_MONTHS = {"一季度": 3, "第一季度": 3, "上半年": 6, "前三季度": 9, "全年": 12, "": 12}
_NUMBER = r"(\d+(?:\.\d+)?)"


def _report(title):
    match = re.fullmatch(r"(\d{4})年(\d{1,2}月|第一季度|一季度|上半年|前三季度|全年)?"
                         r"金融统计数据报告", "".join(title.split()))
    if match:
        year, span = match.groups("")
        month = int(span[:-1]) if span.endswith("月") else _MONTHS[span]
        year = int(year)
        return date(year, month, monthrange(year, month)[1])


class _Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.meta = {}
        self.anchor = None
        self.reports = []
        self.next_page = None
        self.text = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            attrs = dict(attrs)
            self.meta[attrs.get("name")] = attrs.get("content", "")
        elif tag == "a":
            self.anchor = dict(attrs), len(self.text)

    def handle_data(self, data):
        self.text.append(data)

    def handle_endtag(self, tag):
        if tag != "a" or not self.anchor:
            return
        attrs, pos = self.anchor
        self.anchor = None
        label = attrs.get("title") or "".join(self.text[pos:]).strip()
        if label == "下一页":
            path = attrs.get("tagname") or attrs.get("href")
            if path and not path.startswith("["):
                self.next_page = _url(path)
        report = _report(label)
        if report:
            self.reports.append((report, _url(attrs["href"])))


def _url(path):
    url = urljoin(INDEX, path)
    if not url.startswith(urljoin(INDEX, "./")):
        raise ValueError("央行公报链接超出调查统计司数据解读栏目")
    return url


def _values(page, when):
    title = page.meta.get("ArticleTitle")
    if title and _report(title) != when:
        raise ValueError("央行公报标题与目录不符")
    text = normalize("NFKC", "".join("".join(page.text).split()))
    values = {}
    # 社融中“对实体经济发放的人民币贷款余额”与全口径人民币贷款余额不同。
    labels = {
        "tsf": "社会融资规模存量", "gov_bonds": "政府债券余额",
        "m0": r"\(M0\)余额", "m2": r"\(M2\)余额",
        "loans": "月末人民币贷款余额", "deposits": "月末人民币存款余额",
    }
    if when.year >= 2025:  # 不接入旧口径，也不从文末回溯表推算同比。
        labels["m1"] = r"\(M1\)余额"
    for key, label in labels.items():
        match = re.search(label + "为?" + _NUMBER + r"万亿元(?:,同比(增长|下降)" + _NUMBER + "%)?", text)
        if match:
            values[key] = float(match[1])
            if match[2]:
                values[key + "_yoy"] = float(match[3]) * (-1 if match[2] == "下降" else 1)
    if "m2" not in values:
        raise ValueError("央行金融统计报告未找到M2余额")
    # 只采集有年内累计时间说明的住户增减，亿元统一换为万亿元。
    change = re.search(r"(?<!\d)(?:1月份?|前[一二两三四五六七八九十]+个月|一季度|上半年|前三季度|全年)"
                       r"人民币贷款(?:增加|减少)[\d.]+万?亿元。分部门看,住户贷款"
                       r"(增加|减少)" + _NUMBER + "(万?亿元)", text)
    if change:
        amount = float(change[2]) / (10000 if change[3] == "亿元" else 1)
        values["household_loans_ytd"] = -amount if change[1] == "减少" else amount
    for key, pattern in (
        ("fx_reserves", "国家外汇储备余额为?" + _NUMBER + "万亿美元"),
        ("interbank_rate", "同业拆借月?加权平均利率为" + _NUMBER + "%"),
        ("repo_rate", "质押式(?:债券)?回购月?加权平均利率为" + _NUMBER + "%"),
    ):
        match = re.search(pattern, text)
        if match:
            values[key] = float(match[1])
    return values


def fetch(feed_id, start, end, get):
    """Filter by observation month-end, not the publication day in the following month."""
    url = INDEX
    seen = set()
    while url:
        if url in seen:
            raise ValueError("央行公报目录分页循环")
        seen.add(url)
        page = _Page(get(url))
        if not page.reports:
            raise ValueError("未识别央行公报目录")
        for when, link in page.reports:
            if not start <= when <= end or link in seen:
                continue
            seen.add(link)
            article = _Page(get(link))
            published = date.fromisoformat(article.meta.get("PubDate", ""))
            if published < when:
                raise ValueError("央行公报发布日期早于观测期末")
            yield dict(period=when.isoformat()[:7], published=published.isoformat(),
                       url=link, values=_values(article, when))
        if min(when for when, _ in page.reports) <= start:
            break
        url = page.next_page
