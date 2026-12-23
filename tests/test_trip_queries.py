"""Offline checks for the Trip.com read-only request boundary."""

import json
import unittest

from core.coverage import DEFAULT_LIMIT
from sources.trip import queries


class TripQueriesTest(unittest.TestCase):
    def request(self, action, **changes):
        params = {**queries.DESCRIBE["example"][action], **changes}
        return queries.routes(action, params)[0]["arguments"]

    def test_only_declared_tools_and_inputs(self):
        tools = {"hotels": "search_hotels", "flights": "search_flights",
                 "trains": "search_trains", "cars": "search_car_rentals"}
        self.assertEqual(set(queries.ACTIONS), set(tools))
        for action, tool in tools.items():
            params = queries.DESCRIBE["example"][action]
            normalized = queries.canonical_input(action, params)
            self.assertEqual(queries.canonical_input(action, normalized), normalized)
            call, = queries.routes(action, normalized)
            self.assertEqual(set(call), {"via", "tool", "arguments"})
            self.assertEqual((call["via"], call["tool"]), ("trip-mcp", tool))
            self.assertEqual(call["arguments"]["head"]["currency"], "CNY")
            self.assertEqual(json.loads(json.dumps(call, allow_nan=False)), call)
            for key in params:
                with self.subTest(action=action, missing=key), self.assertRaises(ValueError):
                    queries.routes(action, {k: v for k, v in params.items() if k != key})
            for extra in ({"tool": "book"}, {"headers": {}}, {"phone": "123456789"}, {"query": "test"}):
                with self.subTest(action=action, extra=extra), self.assertRaises(ValueError):
                    self.request(action, **extra)
        with self.assertRaises(ValueError):
            queries.routes("book", {})

    def test_hotel_dates_market_coordinates_and_page(self):
        args = self.request("hotels", city="上海", latitude="31.2304", longitude="121.4737",
                            adults="2", locale="zh-HK", limit=5)
        self.assertEqual(args["head"], {"locale": "zh-HK", "currency": "CNY", "deviceType": "Desktop",
                                        "userCountryCode": "CN", "pos": "CN"})
        self.assertEqual(args["destination"], {"cityName": "上海", "latitude": 31.2304, "longitude": 121.4737})
        self.assertEqual(args["stay"], {"adults": 2, "roomCount": 1, "checkIn": "20270110", "checkOut": "20270111"})
        self.assertEqual(args["page"], {"index": 1, "size": 5})
        for change in ({"latitude": 91}, {"longitude": "-180.1"}, {"longitude": float("nan")},
                       {"latitude": False}, {"latitude": "1e10"}, {"adults": "9"}, {"adults": 1.5},
                       {"checkin": "2027-01-11"}, {"checkout": "2027-02-29"}, {"market": "USA"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.request("hotels", **change)

    def test_one_way_and_return_flight(self):
        args = self.request("flights", origin="bjs", destination="sha")
        self.assertEqual(args["route"], {"departureCity": "BJS", "arrivalCity": "SHA"})
        self.assertEqual(args["dates"], {"departureStart": "2027-01-10", "departureEnd": "2027-01-10"})
        self.assertEqual(args["passengers"], {"adults": 1, "children": 0, "infants": 0})
        self.assertNotIn("filters", args)
        nonstop = self.request("flights", direct="only")
        self.assertIs(nonstop["filters"]["nonstopOnly"], True)
        self.assertEqual((args["tripType"], args["cabin"], args["limit"]), ("OW", "Y", DEFAULT_LIMIT))
        rt = self.request("flights", return_date="2027-01-15", adults=2, cabin="C", currency="hkd", locale="zh-HK")
        self.assertEqual(rt["tripType"], "RT")
        self.assertEqual(rt["dates"]["returnStart"], rt["dates"]["returnEnd"])
        self.assertEqual(rt["dates"]["returnEnd"], "2027-01-15")
        self.assertEqual(rt["head"], {"locale": "zh-HK", "currency": "HKD", "language": "zh"})
        for change in ({"origin": "Beijing"}, {"destination": "bjs"}, {"cabin": "Z"}, {"adults": True},
                       {"direct": True}, {"filters": {"nonstopOnly": True}},
                       {"return_date": "2027-01-09"}, {"date": "20270110"}, {"currency": "￥"}, {"limit": 21}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.request("flights", **change)

    def test_train_by_station_and_trip_type(self):
        args = self.request("trains", origin="北京南", destination="上海虹桥", adults="2", limit=3)
        self.assertEqual(args["departureLocation"], {"name": "北京南"})
        self.assertEqual(args["arrivalLocation"], {"name": "上海虹桥"})
        self.assertEqual(args["departureDate"], "2027-01-10")
        self.assertEqual(args["passengers"], [{"type": 2}, {"type": 2}])
        self.assertEqual(args["limit"], 3)
        self.assertNotIn("preference", args)
        self.assertEqual(args["head"]["locale"], "zh-HK")
        direct = self.request("trains", direct="only", sort="FASTEST", locale="en-US")
        self.assertEqual(direct["preference"], {"directOnly": True, "sortBy": "FASTEST"})
        self.assertEqual(direct["head"]["locale"], "en-US")
        self.assertEqual(self.request("trains", sort="CHEAPEST")["preference"], {"sortBy": "CHEAPEST"})
        for change in ({"direct": "yes"}, {"sort": "best"}, {"origin": "Shanghai Hongqiao"}, {"return_date": "2027-01-15"},
                       {"locale": "en"}, {"limit": True}, {"adults": "0"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.request("trains", **change)

    def test_cars_unsupported_market_and_times(self):
        args = self.request("cars")
        self.assertEqual(args["pickup"], {"name": "Los Angeles International Airport"})
        self.assertEqual(args["pickupTime"], "2027-01-10 10:00")
        self.assertNotIn("country", args)
        for change in ({"country": "cn"}, {"country": ""}, {"limit": 5}, {"dropoff_time": "2027-01-10 10:00"},
                       {"pickup_time": "2027-01-10T10:00"}, {"dropoff_time": "2027-01-12 24:00"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.request("cars", **change)

    def test_reject_contacts_links_and_hidden_characters(self):
        for action, field in (("hotels", "city"), ("trains", "origin"), ("cars", "pickup")):
            for value in ("name@example.com", "上海 123 4567 8910", "https://example.com", "测试\n地址",
                          "Foo\u202eBar", "12345678", "phone:123456789", {"name": "test"}):
                with self.subTest(action=action, value=value), self.assertRaises(ValueError):
                    self.request(action, **{field: value})


if __name__ == "__main__":
    unittest.main()
