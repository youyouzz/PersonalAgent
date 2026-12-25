"""Build read-only Trip.com MCP calls from explicit, validated search criteria."""

from datetime import date, datetime
import re

from core import content
from core.coverage import DEFAULT_LIMIT

TOOLS = {"hotels": "search_hotels", "flights": "search_flights",
         "trains": "search_trains", "cars": "search_car_rentals"}
ACTIONS = tuple(TOOLS)
VIA = "trip-mcp"
DESCRIBE = {
    "example": {
        "hotels": {"city": "Shanghai", "latitude": 31.2304, "longitude": 121.4737,
                   "checkin": "2027-01-10", "checkout": "2027-01-11"},
        "flights": {"origin": "BJS", "destination": "SHA", "date": "2027-01-10"},
        "trains": {"origin": "Beijing South", "destination": "Shanghai Hongqiao", "date": "2027-01-10"},
        "cars": {"pickup": "Los Angeles International Airport", "country": "US",
                 "pickup_time": "2027-01-10 10:00", "dropoff_time": "2027-01-12 10:00"},
    },
    "paths": {VIA: {"login": "none", "account": "none",
                    "note": "Trip.com 国际站只读查询，仅发送行程条件。最终价格和可售性须到预订页确认"}},
    "about": {"hotels": "按城市和已核实的坐标查一间房的首批参考价",
              "flights": "按 IATA 城市代码查单程或往返机票，价格来自缓存",
              "trains": "按城市或车站名称查单程列车，最低票价不代表指定席别有票",
              "cars": "同地取还车，只返回部分推荐车型及参考价，不支持中国大陆取车"},
}


def _field(means, kind="string", **rules):
    return {"required": "default" not in rules, "type": kind, "means": means, **rules}


def describe_params(action):
    out = {"currency": _field("三位币种代码", default="CNY"),
           "locale": _field("结果语言", default="zh-HK", choices=["zh-HK", "en-US"])}
    if action == "cars":
        return dict(out, pickup=_field("取还车地点名称"), country=_field("取车国家或地区两位代码，不支持 CN"),
                    pickup_time=_field("取车当地时间 YYYY-MM-DD HH:mm"),
                    dropoff_time=_field("还车当地时间 YYYY-MM-DD HH:mm"))
    out.update(limit=_field("本次最多返回的条数", "integer", default=DEFAULT_LIMIT, min=1, max=20),
               adults=_field("成人数", "integer", default=1, min=1, max=8 if action == "hotels" else 9))
    if action == "hotels":
        return dict(out, city=_field("目的地城市名称"), market=_field("所在地和销售市场两位代码", default="CN"),
                    latitude=_field("目的地纬度", "number", min=-90, max=90),
                    longitude=_field("目的地经度", "number", min=-180, max=180),
                    checkin=_field("入住日期 YYYY-MM-DD"), checkout=_field("离店日期 YYYY-MM-DD"))
    if action not in ("flights", "trains"):
        raise ValueError("不支持的 Trip.com 动作")
    place = "IATA 三字城市代码" if action == "flights" else "车站或城市名称"
    out.update(origin=_field("出发地" + place), destination=_field("目的地" + place),
               date=_field("出发日期 YYYY-MM-DD"),
               direct=_field("only 仅直飞或直达，any 不限", default="any", choices=["any", "only"]))
    if action == "flights":
        out.update(cabin=_field("舱位", default="Y", choices=["Y", "W", "C", "F"]),
                   return_date=_field("返程日期 YYYY-MM-DD，省略则为单程", required=False))
    else:
        out["sort"] = _field("列车排序，默认由服务决定", required=False,
                             choices=["FASTEST", "EARLIEST", "LATEST", "CHEAPEST"])
    return out


EXTRA_PARAMS = {name: rule.get("choices") for action in ACTIONS for name, rule in describe_params(action).items()
                if name not in ("city", "limit")}


