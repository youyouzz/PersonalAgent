"""Extract only the travel facts used by the host. Never infer a tax-inclusive fare."""

from datetime import datetime
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from core.content import clean


def _text(value):
    return clean(value, 120)


def _money(value):
    if value is None:
        return None
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", str(value)):
        raise ValueError("报价金额格式不合法")
    return str(value)


def _hotel_url(url, hotel_id, p):
    # Keep the selected hotel and stay, dropping referral and other opaque parameters.
    link = urlsplit(url)
    if (link.scheme != "https" or link.netloc not in ("www.trip.com", "hk.trip.com")
            or link.path != "/hotels/detail" or not re.fullmatch("[0-9]{1,20}", hotel_id)):
        raise ValueError("无效的 Trip.com 酒店链接")
    args = parse_qs(link.query, keep_blank_values=True)
    expected = {"hotelid": hotel_id, "checkIn": p["checkin"], "checkOut": p["checkout"],
                "adult": str(p["adults"]), "children": "0", "crn": "1",
                "locale": p["locale"], "curr": p["currency"]}
    if any(args.get(k) != [v] for k, v in expected.items()):
        raise ValueError("酒店链接与查询不一致")
    return link._replace(query=urlencode(expected), fragment="").geturl()


def _hotel(row, data, p):
    prices = row["prices"]
    url = row["actions"]["targetLink"]["online"]
    rating, star = row.get("rating") or {}, row.get("star") or {}
    return {"name": _text(row["name"]["display"]), "hotel_id": row["hotelId"],
            "url": _hotel_url(url, row["hotelId"], p), "currency": prices["currency"],
            "city": _text(row["location"]["cityName"]),
            "stars": star.get("value") if star.get("type") == "STAR" else None,
            "score": rating.get("score"), "score_scale": rating.get("fullScore"),
            "nightly_before_tax": _money((prices.get("nightlyBeforeTax") or {}).get("amount")),
            "stay_total_with_tax": _money((prices.get("stayTotalWithTax") or {}).get("amount"))}


def _flight(row, data, p):
    _check(row.get("tripType") == ("RT" if "return_date" in p else "OW"))
    _check(row.get("departureDate") == p["date"])
    legs = []
    for journey in row["journeys"]:
        segments = journey["segments"]
        legs.append({"origin": journey["departure"]["airportCode"],
                     "destination": journey["arrival"]["airportCode"],
                     "origin_city": _text(journey["departure"].get("city")),
                     "destination_city": _text(journey["arrival"].get("city")),
                     "origin_code": journey["departure"].get("cityCode"),
                     "destination_code": journey["arrival"].get("cityCode"),
                     "departure": journey["departureTime"], "arrival": journey["arrivalTime"],
                     "numbers": [_text(segment["flightNumber"]) for segment in segments],
                     "connections": journey.get("connectionCount"),
                     "stops": sum(s["stopCount"] for s in segments)
                     if all(type(s.get("stopCount")) is int for s in segments) else None})
    if row.get("priceBasis") != "ADULT_UNIT_PRICE":
        raise ValueError("无法确认成人单价")
    return {"journeys": legs, "currency": row["currency"], "cached_per_adult": _money(row.get("currentPrice")),
            "cabin": _text(row.get("cabinLabel")), "url": row["bookingLinks"]["online"]}


def _station_match(p, item):
    # A station name can resolve to a city-wide search. Compare the actual stop
    # to the requested name first, then the localized station resolved by Trip.
    certain = True
    for key in ("origin", "destination"):
        requested = p[key].casefold().removesuffix("站")
        actual = item[key].casefold().removesuffix("站")
        resolved = item["resolved_" + key].casefold()
        if requested == actual:
            continue
        if not resolved or re.search(r"全部|所有車站|all stations|\(all\)", resolved):
            certain = False
        elif actual != resolved.removesuffix("站"):
            return False
    return True if certain else None


def _train(row, data, p):
    fare = row["cheapestPrice"]
    _check(isinstance(row["trainNumbers"], list))
    numbers = [_text(number) for number in row["trainNumbers"]]
    changes = row.get("transferCount")
    if changes is None and len(numbers) == len(row.get("segments", [])) == 1:
        changes = 0  # Trip.com omits the zero on a single-segment train.
    seats = []
    if changes == 0 and len(row.get("segments", [])) == 1:
        for seat in row["segments"][0].get("fares", []):
            price = seat.get("price") or {}
            if seat.get("fareName") == "adult" and price.get("currency") == fare["currency"]:
                seats.append({"class": _text(seat["fareClass"]), "amount": _money(price["amount"])})
    item = {"origin": _text(row["departure"]["name"]), "destination": _text(row["arrival"]["name"]),
            "resolved_origin": _text(data["departure"]["name"]), "resolved_destination": _text(data["arrival"]["name"]),
            "departure": row["departureDateTime"], "arrival": row["arrivalDateTime"], "numbers": numbers,
            "changes": changes, "adult_seats": seats, "currency": fare["currency"],
            "lowest_fare": _money(fare.get("amount")), "url": row["bookingLinks"]["online"]}
    return dict(item, station_match=_station_match(p, item))


