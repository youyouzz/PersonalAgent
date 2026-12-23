"""Synthetic MCP results through the repository's public read and replay paths."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from core import content, platforms
from sources.trip import adapter, mcp

DAY = "2027-01-10"
LINK = "https://www.trip.com/t/demo01"
HOTEL_URL = ("https://hk.trip.com/hotels/detail?hotelid=123&checkIn=2027-01-10&checkOut=2027-01-11"
             "&adult=1&children=0&crn=1&curr=CNY&locale=zh-HK&sid=PRIVATE")
HOTEL = {"name": {"display": "Hotel Example"}, "hotelId": "123", "location": {"cityName": "示例市"},
         "prices": {"nightlyBeforeTax": {"amount": "100.00"}, "stayTotalWithTax": {"amount": "112"},
                    "currency": "CNY"}, "star": {"type": "DIAMOND", "value": 5},
         "rating": {"score": 4.5, "fullScore": 5}, "actions": {"targetLink": {"online": HOTEL_URL}}}
TRAIN = {"departure": {"name": "甲南"}, "arrival": {"name": "乙東"}, "trainNumbers": ["G123"],
         "departureDateTime": DAY + " 09:20:00", "arrivalDateTime": DAY + " 12:50:00",
         "cheapestPrice": {"currency": "CNY", "amount": "88.5"}, "bookingLinks": {"online": LINK},
         "segments": [{"fares": [{"fareClass": "二等座", "fareName": "adult",
                                   "price": {"amount": 88.5, "currency": "CNY"}}]}]}
LEG = {"departure": {"airportCode": "AAA", "city": "甲城", "cityCode": "BJS"},
       "arrival": {"airportCode": "BBB", "city": "乙城", "cityCode": "SHA"},
       "departureTime": DAY + " 08:00:00", "arrivalTime": DAY + " 10:10:00",
       "connectionCount": 0, "segments": [{"flightNumber": "XY123", "stopCount": 0}]}
DEAL = {"currentPrice": 299, "currency": "CNY", "priceBasis": "ADULT_UNIT_PRICE", "cabinLabel": "經濟艙",
        "departureDate": DAY, "tripType": "OW", "journeys": [LEG], "bookingLinks": {"online": LINK}}


def body(**data):
    return {"code": "SUCCESS", "data": data, "requestId": "PRIVATE"}


def trains(*offers):
    return body(departure={"name": "甲（全部）"}, arrival={"name": "乙東"}, offers=list(offers))


def hotels(*rows):
    return body(pagination={"index": 1, "returnedCount": len(rows), "totalCount": len(rows)}, hotels=list(rows))


class TripTest(unittest.TestCase):
    def receipt(self, action, data, **changes):
        params = {**adapter.DESCRIBE["example"][action], **changes}
        r = platforms.normalize("trip", action, params, "trip-mcp", data)
        platforms.validate_result(json.loads(json.dumps(r)))
        self.assertNotIn("PRIVATE", str(r))
        return r

    def test_run_uses_only_generated_request(self):
        params = dict(adapter.DESCRIBE["example"]["hotels"], limit=2)
        with patch.object(mcp, "fetch_call", return_value={"structuredContent": hotels(HOTEL)}) as fetch:
            info = platforms.describe_action("trip", "hotels")
            self.assertFalse(info["access_checked"])
            self.assertEqual(info["paths"]["trip-mcp"]["runner"], "agent")
            self.assertEqual(platforms.plan("trip", "hotels", params, [], local=True)["steps"], [])
            step, = platforms.plan("trip", "hotels", params, ["trip-mcp"], local=True)["steps"]
            for extra in ({"url": "https://example.org"}, {"tool": "book"}, {"uid": "PRIVATE"}):
                with self.assertRaises(ValueError):
                    platforms.execute("trip", "hotels", {**params, **extra}, "trip-mcp")
            fetch.assert_not_called()
            out = platforms.execute("trip", "hotels", params, "trip-mcp")
            fetch.assert_called_once_with("search_hotels", step["arguments"])
            self.assertEqual(out["status"], "ok")
            platforms.validate_result(out)

    def test_hotel_total_is_not_the_nightly_price(self):
        result = self.receipt("hotels", {"result": {"structuredContent": hotels(HOTEL)}})
        hotel, = result["items"]
        self.assertEqual((hotel["name"], hotel["nightly_before_tax"], hotel["stay_total_with_tax"]),
                         ("Hotel Example", "100.00", "112"))
        self.assertIsNone(hotel["stars"])  # A Trip.com grade is not a star rating.
        self.assertEqual(result["coverage"]["window"], "first_page")
        self.assertNotIn("sid=", hotel["url"])
        result["input"]["checkout"] = "2027-01-12"
        with self.assertRaises(ValueError):
            platforms.validate_result(result)
        for text in ("tel:1234567", "电话 1234567", "TEL 1234567"):
            self.assertNotIn("1234567", content.clean(text, 100))
        data = hotels(dict(HOTEL, prices={"currency": "CNY", "nightlyBeforeTax": {"amount": 95}}))
        self.assertEqual(self.receipt("hotels", data)["missing"], ["stay_total_with_tax"])

    def test_train_city_expansion_other_station_and_direct_filter(self):
        params = dict(origin="甲南站", destination="乙东", direct="only", limit=2)
        other = dict(TRAIN, arrival={"name": "乙西"})
        r = self.receipt("trains", trains(TRAIN, other), **params)
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["missing"], ["station_match"])
        self.assertEqual([t["station_match"] for t in r["items"]], [True, False])
        self.assertEqual(r["items"][0]["adult_seats"], [{"class": "二等座", "amount": "88.5"}])
        self.assertEqual(r["coverage"]["stop_reason"], "user_limit")
        r["items"][1]["station_match"] = True
        with self.assertRaises(ValueError):
            platforms.validate_result(r)
        transfer = dict(TRAIN, trainNumbers=["G1", "G2"], transferCount=1)
        self.assertEqual(self.receipt("trains", trains(transfer), **params)["status"], "failed")
        self.assertEqual(self.receipt("trains", trains(dict(TRAIN, trainNumbers="G123")))["status"], "failed")
        unknown = self.receipt("trains", trains(TRAIN), origin="甲北")
        self.assertIsNone(unknown["items"][0]["station_match"])
        self.assertEqual(unknown["coverage"]["stop_reason"], "unknown")

    def test_flight_price_route_and_connections(self):
        data = dict(body(deals=[DEAL]), warnings=[{"code": "CACHED_FARES", "message": "PRIVATE"}])
        r = self.receipt("flights", data, direct="only")
        self.assertEqual((r["status"], r["items"][0]["cached_per_adult"]), ("ok", "299"))
        leg = r["items"][0]["journeys"][0]
        self.assertEqual((leg["origin"], leg["destination"]), ("AAA", "BBB"))
        leg["origin_code"] = "XYZ"
        with self.assertRaises(ValueError):
            platforms.validate_result(r)
        no_code = dict(LEG, departure={"airportCode": "AAA", "city": "甲城"})
        result = self.receipt("flights", body(deals=[dict(DEAL, journeys=[no_code])]))
        self.assertEqual(result["missing"], ["city_codes"])
        for change in ({"cabinLabel": "商務艙"}, {"currency": "USD"}, {"priceBasis": "UNKNOWN"},
                       {"journeys": [dict(LEG, connectionCount=1)]}, {"currentPrice": -1},
                       {"journeys": [dict(LEG, departureTime="2027-01-11 01:00:00")]},
                       {"bookingLinks": {"online": "https://www.trip.com.example.org/t/demo"}}):
            with self.subTest(change=change):
                r = self.receipt("flights", body(deals=[dict(DEAL, **change)]), direct="only")
                self.assertEqual((r["status"], r["items"]), ("failed", []))

    def test_return_flight_checks_both_dates_and_directions(self):
        other = dict(LEG, departure=LEG["arrival"], arrival=LEG["departure"],
                     departureTime="2027-01-12 12:00:00", arrivalTime="2027-01-12 14:00:00")
        two = body(deals=[dict(DEAL, tripType="RT", journeys=[LEG, other])])
        self.assertEqual(self.receipt("flights", two, return_date="2027-01-12")["status"], "ok")
        self.assertEqual(self.receipt("flights", two, return_date="2027-01-13")["status"], "failed")
        self.assertEqual(self.receipt("flights", two)["status"], "failed")

    def test_vehicles_have_a_limited_recommendation_window(self):
        data = body(criteria={"pickup": {"name": "Example Airport"}, "dropoff": {"name": "Example Airport"},
                              "pickupTime": DAY + " 10:00:00", "dropoffTime": "2027-01-12 10:00:00"},
                    offers=[{"vehicleName": "Demo", "vendor": {"name": "Example"},
                             "price": {"currency": "CNY", "totalPrice": 200}, "bookingLinks": {"online": LINK}}])
        r = self.receipt("cars", data)
        self.assertEqual(r["coverage"], {"returned": 1, "window": "recommendations", "stop_reason": "tool_limit"})
        self.assertEqual(r["items"][0]["rental_total"], "200")
        self.assertEqual(self.receipt("cars", data, pickup_time=DAY + " 12:00")["status"], "failed")

    def test_errors_wrong_tools_and_incomplete_material_never_become_empty(self):
        for data in (None, {}, [], {"content": [{"text": "no results"}]}, {"empty": True},
                     {"code": "FAILED", "data": {"deals": []}}, {"code": "SUCCESS", "data": {}},
                     dict(body(deals=[]), meta={"capabilityId": "trains.search"}),
                     dict(body(deals=[]), warnings=[{"code": "UNKNOWN"}])):
            with self.subTest(data=data):
                self.assertEqual(self.receipt("flights", data)["status"], "failed")
        for data in ({"error": {"code": 429, "message": "PRIVATE"}},
                     {"isError": True, "content": [{"text": "rate limit PRIVATE"}]},
                     {"structuredContent": {"code": "RATE_LIMITED", "message": "PRIVATE"}},
                     {"result": {"isError": True, "content": [{"text": "rate limit PRIVATE"}]}}):
            r = self.receipt("flights", data)
            self.assertEqual((r["status"], r["error"]["code"]), ("blocked", "RATE_LIMITED"))
        self.assertEqual(self.receipt("flights", body(deals=[]))["status"], "empty")
        self.assertEqual(self.receipt("hotels", hotels())["status"], "empty")
        self.assertEqual(self.receipt("hotels", body(hotels=[]))["status"], "failed")
        data = deepcopy(DEAL)
        data["bookingLinks"]["online"] = "http://example.org/PRIVATE"
        partial = self.receipt("flights", body(deals=[DEAL, data]))
        self.assertEqual((len(partial["items"]), partial["missing"]), (1, ["invalid_items"]))
        self.assertEqual(self.receipt("flights", {"error": "NO_ROUTE"})["status"], "not_attempted")


if __name__ == "__main__":
    unittest.main()