def _value(action, name, value, rule):
    if rule["type"] == "integer":
        if name == "adults" and isinstance(value, str) and re.fullmatch("[1-9]", value):
            value = int(value)
        if type(value) is not int or not rule["min"] <= value <= rule["max"]:
            raise ValueError(f"{name} 须为 {rule['min']} 到 {rule['max']} 的整数")
    elif rule["type"] == "number":
        if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9]+)?", value):
            value = float(value)
        if type(value) not in (int, float) or not rule["min"] <= value <= rule["max"]:
            raise ValueError(f"{name} 坐标无效")
    elif not isinstance(value, str) or not value:
        raise ValueError(f"请提供 {name}")
    elif "choices" in rule:
        if value not in rule["choices"]:
            raise ValueError(f"{name} 选项无效")
    elif name in ("checkin", "checkout", "date", "return_date"):
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError(f"{name} 须为 YYYY-MM-DD")
        date.fromisoformat(value)
    elif name in ("pickup_time", "dropoff_time"):
        # strptime, not fromisoformat: Python 3.14+ accepts "24:00" as next-day midnight.
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}", value):
            raise ValueError(f"{name} 须为 YYYY-MM-DD HH:mm")
        datetime.strptime(value, "%Y-%m-%d %H:%M")
    elif name in ("market", "country", "currency") or action == "flights":
        length = 2 if name in ("market", "country") else 3
        if not re.fullmatch("[a-zA-Z]{%d}" % length, value):
            raise ValueError(f"{name} 须为 {length} 位字母代码")
        value = value.upper()
    else:
        content.query(value, minimum=1)
        if (not value.isprintable() or not re.fullmatch(r"[\w .,()'’·&-]+", value)
                or not any(c.isalpha() for c in value) or sum(c.isdigit() for c in value) >= 7):
            raise ValueError(f"{name} 只接受地名")
    return value


def canonical_input(action, params):
    rules = describe_params(action)
    if not isinstance(params, dict) or params.keys() - rules.keys():
        raise ValueError("Trip.com 查询含不支持的参数")
    out = {name: _value(action, name, params.get(name, rule.get("default")), rule)
           for name, rule in rules.items() if rule["required"] or "default" in rule or name in params}
    if action == "hotels" and out["checkout"] <= out["checkin"]:
        raise ValueError("离店日期须晚于入住日期")
    if action in ("flights", "trains") and out["origin"].casefold() == out["destination"].casefold():
        raise ValueError("出发地和目的地须不同")
    if "return_date" in out and out["return_date"] < out["date"]:
        raise ValueError("返程不得早于出发日期")
    if action == "cars":
        if out["country"] == "CN":
            raise ValueError("Trip.com 不支持中国大陆取车")
        if out["dropoff_time"] <= out["pickup_time"]:
            raise ValueError("还车时间须晚于取车时间")
    return out


_params = canonical_input


def routes(action, params):
    p = canonical_input(action, params)
    head = {"locale": p["locale"], "currency": p["currency"]}
    args = {"head": head}
    if action == "hotels":
        head.update(deviceType="Desktop", userCountryCode=p["market"], pos=p["market"])
        args.update(destination={"cityName": p["city"], "latitude": p["latitude"], "longitude": p["longitude"]},
                    stay={"checkIn": p["checkin"].replace("-", ""), "checkOut": p["checkout"].replace("-", ""),
                          "roomCount": 1, "adults": p["adults"]},
                    page={"index": 1, "size": p["limit"]})
    elif action == "flights":
        head.update(language=p["locale"][:2])
        dates = {"departureStart": p["date"], "departureEnd": p["date"]}
        if "return_date" in p:
            dates.update(returnStart=p["return_date"], returnEnd=p["return_date"])
        args.update(route={"departureCity": p["origin"], "arrivalCity": p["destination"]}, dates=dates,
                    tripType="RT" if "return_date" in p else "OW", cabin=p["cabin"], limit=p["limit"],
                    passengers={"adults": p["adults"], "children": 0, "infants": 0})
        if p["direct"] == "only":
            args["filters"] = {"nonstopOnly": True}
    elif action == "trains":
        args.update(departureLocation={"name": p["origin"]}, arrivalLocation={"name": p["destination"]},
                    departureDate=p["date"], passengers=[{"type": 2} for _ in range(p["adults"])], limit=p["limit"])
        preference = {}
        if p["direct"] == "only":
            preference["directOnly"] = True
        if "sort" in p:
            preference["sortBy"] = p["sort"]
        if preference:
            args["preference"] = preference
    else:
        args.update(pickup={"name": p["pickup"]}, pickupTime=p["pickup_time"], dropoffTime=p["dropoff_time"])
    return [{"via": VIA, "tool": TOOLS[action], "arguments": args}]
