"""Offline checks for the optional 1688 wholesale source and order comparison. All data is made up.

Rows follow the OpenCLI 2.1.0 release (clis/1688/search.js, item.js). The package name is not
an identifier, so it is loaded with importlib. Until core/platforms.py registers 1688, tests
that use the shared receipt path register it in memory for their own duration only.
"""

import copy
from importlib import import_module
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/shopping/scripts"
sys.path[:0] = [str(ROOT), str(SCRIPTS)]
from core import platforms
from core.workspace import Store
import evidence
import history
from comparison import compare
wholesale = import_module("sources.1688.adapter")
del sys.path[:2]

REGISTERED = "1688" in platforms.SOURCES
ID, OTHER = "900000000001", "900000000002"
URL = f"https://detail.1688.com/offer/{ID}.html"
MATCH = {"model": "示例收纳盒", "size": "大号", "version": "加厚", "units": 1}
TIERS = {"2": "15.80", "100": "13.50", "1000": "12.50"}
LEAKS = ("b2b-", "winport", "alicdn", "源头工厂", "回头率", "spm", "demo_seller", "demo_wang",
         "贴牌", "定制", "48小时")
SEARCH = [
    {"rank": 1, "offer_id": ID, "member_id": "b2b-2200000000001", "shop_id": "demo-shop",
     "title": "示例 收纳盒 加厚款", "item_url": URL, "seller_name": "示例日用品厂",
     "seller_url": "https://winport.m.1688.com/page/index.html?memberId=b2b-2200000000001",
     "price_text": "¥12.5", "price_min": 12.5, "price_max": 12.5, "currency": "CNY",
     "moq_text": "2~99个", "moq_value": 2, "location": "浙江金华", "badges": ["源头工厂"],
     "sales_text": "已售3000+个", "return_rate_text": "回头率52%",
     "source_url": "https://s.1688.com/selloffer/offer_search.htm?keywords=demo&spm=a26352",
     "fetched_at": "2026-12-19T00:00:00.000Z", "strategy": "cookie"},
    # Upstream fell back to the card text for the price. It must not be mined for numbers.
    {"rank": 2, "offer_id": OTHER, "title": "2024新款 示例 收纳盒",
     "item_url": f"https://detail.1688.com/offer/{OTHER}.html",
     "price_text": "2024新款 示例 收纳盒 已售 100 件 浙江", "price_min": 2024, "price_max": 100,
     "moq_text": None, "moq_value": None, "seller_name": "示例商行 旺旺: demo_wang"},
    {"rank": 3, "offer_id": "900000000003", "title": "编号与链接不符",
     "item_url": "https://detail.1688.com/offer/900000000004.html"},
]
ITEM = {
    "offer_id": ID, "member_id": "b2b-2200000000001", "shop_id": "demo-shop", "title": "示例 收纳盒 加厚款",
    "item_url": URL, "main_images": ["https://cbu01.alicdn.com/img/demo.jpg"], "price_text": "¥12.50-15.80",
    "price_tiers": [
        {"quantity_text": "2个", "quantity_min": 2, "price_text": "15.80", "price": 15.8, "currency": "CNY"},
        {"quantity_text": "100个", "quantity_min": 100, "price_text": "13.50", "price": 13.5, "currency": "CNY"},
        {"quantity_text": "1000个", "quantity_min": 1000, "price_text": "12.50", "price": 12.5, "currency": "CNY"}],
    "currency": "CNY", "moq_text": "2个起批", "moq_value": 2, "seller_name": "示例日用品厂",
    "seller_url": "https://winport.m.1688.com/page/index.html?memberId=b2b-2200000000001",
    "shop_name": "示例日用品厂", "origin_place": "浙江金华", "delivery_days_text": "48小时内发货",
    "customization_text": "支持定制 旺旺: demo_seller", "private_label_text": "可贴牌",
    "visible_attributes": [{"key": "材质", "value": "PP"}], "sales_text": "已售 3000+个",
    "service_badges": ["源头工厂"], "stock_quantity": 0, "source_url": URL + "?spm=demo",
    "fetched_at": "2026-12-19T00:00:00.000Z", "strategy": "cookie",
}
# A price event written before 1688 existed. Its retail series must not move.
OLD_LINE = ('{"schema":"shopping-prices/1","type":"prices","run":"old","prices":[{"key":"taobao:900000000001:'
            '910000000002","match_id":"34b7637d82a542364063d4c6","condition":"new","observed_at":'
            '"2025-01-01T01:02:00+00:00","total":"277.00","conditions":["coupon"]}]}')
