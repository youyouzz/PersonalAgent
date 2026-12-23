"""海关总署货物贸易数据，取自国家统计局月度经济运行发布会的主要指标表。"""
import re
from . import nbs


URL = nbs.URL
_FIELDS = {
    "exports": ("出口额", "亿元"),
    "exports_yoy": ("出口同比", "%"),
    "imports": ("进口额", "亿元"),
    "imports_yoy": ("进口同比", "%"),
    "trade_total": ("进出口总额", "亿元"),
    "trade_total_yoy": ("进出口总额同比", "%"),
    "trade_balance": ("贸易差额", "亿元"),
}
FEEDS = {"customs_trade": {"lag": 10, "freq": "M", "history": 12, "skip_months": (1,),
                         "optional": {"02": tuple(_FIELDS)}, "fields": {
    key + suffix: (f"{label}（{period}）", unit, "trade")
    for suffix, period in (("", "当月"), ("_ytd", "年初累计"))
    for key, (label, unit) in _FIELDS.items()
}}}


def _values(freq, page, last):
    data = nbs.table_rows(page, last)
    labels = {"进出口总额（亿元）": "trade_total", "出口额": "exports", "进口额": "imports"}
    if labels.keys() - data.keys():
        raise ValueError("进出口栏目或单位缺失")
    month = last.month
    values = {}
    for offset, suffix in ((0, ""), (2, "_ytd")):
        # 1—2 月合并发布，当月栏为空时只收累计值。
        if month == 2 and not suffix and all(data[k][:2] == ["…", "…"] for k in labels):
            continue
        for label, key in labels.items():
            amount, growth = data[label][offset:offset + 2]
            if not re.fullmatch(r"\d+", amount) or not re.fullmatch(r"-?\d+(?:\.\d+)?", growth):
                raise ValueError(f"统计局{label}数值异常")
            values[key + suffix] = int(amount)
            values[key + "_yoy" + suffix] = float(growth)
        exports, imports, total = (values[k + suffix] for k in ("exports", "imports", "trade_total"))
        if abs(exports + imports - total) > 1:  # 亿元取整
            raise ValueError("进出口合计与分项不符")
        values["trade_balance" + suffix] = exports - imports
    return values


def fetch(feed_id, start, end, get):
    return nbs.releases("M", start, end, get, _values)