def _car(row, data, p):
    criteria, price = data["criteria"], row["price"]
    if (criteria["pickupTime"][:16] != p["pickup_time"] or criteria["dropoffTime"][:16] != p["dropoff_time"]):
        raise ValueError("取还车时间与查询不符")
    return {"name": _text(row["vehicleName"]), "vendor": _text(row["vendor"]["name"]),
            "pickup": _text(criteria["pickup"]["name"]), "dropoff": _text(criteria["dropoff"]["name"]),
            "currency": price["currency"], "rental_total": _money(price.get("totalPrice")),
            "url": row["bookingLinks"]["online"]}


PARSERS = {"hotels": _hotel, "flights": _flight, "trains": _train, "cars": _car}
SCOPE = {"hotels": "hotel", "flights": "flight", "trains": "train", "cars": "car"}
PRICES = {"hotels": ("nightly_before_tax", "stay_total_with_tax"), "flights": ("cached_per_adult",),
          "trains": ("lowest_fare",), "cars": ("rental_total",)}
TEXT = {"hotels": ("name", "city"), "flights": ("cabin",),
        "trains": ("origin", "destination", "resolved_origin", "resolved_destination"),
        "cars": ("name", "vendor", "pickup", "dropoff")}
EXTRA = {"hotels": {"hotel_id", "stars", "score", "score_scale"}, "flights": {"journeys"}, "cars": set(),
         "trains": {"numbers", "changes", "departure", "arrival", "station_match", "adult_seats"}}
CABINS = {"Y": ("經濟艙", "经济舱", "Economy"), "W": ("特選經濟艙", "超级经济舱", "Premium Economy"),
          "C": ("商務艙", "商务舱", "Business"), "F": ("頭等艙", "头等舱", "First")}


def _check(condition):
    if not condition:
        raise ValueError("Trip.com 条目、链接或行程条件不符")


def _schedule(leg, day):
    for key in ("departure", "arrival"):
        value = leg[key]
        _check(isinstance(value, str) and datetime.fromisoformat(value).isoformat(" ") == value)
    _check(leg["departure"][:10] == day)
    numbers = leg["numbers"]
    _check(isinstance(numbers, list) and 1 <= len(numbers) <= 20 and all(
        n and n == _text(n) and len(n) <= 32 for n in numbers))


def check_item(action, item, p):
    """Same checks on newly read and replayed items. Return explicit field gaps."""
    _check(set(item) == {"scope", "currency", "url", *PRICES[action], *TEXT[action], *EXTRA[action]})
    _check(item["scope"] == SCOPE[action] and item["currency"] == p["currency"])
    _check(all(item[k] and item[k] == _text(item[k]) for k in TEXT[action]))
    _check(all(item[k] == _money(item[k]) for k in PRICES[action]))
    gaps = {k for k in PRICES[action] if item[k] is None}
    if action == "hotels":
        _check(item["url"] == _hotel_url(item["url"], item["hotel_id"], p))
        _check(item["stars"] is None or type(item["stars"]) is int and 1 <= item["stars"] <= 5)
        for field in ("score", "score_scale"):
            value = item[field]
            _check(value is None or type(value) in (int, float) and 0 <= value <= 100)
        if item["score"] is not None:
            _check(item["score_scale"] and item["score"] <= item["score_scale"])
    else:
        _check(re.fullmatch(r"https://(?:www|hk)\.trip\.com/t/[A-Za-z0-9_-]{1,96}", item["url"]))
    if action == "flights":
        cabin = next((code for code, labels in CABINS.items() if item["cabin"] in labels), None)
        if not cabin:
            gaps.add("cabin")
        else:
            _check(cabin == p["cabin"])
        days = [p["date"]] + ([p["return_date"]] if "return_date" in p else [])
        _check(isinstance(item["journeys"], list) and len(item["journeys"]) == len(days))
        route = [p["origin"], p["destination"]]
        for leg, day in zip(item["journeys"], days):
            _check(isinstance(leg, dict) and set(leg) == {"origin", "destination", "departure", "arrival",
                                                        "origin_code", "destination_code", "origin_city", "destination_city",
                                                        "numbers", "connections", "stops"})
            _schedule(leg, day)
            for key, expected in zip(("origin", "destination"), route):
                _check(re.fullmatch("[A-Z]{3}", leg[key]))
                _check(leg[key + "_city"] == _text(leg[key + "_city"]))
                if leg[key + "_code"] is not None:
                    _check(leg[key + "_code"] == expected)
                elif leg[key] != expected:
                    gaps.add("city_codes")
            route.reverse()
            for key in ("connections", "stops"):
                if leg[key] is None:
                    gaps.add(key)
                else:
                    _check(type(leg[key]) is int and leg[key] >= 0)
            if p["direct"] == "only":
                _check(leg["connections"] == leg["stops"] == 0 and len(leg["numbers"]) == 1)
    if action == "trains":
        _schedule(item, p["date"])
        changes = item["changes"]
        _check(changes is None or type(changes) is int and changes >= 0)
        _check(p["direct"] != "only" or changes == 0)
        if changes is None:
            gaps.add("changes")
        _check(item["station_match"] is _station_match(p, item))
        if item["station_match"] is not True:
            gaps.add("station_match")
        _check(isinstance(item["adult_seats"], list) and (changes == 0 or not item["adult_seats"]))
        for seat in item["adult_seats"]:
            _check(isinstance(seat, dict) and set(seat) == {"class", "amount"} and seat["class"]
                   and seat["class"] == _text(seat["class"]) and seat["amount"] and seat["amount"] == _money(seat["amount"]))
    return gaps