OLD_SERIES = "e7961f9b387a075585c78b94"


def flat(value):
    return json.dumps(value, ensure_ascii=False)


def batch(*rows):
    return {"schema": "shopping-batch/1", "offers": list(rows)}


def order(**patch):
    row = {"source": "1688", "item_id": ID, "scope": "detail", "title": "示例 收纳盒 加厚款",
           "variant": "白色 大号", "price": "13.50", "price_verified": True, "unit": "个", "moq": 2,
           "quantity": 100, "tiers": dict(TIERS), "shipping": "20", "tax": 0, "condition": "new",
           "available": True, "observed_at": "2025-06-01T09:00:00+08:00", "match": dict(MATCH)}
    row.update(patch)
    return row


def tmall():
    data = json.loads((ROOT / "tests/fixtures/shopping.json").read_text(encoding="utf-8"))
    return data["offers"][1]


class Offline(unittest.TestCase):
    def setUp(self):
        guard = mock.patch.object(socket, "socket", side_effect=AssertionError("network access"))
        guard.start()
        self.addCleanup(guard.stop)
        if not REGISTERED:
            patcher = mock.patch.object(platforms, "SOURCES", (*platforms.SOURCES, "1688"))
            patcher.start()
            self.addCleanup(patcher.stop)


class WholesaleSourceTest(Offline):
    def parse(self, action, params, data, via="opencli"):
        items, missing = wholesale.parse(action, params, copy.deepcopy(data), via)
        json.dumps(items, allow_nan=False)
        for item in items:
            self.assertEqual(item["url"], wholesale.canonical(item["item_id"]))
            self.assertEqual(wholesale.item_id(item["url"]), item["item_id"])
            self.assertEqual(item["scope"], wholesale.SCOPE[action])
            self.assertIn("price", item)
        self.assertTrue(all(isinstance(m, str) and m.isascii() for m in missing))
        for leak in LEAKS:
            self.assertNotIn(leak, flat(items))
        return items, missing

    def test_routes_use_only_upstream_read_commands(self):
        self.assertEqual(wholesale.ACTIONS, ("search", "detail"))
        self.assertEqual(wholesale.SCOPE, {"search": "card", "detail": "detail"})
        search = wholesale.routes("search", {"query": "示例 收纳盒", "limit": 20})
        self.assertEqual(search[0], {"via": "opencli", "argv": ["opencli", "1688", "search", "示例 收纳盒",
                                                                 "--limit", "20", "-f", "json"]})
        self.assertEqual(search[1]["open"], "https://s.1688.com/selloffer/offer_search.htm?charset=utf8"
                                            "&keywords=%E7%A4%BA%E4%BE%8B%20%E6%94%B6%E7%BA%B3%E7%9B%92")
        self.assertIn("不是整单价", search[1]["instruction"])
        detail = wholesale.routes("detail", {"target": URL + "?spm=a26352&tracelog=demo", "limit": 3})
        self.assertEqual(detail, wholesale.routes("detail", {"target": ID}))
        self.assertEqual(detail[0], {"via": "opencli", "argv": ["opencli", "1688", "item", ID, "-f", "json"]})
        self.assertEqual(detail[1]["open"], URL)
        for step in search + detail:
            self.assertFalse({"store", "assets", "download", "login", "whoami"} & set(step.get("argv", [])))
            if step["via"] == "host.browser":
                self.assertIn("只读", step["instruction"])
        for action, params in (("search", {"query": "x", "limit": 21}), ("search", {"query": "x", "city": "深圳"}),
                               ("search", {"query": "x", "target": ID}), ("detail", {"query": "x"}),
                               ("detail", {"target": ID, "city": "深圳"}), ("search", {"query": "--limit"}),
                               ("search", {"query": "货源 13800138000"}), ("store", {"target": ID}),
                               ("download", {"target": ID}), ("whoami", {}), ("sku", {"target": ID}),
                               ("reviews", {"target": ID})):
            with self.subTest(action=action, params=params), self.assertRaises(ValueError):
                wholesale.routes(action, params)
        with self.assertRaises(ValueError):
            wholesale.parse("detail", {"target": ID}, [ITEM], "agent-reach")

    def test_targets_accept_offer_pages_only(self):
        for target in (ID, int(ID), URL, f"http://detail.1688.com/offer/{ID}.html?spm=a2615",
                       f"https://detail.m.1688.com/page/index.html?offerId={ID}&spm=demo"):
            with self.subTest(target=target):
                self.assertEqual(wholesale.item_id(target), ID)
        for target in ("12345x", "", True, f"https://detail.1688.com.example.test/offer/{ID}.html",
                       f"https://detail.1688.com@example.test/offer/{ID}.html",
                       f"https://detail.1688.com:8443/offer/{ID}.html", f"https://demo-shop.1688.com/offer/{ID}.html",
                       f"https://s.1688.com/selloffer/offer_search.htm?keywords={ID}",
                       f"https://detail.1688.com/offer/{ID}.htm", "https://detail.1688.com/offer/abc.html",
                       f"https://detail.m.1688.com/page/index.html?offerId={ID}&offerId={OTHER}",
                       f"https://www.alibaba.com/product-detail/demo_{ID}.html", "https://qr.1688.com/s/demo",
                       f"https://m.tb.cn/h.demo?id={ID}", URL + "\n", f"//detail.1688.com/offer/{ID}.html",
                       f"https://item.taobao.com/item.htm?id={ID}"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                wholesale.routes("detail", {"target": target})

    def test_search_keeps_unit_prices_and_drops_seller_identifiers(self):
        items, missing = self.parse("search", {"query": "示例 收纳盒", "limit": 10}, SEARCH)
        self.assertEqual([i["item_id"] for i in items], [ID, OTHER])
        self.assertEqual(missing, ["results"])
        first, second = items
        self.assertEqual(first, {"item_id": ID, "url": URL, "scope": "card", "title": "示例 收纳盒 加厚款",
                                 "price": "12.5", "moq": 2, "unit": "个", "shop": "示例日用品厂",
                                 "location": "浙江金华", "sales": "已售3000+个"})
        self.assertIsNone(second["price"])
        self.assertEqual(second["shop"], "示例商行 ＊")
        items, missing = self.parse("search", {"query": "示例", "limit": 1}, SEARCH[:1] * 2)
        self.assertEqual((len(items), missing), (1, []))

    def test_detail_reads_offer_tiers_but_not_the_variant_or_freight(self):
        params = {"target": ID}
        items, missing = self.parse("detail", params, [ITEM])
        self.assertEqual(items[0], {"item_id": ID, "url": URL, "scope": "detail", "title": "示例 收纳盒 加厚款",
                                    "price": "12.50", "price_note": "¥12.50-15.80", "moq": 2, "unit": "个",
                                    "tiers": TIERS, "shop": "示例日用品厂", "location": "浙江金华"})
        self.assertEqual(list(items[0]["tiers"]), ["2", "100", "1000"])
        self.assertEqual(missing, ["variant", "shipping", "spec_table"])
        units = [dict(t, quantity_text=t["quantity_text"].replace("个", "件")) for t in ITEM["price_tiers"]]
        for patch, part in (({"moq_text": "5个起批", "moq_value": 5}, "moq"), ({"price_tiers": units}, "unit"),
                            ({"price_text": "示例 收纳盒 已售 3000+个 ¥12.50 2个起批"}, "price")):
            with self.subTest(part=part):
                items, missing = self.parse("detail", params, [dict(ITEM, **patch)])
                self.assertIsNone(items[0].get(part))
                self.assertIn(part, missing)
                self.assertEqual(items[0]["tiers"], TIERS)
        rising = copy.deepcopy(ITEM["price_tiers"])
        rising[2]["price_text"] = "16.00"
        self.assertNotIn("tiers", self.parse("detail", params, [dict(ITEM, price_tiers=rising)])[0][0])
        large = [dict(t) for t in ITEM["price_tiers"]] + [{"quantity_text": "9999999个", "quantity_min": 9999999,
                                                            "price_text": "12.00"}]
        receipt = self.parse("detail", params, [dict(ITEM, price_tiers=large)])[0][0]
        self.assertEqual(compare(batch(order(tiers=receipt["tiers"])))["groups"][0]["offers"][0]["tier"], 100)
        tiny = self.parse("detail", params, [dict(ITEM, price_text="¥0.012-0.015", price_tiers=[
            {"quantity_text": "1000个", "quantity_min": 1000, "price_text": "0.015"}])])[0][0]
        self.assertEqual((tiny["price"], tiny["price_note"], tiny.get("tiers")), (None, "¥0.012-0.015", None))
        for rows in ([dict(ITEM, offer_id=OTHER)], [dict(ITEM, item_url=f"https://detail.1688.com/offer/{OTHER}.html")],
                     [dict(ITEM, item_url="https://login.1688.com/member/signin.htm")], [ITEM, ITEM]):
            self.assertEqual(wholesale.parse("detail", params, copy.deepcopy(rows), "opencli"),
                             ([], list(wholesale.PARTS["detail"])))

    def test_host_material_is_checked_strictly(self):
        guide = (ROOT / "sources/1688/hosts.md").read_text(encoding="utf-8")
        material = json.loads(re.search(r"```json\n(.*?)\n```", guide, re.S)[1])
        items, missing = self.parse("detail", {"target": ID}, material, via="host.browser")
        self.assertEqual(missing, [])
        self.assertEqual((items[0]["moq"], items[0]["unit"], items[0]["tiers"]), (2, "个", TIERS))
        for patch in ({"moq": "2个起批"}, {"moq": 0}, {"moq": True}, {"unit": "2个"}, {"unit": "个/箱"},
                      {"tiers": {"0": "1.00"}}, {"tiers": {"2": "15.80", "100": "16.00"}}, {"tiers": {"2": "abc"}},
                      {"tiers": {"2": "0.012"}}, {"price": "0.012"}, {"title": "示例 旺旺：demo_seller"},
                      {"shipping": "钉钉号 demo_seller 详谈"}, {"specs": {"联系人": "王先生"}},
                      {"shipping": "电话 13800138000"}, {"seller_name": "示例日用品厂"},
                      {"url": f"https://detail.1688.com/offer/{OTHER}.html"}):
            row = dict(material["items"][0], **patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                wholesale.parse("detail", {"target": ID}, {"read": material["read"], "items": [row]}, "manual")
        for data in ({"read": [], "items": material["items"] * 2}, {"empty": True}):
            with self.assertRaises(ValueError):
                wholesale.parse("detail", {"target": ID}, copy.deepcopy(data), "manual")
        cards = {"read": ["results"], "items": [{"item_id": ID, "title": "示例 收纳盒", "price": "12.5",
                                                 "moq": 2, "unit": "个", "shop": "示例日用品厂"}]}
        items, missing = self.parse("search", {"query": "示例"}, cards, via="manual")
        self.assertEqual((items[0]["moq"], missing), (2, []))
        cards["items"].append(dict(cards["items"][0], unit="个/箱"))
        self.assertEqual(self.parse("search", {"query": "示例"}, cards, via="manual"), (items, missing))
        cards["items"][1]["price"] = "0.012"
        with self.assertRaises(ValueError):
            wholesale.parse("search", {"query": "示例"}, cards, "manual")
        self.assertEqual(wholesale.parse("search", {"query": "示例"}, {"empty": True}, "manual"), ([], []))
        for data in ({"read": ["results"], "items": []}, {"read": ["results"], "items": [{"item_id": ID}]}):
            with self.assertRaises(ValueError):
                wholesale.parse("search", {"query": "示例"}, data, "manual")


class WholesaleComparisonTest(Offline):
    def test_receipt_becomes_an_order_total_only_after_the_order_is_verified(self):
        receipt = platforms.normalize("1688", "detail", {"target": URL + "?spm=demo"}, "opencli",
                                      {"ok": True, "data": [ITEM]}, observed_at="2025-06-01T09:00:00+08:00")
        self.assertEqual((receipt["status"], receipt["input"]), ("partial", {"target": URL}))
        platforms.validate_result(copy.deepcopy(receipt))
        draft = evidence.prepare([receipt])
        offer = draft["offers"][0]
        self.assertEqual({k: offer[k] for k in ("unit", "moq", "quantity", "tax", "tiers", "price_verified")},
                         {"unit": "个", "moq": 2, "quantity": None, "tax": None, "tiers": TIERS,
                          "price_verified": False})
        pending = compare(draft)["pending"][0]
        for reason in ("未核实 1688 所选规格", "采购量未定", "税费或开票加价未核实", "具体规格价格未核实",
                       "运费或自提成本未知"):
            self.assertIn(reason, pending["blockers"])
        filled = dict(offer, variant="白色 大号", quantity=100, price="13.50", price_verified=True,
                      shipping="20", tax=0, condition="new", available=True, match=MATCH)
        report = compare(dict(draft, offers=[filled]))
        group = report["groups"][0]
        row = group["offers"][0]
        self.assertEqual((group["basis"], group["quantity"], group["unit"], group["lowest"]),
                         ("批发整单含运费和税费", 100, "个", []))
        self.assertEqual({k: row[k] for k in ("price", "subtotal", "shipping", "tax", "total", "unit_total", "tier")},
                         {"price": "13.50", "subtotal": "1350.00", "shipping": "20.00", "tax": "0.00",
                          "total": "1370.00", "unit_total": "13.70", "tier": 100})
        self.assertTrue(row["key"].endswith(":x100个"))
        self.assertEqual(row["url"], URL)
        self.assertEqual(report["coverage"][0]["missing"], ["variant", "shipping", "spec_table"])
        self.assertIn("不能证明同厂", report["notice"])
        extra = compare(batch(order(discount="50", conditions=["coupon"], conditions_met=True, tax="30")))
        self.assertEqual(extra["groups"][0]["offers"][0]["total"], "1350.00")

    def test_orders_rank_only_against_the_same_order_size_and_unit(self):
        retail = {"source": "taobao", "item_id": "900000000005", "sku_id": "910000000005", "scope": "sku",
                  "title": "示例 收纳盒", "price": "9.90", "price_verified": True, "shipping": 0,
                  "condition": "new", "available": True, "observed_at": "2025-06-01T09:00:00+08:00",
                  "match": MATCH}
        report = compare(batch(
            order(), order(item_id=OTHER, variant="白色", price="13.20", tiers=None), retail,
            order(quantity=1000, price="12.50"), order(item_id="900000000003", unit="件", tiers=None),
            order(item_id="900000000004", unit="箱", moq=1, tiers=None, price="600.00",
                  match=dict(MATCH, units=50))))
        self.assertFalse(report["pending"])
        groups = {(g["basis"], g.get("quantity"), g.get("unit"), g["match"]["units"]): g for g in report["groups"]}
        self.assertEqual(len(groups), 5)
        hundred = groups[("批发整单含运费和税费", 100, "个", 1)]
        self.assertEqual([r["total"] for r in hundred["offers"]], ["1340.00", "1370.00"])
        self.assertEqual(hundred["lowest"], [hundred["offers"][0]["key"]])
        self.assertEqual(groups[("到手价", None, None, 1)]["offers"][0]["total"], "9.90")
        self.assertTrue(all(g["lowest"] == [] for g in groups.values() if g is not hundred))

    def test_missing_or_contradictory_order_terms_stay_pending(self):
        cases = {
            "采购量未定": {"quantity": None},
            "采购量低于起批量，可按起批量另算最低采购支出": {"quantity": 1},
            "起批量未核实": {"moq": None},
            "起批量与阶梯价起点不一致": {"moq": 5},
            "计价单位未核实": {"unit": None},
            "税费或开票加价未核实": {"tax": None},
            "未核实 1688 所选规格": {"variant": None},
            "单价与采购量对应的阶梯价不符": {"price": "12.50"},
            "仅读到搜索卡片": {"scope": "card"},
            "运费或自提成本未知": {"shipping": None},
        }
        for reason, patch in cases.items():
            with self.subTest(reason=reason):
                out = compare(batch(order(**patch)))
                self.assertFalse(out["groups"])
                self.assertIn(reason, out["pending"][0]["blockers"])
                self.assertIsNone(out["pending"][0]["total"])
        # Without a tier table, a verified price at a quantity that meets the MOQ is enough.
        plain = compare(batch(order(tiers=None, quantity=3, price="15.80")))["groups"][0]["offers"][0]
        self.assertEqual((plain["total"], plain["tier"], plain["unit_total"]), ("67.40", None, "22.47"))

    def test_invalid_order_fields_raise(self):
        for patch in ({"quantity": "100"}, {"quantity": 0}, {"quantity": True}, {"quantity": 1.5},
                      {"quantity": 10 ** 7}, {"tiers": {"10000000": "1.00"}}, {"moq": -1}, {"unit": "2个"}, {"unit": "个 "}, {"unit": 1},
                      {"tiers": {}}, {"tiers": []}, {"tiers": {"2": 0}}, {"tiers": {"x": "1"}},
                      {"tiers": {"2": "1.00", "3": "2.00"}}, {"price": "0.012"}, {"tax": -1},
                      {"discount": "1400", "conditions": ["coupon"], "conditions_met": True}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                compare(batch(order(**patch)))
        for field, value in (("quantity", 2), ("moq", 1), ("unit", "件"), ("tiers", {"1": "1"})):
            with self.subTest(field=field), self.assertRaises(ValueError):
                compare(batch(dict(tmall(), **{field: value})))
        row = compare(batch(dict(tmall(), tax="5")))["groups"][0]["offers"][0]
        self.assertEqual((row["tax"], row["total"]), ("5.00", "282.00"))

    def test_plan_keeps_wholesale_a_separate_opt_in(self):
        steps = platforms.plan("1688", "search", {"query": "示例 收纳盒", "limit": 5}, ["opencli"])["steps"]
        self.assertEqual(steps[0]["argv"][:3], ["opencli", "1688", "search"])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = {**os.environ, "HOME": folder.name, "PERSONAL_AGENT_HOME": str(Path(folder.name) / "private"),
               "PYTHONNOUSERSITE": "1", "PYTHONPATH": ""}

        def products(*flags):
            p = subprocess.run([sys.executable, "-B", str(SCRIPTS / "shop.py"), "plan", "--query", "示例 收纳盒",
                                "--have", "opencli", *flags], env=env, cwd=folder.name, text=True,
                               capture_output=True, timeout=10)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)["products"]

        self.assertEqual([r["source"] for r in products()], ["taobao", "pinduoduo"])
        for flags in (("--include-xianyu",), ("--city", "深圳")):
            self.assertEqual([r["source"] for r in products(*flags)], ["taobao", "pinduoduo", "xianyu"])
        both = products("--include-xianyu", "--include-1688")
        self.assertEqual([r["source"] for r in both], ["taobao", "pinduoduo", "xianyu", "1688"])
        if REGISTERED:
            self.assertEqual(both[-1]["steps"][0]["argv"][:3], ["opencli", "1688", "search"])
        self.assertFalse(Path(folder.name, "private").exists())

    def test_history_splits_order_sizes_and_keeps_retail_series(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = Store("bulk", skill="shopping", schema=history.SCHEMA, root=folder.name)
        store.path.parent.mkdir(parents=True)
        store.path.write_text(OLD_LINE + "\n", encoding="utf-8")
        later = "2025-06-02T09:00:00+08:00"
        history.track(store, "r1", compare(batch(order(), tmall())))
        saved = history.track(store, "r2", compare(batch(
            order(price="13.00", tiers={"2": "15.00", "100": "13.00"}, observed_at=later),
            order(quantity=1000, price="12.50", observed_at=later), dict(tmall(), price="289.00", observed_at=later))))
        prices = {row["key"]: row for row in saved["prices"]}
        self.assertEqual(len(prices), 3)
        hundred = next(r for k, r in prices.items() if k.endswith(":x100个"))
        thousand = next(r for k, r in prices.items() if k.endswith(":x1000个"))
        self.assertEqual((hundred["previous"], hundred["total"], hundred["change"]), ("1370.00", "1320.00", "-50.00"))
        self.assertEqual([p["total"] for p in thousand["history"]], ["12520.00"])
        retail = prices["taobao:900000000001:910000000002"]
        self.assertEqual(retail["series"], OLD_SERIES)
        self.assertEqual([p["total"] for p in retail["history"]], ["277.00", "267.00"])
        lines = store.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], OLD_LINE)
        for word in ("示例", "白色", "tiers", "moq", "浙江", "unit_total"):
            self.assertNotIn(word, "\n".join(lines))

    def test_review_and_stock_contradictions_use_identifiers_not_wording(self):
        reviews = [
            {"kind": "negative", "matched": True, "excerpt": "洗后一角缩水", "key": "taobao:900000000001"},
            {"kind": "followup", "matched": True, "excerpt": "半年后起球", "key": "taobao:900000000009"},
            {"kind": "followup", "matched": True, "excerpt": "一年后褪色", "key": "taobao:900000000001:910000000001"},
            {"kind": "other", "matched": False, "excerpt": "别的商品", "key": "pinduoduo:940000000001"},
        ]
        row = compare(batch(dict(tmall(), reviews=reviews)))["groups"][0]["offers"][0]
        conflicts = [r.get("conflict") for r in row["reviews"]]
        self.assertEqual(conflicts, [None, "评价来自其他商品", "评价来自同商品的其他 SKU", None])
        self.assertEqual(row["gaps"], ["2 条标为同规格的评价对不上本规格，未计入", "缺少同规格追评样本"])
        reworded = [dict(r, excerpt=e) for r, e in zip(reviews, ("很好", "质量差", "会缩水吗", "洗过五次从没缩水"))]
        again = compare(batch(dict(tmall(), reviews=reworded)))["groups"][0]["offers"][0]
        self.assertEqual((again["gaps"], [r.get("conflict") for r in again["reviews"]]), (row["gaps"], conflicts))
        plain = compare(batch(tmall()))["groups"][0]["offers"][0]
        self.assertEqual(plain["gaps"], ["缺少同规格追评样本"])
        self.assertFalse(any("conflict" in r for r in plain["reviews"]))
        unpinned = compare(batch(dict(tmall(), sku_id=None, scope="detail")))["pending"][0]
        self.assertEqual(unpinned["reviews"][0]["conflict"], "报价尚未核实具体规格")
        self.assertIn("缺少同规格差评样本", unpinned["gaps"])
        for patch in ({"stock": 0}, {"saleable": False}, {"stock": "无货"}):
            with self.subTest(patch=patch):
                blockers = compare(batch(dict(tmall(), **patch)))["pending"][0]["blockers"]
                self.assertEqual(blockers, ["标为可买，但库存或在售状态显示不可买"])
        self.assertEqual(compare(batch(dict(tmall(), available=False)))["pending"][0]["blockers"], ["不可购买"])
        with self.assertRaises(ValueError):
            compare(batch(dict(tmall(), reviews=[dict(reviews[0], key=900000000001)])))

    @unittest.skipUnless(REGISTERED, "core/platforms.py 尚未登记 1688")
    def test_repository_commands_end_to_end(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = {**os.environ, "HOME": folder.name, "PYTHONPATH": "", "PATH": folder.name}

        def run(*args, data=None):
            p = subprocess.run([sys.executable, "-B", str(ROOT / "agent.py"), *args], input=json.dumps(data),
                               env=env, cwd=folder.name, text=True, capture_output=True, timeout=10)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

        route = run("source", "1688", "route", "--action", "search", "--query", "示例", "--have", "opencli")
        self.assertEqual(run("source", "1688", "check-call", "--action", "search", "--query", "示例",
                             data=route["steps"][0]), {"allowed": True})
        receipt = run("source", "1688", "normalize", "--action", "detail", "--target", ID, "--via", "opencli",
                      data={"ok": True, "data": [ITEM]})
        draft = run("skill", "shopping", "prepare", data=[receipt])
        filled = dict(draft["offers"][0], variant="白色 大号", quantity=100, price="13.50", price_verified=True,
                      shipping="20", tax=0, condition="new", available=True, match=MATCH)
        report = run("skill", "shopping", "compare", data=dict(draft, offers=[filled]))
        self.assertEqual(report["groups"][0]["offers"][0]["total"], "1370.00")
        self.assertNotIn("b2b-", flat([receipt, draft, report]))


if __name__ == "__main__":
    unittest.main()
