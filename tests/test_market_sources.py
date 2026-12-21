"""Offline checks for the Taobao/Tmall and Xianyu adapters. IDs, shops and text are made up.

Row shapes follow OpenCLI f0a9f7d (clis/taobao, clis/xianyu) and its own tests.
"""

import copy
import json
from pathlib import Path
import re
import socket
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import market
from sources.taobao import adapter as taobao
from sources.xianyu import adapter as xianyu
sys.path.pop(0)

ID = "900000000001"
OTHER = "900000000002"
TARGET = {"target": ID}
ADAPTERS = {"taobao": taobao, "xianyu": xianyu}
SCOPES = {"search": "card", "detail": "detail", "sku": "sku", "reviews": "review"}
KEYS = {"item_id", "url", "scope", "title", "price", "price_note", "estimate", "estimate_note",
        "shop", "sales", "location", "options", "specs", "sku_id", "variant", "stock",
        "saleable", "condition", "status", "shipping", "excerpt", "date"}
URL = {"taobao": r"https://(?:item\.taobao|detail\.tmall)\.com/item\.htm\?id=[0-9]+",
       "xianyu": r"https://www\.goofish\.com/item\?id=[0-9]+"}

TB_DETAIL = [
    {"field": "商品名称", "value": "示例 全棉四件套"}, {"field": "价格", "value": "¥39起"},
    {"field": "预估到手价", "value": "平台加补后 ¥35.5起"}, {"field": "销量", "value": "300+"},
    {"field": "店铺", "value": "示例家纺旗舰店"}, {"field": "发货地", "value": "南通"},
    {"field": "可选规格", "value": "套餐: 单枕套, 四件套 | 尺寸: 1.5m, 1.8m"},
    {"field": "ID", "value": ID}, {"field": "链接", "value": f"https://item.taobao.com/item.htm?id={ID}"},
]
TB_SKUS = [
    {"item_id": ID, "sku_id": "910000000001", "spec": "套餐: 单枕套 / 尺寸: 48x74cm",
     "price": "39", "sub_price": "35.5", "stock": 120, "saleable": True},
    {"item_id": ID, "sku_id": "910000000002", "spec": "套餐: 四件套 / 尺寸: 1.8m",
     "price": "299", "sub_price": None, "stock": 0, "saleable": False},
]
TB_SEARCH = [
    {"rank": 1, "title": "示例 全棉四件套", "price": "¥39.90", "sales": "300+人付款", "shop": "示例家纺旗舰店",
     "location": "江苏南通", "item_id": ID, "url": f"https://item.taobao.com/item.htm?id={ID}"},
    {"rank": 2, "title": "无编号卡片", "price": "¥19", "sales": "", "shop": "", "location": "",
     "item_id": "", "url": ""},
]
TB_REVIEWS = [{"rank": 1, "user": "t**1", "content": "起球比较明显", "date": "2026-11-03", "spec": "颜色分类:灰色;尺寸:1.8m"}]
XY_SEARCH = [
    {"item_id": ID, "rank": 1, "title": "iPad Air 5 64G 自用", "price": "¥2300", "condition": "几乎全新",
     "brand": "Apple/苹果", "location": "深圳", "badge": "卖家信用极好", "want": "12",
     "url": f"https://www.goofish.com/item?id={ID}"},
]
XY_ITEM = [{
    "item_id": ID, "title": "iPad Air 5 64G", "description": "自用一年，无磕碰，配件齐全。可小刀，微信 seller_8888 详聊",
    "price": "¥2300", "original_price": "4399", "want_count": "12", "collect_count": "3",
    "browse_count": "200", "status": "在售", "condition": "几乎全新", "brand": "Apple/苹果",
    "category": "平板电脑", "location": "深圳", "seller_name": "卖家昵称示例", "seller_id": "2200000000001",
    "seller_score": "卖家信用极好", "reply_ratio_24h": "98%", "reply_interval": "1小时",
    "item_url": f"https://www.goofish.com/item?id={ID}",
    "seller_url": "https://www.goofish.com/personal?userId=2200000000001", "image_count": "1",
    "image_urls": ["https://img.alicdn.com/bao/uploaded/i1/x.jpg"],
}]


def flat(value):
    return json.dumps(value, ensure_ascii=False)


class MarketSourceTest(unittest.TestCase):
    def setUp(self):
        guard = mock.patch.object(socket, "socket", side_effect=AssertionError("network access"))
        guard.start()
        self.addCleanup(guard.stop)

    def check_items(self, source, action, items):
        """Every item has a verified ID, a clean canonical URL and only known keys."""
        for item in items:
            self.assertTrue(set(item) <= KEYS, set(item) - KEYS)
            self.assertRegex(item["item_id"], r"^[1-9][0-9]{4,19}$")
            self.assertRegex(item["url"], "^" + URL[source] + "$")
            self.assertEqual(item["scope"], SCOPES[action])
            if item["scope"] != "review":
                self.assertIn("price", item)
            if item.get("price") is not None:
                self.assertRegex(item["price"], r"^[0-9]{1,9}(?:\.[0-9]{1,2})?$")
        text = flat(items)
        for leak in ("alicdn", "personal?", "userId", "seller_", "t**1",
                     "卖家昵称", "2200000000001", "seller_8888", "13800138000", "138-0013-8000"):
            self.assertNotIn(leak, text)

    def parse(self, source, action, params, data, via="opencli"):
        items, missing = ADAPTERS[source].parse(action, params, copy.deepcopy(data), via)
        self.assertIsInstance(items, list)
        self.assertTrue(all(isinstance(m, str) and m.isascii() for m in missing))
        json.dumps(items, allow_nan=False)
        self.check_items(source, action, items)
        return items, missing

    # ── interface and routes ──────────────────────────────────────────────────

    def test_actions_and_route_shapes(self):
        self.assertEqual(taobao.ACTIONS, ("search", "detail", "sku", "reviews", "cart"))
        self.assertEqual(xianyu.ACTIONS, ("search", "detail"))
        for name, module in ADAPTERS.items():
            for action in module.ACTIONS:
                if action == "cart":
                    self.assertEqual(module.routes(action, {}), [
                        {"via": "opencli", "argv": ["opencli", "taobao", "cart", "--limit", "10", "-f", "json"]}])
                    continue
                params = {"query": "示例 四件套"} if action == "search" else TARGET
                steps = module.routes(action, params)
                self.assertEqual([s["via"] for s in steps], ["opencli", "host.browser"])
                self.assertEqual(set(steps[0]), {"via", "argv"})
                self.assertEqual(set(steps[1]), {"via", "open", "instruction"})
                argv = steps[0]["argv"]
                self.assertEqual(argv[:3], ["opencli", name, {"detail": "item"}.get(action, action)
                                            if name != "taobao" else action])
                self.assertEqual(argv[-2:], ["-f", "json"])
                self.assertTrue(steps[1]["open"].startswith("https://"))
                self.assertIn("只读", steps[1]["instruction"])
                for word in ("add-cart", "cart", "login", "chat", "reply", "publish", "download"):
                    self.assertNotIn(word, argv)

    def test_exact_commands_follow_upstream_arguments(self):
        self.assertEqual(taobao.routes("search", {"query": "四件套", "limit": 40})[1]["open"],
                         "https://s.taobao.com/search?q=%E5%9B%9B%E4%BB%B6%E5%A5%97")
        self.assertEqual(taobao.routes("sku", TARGET)[0]["argv"], ["opencli", "taobao", "sku", ID, "-f", "json"])
        self.assertEqual(taobao.routes("reviews", {"target": ID, "limit": 5})[0]["argv"],
                         ["opencli", "taobao", "reviews", ID, "--limit", "5", "-f", "json"])
        self.assertEqual(xianyu.routes("search", {"query": "iPad", "city": "深圳", "limit": 60})[0]["argv"],
                         ["opencli", "xianyu", "search", "iPad", "--limit", "60", "--city", "深圳", "-f", "json"])
        self.assertNotIn("--city", xianyu.routes("search", {"query": "iPad"})[0]["argv"])
        self.assertIn("深圳", xianyu.routes("search", {"query": "iPad", "city": "深圳"})[1]["instruction"])
        self.assertEqual(xianyu.routes("detail", {"target": f"https://www.goofish.com/item?spm=a.b&id={ID}"})[1]["open"],
                         f"https://www.goofish.com/item?id={ID}")

    def test_limit_on_single_item_actions_is_checked_and_unused(self):
        self.assertEqual(taobao.routes("detail", {"target": ID, "limit": 10}), taobao.routes("detail", TARGET))
        self.assertEqual(taobao.routes("sku", {"target": ID, "limit": 10}), taobao.routes("sku", TARGET))
        items, _ = self.parse("taobao", "sku", {"target": ID, "limit": 1}, TB_SKUS)
        self.assertEqual(len(items), 2)
        with self.assertRaises(ValueError):
            taobao.routes("detail", {"target": ID, "limit": 0})

    def test_unsafe_or_inapplicable_parameters_raise(self):
        bad = [
            (taobao, "search", {}), (taobao, "search", {"query": "x", "target": ID}),
            (taobao, "detail", {"query": "x"}), (taobao, "search", {"query": "x", "city": "深圳"}),
            (taobao, "detail", {"target": ID, "city": "深圳"}), (xianyu, "detail", {"target": ID, "city": "深圳"}),
            (xianyu, "search", {"query": "x", "city": "Shenzhen"}), (taobao, "search", {"query": "x", "limit": 41}),
            (taobao, "reviews", {"target": ID, "limit": 21}), (xianyu, "search", {"query": "x", "limit": True}),
            (taobao, "search", {"query": "--help"}), (taobao, "search", {"query": "四件套\n--limit"}),
            (taobao, "search", {"query": "x" * 61}), (taobao, "search", {"query": "联系 13800138000"}),
            (taobao, "search", {"query": f"https://item.taobao.com/item.htm?id={ID}"}), (taobao, "search", {"query": "x", "sort": "price"}),
            (taobao, "add-cart", TARGET), (taobao, "cart", TARGET), (xianyu, "chat", TARGET), (xianyu, "sku", TARGET),
            (taobao, "cart", {"query": "x"}), (taobao, "cart", {"limit": 51}), (taobao, "cart", {"limit": 0}),
            (taobao, "cart", {"city": "深圳"}), (taobao, "cart", {"account": "other"}),
            (taobao, "detail", "not a dict"),
        ]
        for module, action, params in bad:
            with self.subTest(module=module.SOURCE, action=action, params=params):
                with self.assertRaises(ValueError):
                    module.routes(action, params)
        with self.assertRaises(ValueError):
            taobao.parse("detail", TARGET, TB_DETAIL, "agent-reach")

    def test_targets_accept_item_pages_only(self):
        good = {
            taobao: [ID, int(ID), f"https://item.taobao.com/item.htm?spm=a1z10&id={ID}&ali_trackid=x",
                     f"https://detail.tmall.com/item.htm?id={ID}&skuId=910000000001",
                     f"https://detail.m.tmall.com/item.htm?id={ID}", f"https://h5.m.taobao.com/awp/core/detail.htm?id={ID}"],
            xianyu: [ID, f"https://www.goofish.com/item?id={ID}&categoryId=1", f"https://goofish.com/item?id={ID}"],
        }
        for module, targets in good.items():
            for target in targets:
                with self.subTest(source=module.SOURCE, target=target):
                    self.assertEqual(module.item_id(target), ID)
        bad = {
            taobao: ["123", "abc", "١٢٣٤٥٦", True, None,
                     f"https://item.taobao.com@example.test/item.htm?id={ID}",
                     f"https://item.taobao.com:8443/item.htm?id={ID}",
                     f"ftp://item.taobao.com/item.htm?id={ID}", f"//item.taobao.com/item.htm?id={ID}",
                     f"item.taobao.com/item.htm?id={ID}", f"https://item.taobao.com/item.htm?id={ID}\n",
                     f"https://item.taobao.com/item.htm?id={ID}&id={OTHER}", "https://item.taobao.com/item.htm",
                     "https://item.taobao.com/item.htm?id=abc", f"https://detail.tmall.hk/hk/item.htm?id={ID}",
                     "https://m.tb.cn/h.abcdef", f"https://s.click.taobao.com/t?e={ID}",
                     f"https://item.taobao.com.example.test/item.htm?id={ID}",
                     f"https://www.goofish.com/item?id={ID}", f"https://s.taobao.com/search?q={ID}"],
            xianyu: ["https://m.tb.cn/h.abcdef", f"https://www.goofish.com/personal?userId={ID}",
                     f"https://www.goofish.com/search?q={ID}", f"https://item.taobao.com/item.htm?id={ID}",
                     f"https://www.goofish.com.example.test/item?id={ID}"],
        }
        for module, targets in bad.items():
            for target in targets:
                with self.subTest(source=module.SOURCE, target=target):
                    with self.assertRaises(ValueError):
                        module.routes("detail", {"target": target})

    def test_tmall_links_are_recognised_and_kept_canonical(self):
        link = f"https://detail.tmall.com/item.htm?spm=a1&id={ID}&skuId=910000000001&ali_refid=x"
        steps = taobao.routes("detail", {"target": link})
        self.assertEqual(steps[1]["open"], f"https://detail.tmall.com/item.htm?id={ID}")
        self.assertEqual(steps[0]["argv"], ["opencli", "taobao", "detail", ID, "-f", "json"])
        items, _ = self.parse("taobao", "sku", {"target": link}, TB_SKUS)
        self.assertTrue(all(i["url"] == f"https://detail.tmall.com/item.htm?id={ID}" for i in items))
        # A plain ID opened as Taobao but settled on a Tmall page.
        rows = [dict(r, value=f"https://detail.tmall.com/item.htm?id={ID}") if r["field"] == "链接" else r
                for r in TB_DETAIL]
        items, _ = self.parse("taobao", "detail", TARGET, rows)
        self.assertEqual(items[0]["url"], f"https://detail.tmall.com/item.htm?id={ID}")

    # ── OpenCLI rows ──────────────────────────────────────────────────────────

    def test_taobao_rows(self):
        items, missing = self.parse("taobao", "detail", TARGET, TB_DETAIL)
        self.assertEqual(missing, ["spec_table"])
        self.assertEqual(items[0], {
            "item_id": ID, "url": f"https://item.taobao.com/item.htm?id={ID}", "scope": "detail",
            "title": "示例 全棉四件套", "price": "39", "price_note": "起", "estimate": "35.5",
            "estimate_note": "平台加补后 ¥35.5起", "sales": "300+", "shop": "示例家纺旗舰店", "location": "南通",
            "options": "套餐: 单枕套, 四件套 | 尺寸: 1.5m, 1.8m"})

        items, missing = self.parse("taobao", "sku", TARGET, TB_SKUS)
        self.assertEqual(missing, [])
        self.assertEqual([(i["sku_id"], i["price"], i.get("estimate"), i["stock"], i["saleable"]) for i in items],
                         [("910000000001", "39", "35.5", 120, True), ("910000000002", "299", None, 0, False)])
        self.assertEqual(items[1]["variant"], "套餐: 四件套 / 尺寸: 1.8m")

        items, missing = self.parse("taobao", "search", {"query": "四件套"}, TB_SEARCH)
        self.assertEqual([i["item_id"] for i in items], [ID])
        self.assertEqual(missing, ["results"])
        self.assertEqual((items[0]["price"], items[0]["sales"]), ("39.90", "300+人付款"))

        items, missing = self.parse("taobao", "reviews", TARGET, TB_REVIEWS)
        self.assertEqual(missing, ["negative_reviews", "followups"])
        self.assertEqual(items[0]["variant"], "颜色分类:灰色;尺寸:1.8m")
        self.assertEqual(items[0]["date"], "2026-11-03")

    def test_unverified_tmall_price_stays_null(self):
        rows = [r for r in TB_DETAIL if r["field"] not in ("价格", "预估到手价", "链接")]
        rows += [{"field": "价格状态", "value": "天猫页面价格未核实"},
                 {"field": "链接", "value": f"https://detail.tmall.com/item.htm?id={ID}"}]
        items, missing = self.parse("taobao", "detail", TARGET, rows)
        self.assertIsNone(items[0]["price"])
        self.assertNotIn("estimate", items[0])
        self.assertEqual(items[0]["price_note"], "天猫页面价格未核实")
        self.assertEqual(missing, ["price", "spec_table"])
        skus = [dict(r, price=None, sub_price=None) for r in TB_SKUS]
        items, missing = self.parse("taobao", "sku", {"target": f"https://detail.tmall.com/item.htm?id={ID}"}, skus)
        self.assertTrue(all(i["price"] is None for i in items))
        self.assertEqual(missing, ["price"])

    def test_xianyu_rows_drop_seller_and_images(self):
        items, missing = self.parse("xianyu", "search", {"query": "iPad", "city": "深圳"}, XY_SEARCH)
        self.assertEqual(missing, [])
        self.assertEqual(items, [{"item_id": ID, "url": f"https://www.goofish.com/item?id={ID}", "scope": "card",
                                  "title": "iPad Air 5 64G 自用", "price": "2300", "condition": "几乎全新",
                                  "location": "深圳", "specs": {"品牌": "Apple/苹果"}}])
        items, missing = self.parse("xianyu", "detail", TARGET, XY_ITEM)
        self.assertEqual(missing, ["shipping"])
        item = items[0]
        self.assertEqual((item["price"], item["condition"], item["status"]), ("2300", "几乎全新", "在售"))
        self.assertEqual(item["specs"], {"品牌": "Apple/苹果", "分类": "平板电脑"})
        self.assertTrue(item["excerpt"].startswith("自用一年，无磕碰，配件齐全"))
        for key in ("want_count", "original_price", "seller_score", "reply_ratio_24h", "image_count"):
            self.assertNotIn(key, item)

    def test_empty_or_unreadable_output_is_never_a_zero(self):
        for source, module in ADAPTERS.items():
            for action in module.ACTIONS:
                params = module.DESCRIBE["example"][action]
                with self.subTest(source=source, action=action):
                    items, missing = self.parse(source, action, params, [])
                    self.assertEqual(items, [])
                    self.assertEqual(missing, list(module.PARTS[action]))
                    with self.assertRaises(ValueError):
                        module.parse(action, params, {"ok": True, "data": []}, "opencli")
        # Rows that lose their only content are reported, not silently dropped.
        items, missing = self.parse("taobao", "reviews", TARGET, [{"user": "x", "content": "   ", "date": ""}])
        self.assertEqual((items, missing), ([], ["reviews", "review_dates", "negative_reviews", "followups"]))
        items, missing = self.parse("taobao", "reviews", TARGET, TB_REVIEWS + [{"content": None}])
        self.assertIn("reviews", missing)

    def test_cross_domain_and_risk_pages_yield_no_item(self):
        for link in ("https://login.taobao.com/member/login.jhtml", f"https://item.taobao.com/item.htm?id={OTHER}",
                     f"https://item.taobao.com.example.test/item.htm?id={ID}"):
            rows = [dict(r, value=link) if r["field"] == "链接" else r for r in TB_DETAIL]
            self.assertEqual(self.parse("taobao", "detail", TARGET, rows), ([], list(taobao.PARTS["detail"])))
        wrong_id = [dict(r, value=OTHER) if r["field"] == "ID" else r for r in TB_DETAIL]
        self.assertEqual(self.parse("taobao", "detail", TARGET, wrong_id)[0], [])
        for row in (dict(XY_ITEM[0], item_id=OTHER), dict(XY_ITEM[0], item_url=f"https://www.goofish.com/item?id={OTHER}")):
            self.assertEqual(self.parse("xianyu", "detail", TARGET, [row])[0], [])
        # Search rows pointing elsewhere are dropped and the list is reported incomplete.
        ad = dict(TB_SEARCH[0], item_id=OTHER, url="https://ads.example.test/landing")
        items, missing = self.parse("taobao", "search", {"query": "x"}, TB_SEARCH[:1] + [ad])
        self.assertEqual(([i["item_id"] for i in items], missing), ([ID], ["results"]))
        foreign = dict(XY_SEARCH[0], item_id=OTHER)
        self.assertEqual(self.parse("xianyu", "search", {"query": "x"}, [foreign])[1], ["results"])
        stray = dict(TB_SKUS[0], item_id=OTHER)
        self.assertEqual(self.parse("taobao", "sku", TARGET, TB_SKUS + [stray])[1], ["variants"])

    def test_prices_and_dates(self):
        cases = {"¥1,299.00": "1299.00", "￥39": "39", "39.9": "39.9", 39: "39", 39.9: "39.9", "1.2万": "12000",
                 "0": None, "¥0.00": None, "-1.00": None, "": None, "¥": None, "12.345": None, "面议": None,
                 True: None, float("nan"): None, 10 ** 9: None}
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(market.price(raw, strict=False), expected)
        for raw in (0, "0", "", "免费", -3, True, 1.234):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                market.price(raw, strict=True)
        self.assertEqual(market.day("2026-02-28", strict=False), "2026-02-28")
        for raw in ("2026-02-30", "2026年11月03", "1999-01-01", 20260101):
            self.assertIsNone(market.day(raw, strict=False))

    # ── host material ─────────────────────────────────────────────────────────

    def test_browser_material(self):
        detail = {"read": ["title", "price", "shop", "spec_table"], "items": [{
            "url": f"https://item.taobao.com/item.htm?id={ID}&spm=x", "title": "示例 纯棉四件套", "price": "299.00",
            "estimate": 259, "estimate_note": "券后，需会员", "shop": "示例旗舰店",
            "specs": {"材质": "100%棉", "纱支": "60支", "尺寸": "200x230cm"}}]}
        items, missing = self.parse("taobao", "detail", TARGET, detail, via="host.browser")
        self.assertEqual(missing, [])
        self.assertEqual(items[0]["url"], f"https://item.taobao.com/item.htm?id={ID}")
        self.assertEqual((items[0]["estimate"], items[0]["estimate_note"]), ("259", "券后，需会员"))
        partial = {"read": ["title"], "items": [{"title": "示例", "price": None}]}
        self.assertEqual(self.parse("taobao", "detail", TARGET, partial, via="manual")[1], ["price", "shop", "spec_table"])

        reviews = {"read": ["reviews", "negative_reviews"], "items": [
            {"excerpt": "洗后缩水约两厘米", "date": "2026-12-01", "variant": "1.8m 灰色"},
            {"excerpt": "起球明显", "date": None}]}
        items, missing = self.parse("taobao", "reviews", {"target": f"https://detail.tmall.com/item.htm?id={ID}"},
                                    reviews, via="host.browser")
        self.assertEqual(missing, ["review_dates", "followups"])
        reviews["read"].append("followups")
        self.assertEqual(self.parse("taobao", "reviews", TARGET, reviews, via="manual")[1], ["review_dates"])
        self.assertTrue(items[0]["url"].startswith("https://detail.tmall.com/"))

        cards = {"read": ["results"], "items": [
            {"item_id": ID, "title": "iPad Air 5", "price": 2300, "location": "深圳"},
            {"url": f"https://www.goofish.com/item?id={OTHER}&spm=x", "title": "iPad Air 4", "price": None},
            {"item_id": ID, "title": "重复卡片", "price": 1}]}
        items, missing = self.parse("xianyu", "search", {"query": "iPad", "limit": 5}, cards, via="host.browser")
        self.assertEqual(([i["item_id"] for i in items], missing), ([ID, OTHER], []))
        self.assertEqual(self.parse("xianyu", "search", {"query": "iPad"}, {"empty": True}, via="host.browser"), ([], []))
        sku = {"read": ["variants"], "items": [{"sku_id": "910000000001", "variant": "单枕套", "price": "39", "stock": 5}]}
        self.assertEqual(self.parse("taobao", "sku", TARGET, sku, via="host.browser")[1], [])

    def test_browser_material_is_checked_not_rewritten(self):
        bad = [
            ("taobao", "detail", {"read": ["title"], "items": [{"item_id": OTHER, "title": "别的商品"}]}),
            ("taobao", "detail", {"read": [], "items": [{"url": f"https://item.taobao.com.example.test/item.htm?id={ID}"}]}),
            ("taobao", "detail", {"read": [], "items": [{"item_id": ID, "url": f"https://item.taobao.com/item.htm?id={OTHER}"}]}),
            ("taobao", "detail", {"read": [], "items": [{"title": "a"}, {"title": "b"}]}),
            ("taobao", "detail", {"empty": True}),
            ("taobao", "detail", {"read": ["material"], "items": []}),
            ("taobao", "detail", {"read": ["title"], "items": [{"title": "示例", "seller_name": "x"}]}),
            ("taobao", "detail", {"read": ["title"], "items": [{"title": "示例", "images": ["https://x"]}]}),
            ("taobao", "detail", {"read": ["price"], "items": [{"price": 0}]}),
            ("taobao", "detail", {"read": ["title"], "items": [{"title": "示例", "scope": "card"}]}),
            ("taobao", "search", {"read": ["results"], "items": []}),
            ("taobao", "search", {"empty": True, "items": []}),
            ("taobao", "search", {"read": ["results"], "items": [{"title": "无编号"}]}),
            ("taobao", "search", [{"item_id": ID, "title": "不是对象"}]),
            ("taobao", "reviews", {"read": ["reviews"], "items": [{"excerpt": "联系我 13800138000"}]}),
            ("taobao", "reviews", {"read": ["reviews"], "items": [{"excerpt": "订单号 123456789012345678 有问题"}]}),
            ("taobao", "reviews", {"read": ["reviews"], "items": [{"excerpt": "见 https://example.test/a"}]}),
            ("taobao", "reviews", {"read": ["reviews"], "items": [{"excerpt": "x" * 151}]}),
            ("taobao", "reviews", {"read": ["reviews"], "items": [{"excerpt": "好\u202e评"}]}),
            ("taobao", "reviews", {"read": ["reviews"], "items": [{"excerpt": "不错", "date": "昨天"}]}),
            ("taobao", "sku", {"read": ["variants"], "items": [{"variant": "无规格编号", "price": 1}]}),
            ("taobao", "detail", {"read": [], "items": [{"url": f"https://www.goofish.com/item?id={ID}"}]}),
            ("xianyu", "detail", {"read": [], "items": [{"excerpt": "加微信 abc_12345"}]}),
            ("xianyu", "detail", {"read": [], "items": [{"title": "示例", "want_count": "12"}]}),
        ]
        for source, action, data in bad:
            params = {"query": "x"} if action == "search" else TARGET
            with self.subTest(source=source, action=action, data=data):
                with self.assertRaises(ValueError):
                    ADAPTERS[source].parse(action, params, data, "host.browser")

    def test_guide_examples_parse(self):
        """The material and commands shown in each hosts.md stay valid."""
        expected = {"taobao": ("sku", []), "xianyu": ("detail", [])}
        for source, (action, missing) in expected.items():
            guide = (ROOT / "sources" / source / "hosts.md").read_text(encoding="utf-8")
            blocks = re.findall(r"```json\n(.*?)```", guide, re.S)
            self.assertEqual(len(blocks), 1, source)
            data = json.loads(blocks[0])
            ident = next(row.get("item_id") or ADAPTERS[source].item_id(row["url"]) for row in data["items"])
            items, got = self.parse(source, action, {"target": ident}, data, via="host.browser")
            self.assertEqual(got, missing, source)
            if source == "taobao":
                self.assertTrue(all(i["url"].startswith("https://detail.tmall.com/") for i in items))
            for command in re.findall(r"^python3 -B agent\.py source (\w+) (?:route|normalize) (.+?)(?: <|$)",
                                      guide, re.M):
                self.assertEqual(command[0], source)
                args = re.findall(r"--(\w+) (?:'([^']*)'|(\S+))", command[1])
                params = {k: a or b for k, a, b in args if k in ("query", "target", "city")}
                action_name = next(a or b for k, a, b in args if k == "action")
                self.assertTrue(ADAPTERS[source].routes(action_name, params))

    def test_opencli_text_is_masked_and_clipped(self):
        rows = [{"content": "做工好 138-0013-8000 联系QQ 12345678 邮箱 a.b@example.test @某某 www.example.test/x 订单号123456789012 "
                            "官网shop.example.com买更便宜 " + "长" * 200, "date": "2026-12-01", "user": "x"}]
        items, _ = self.parse("taobao", "reviews", TARGET, rows)
        excerpt = items[0]["excerpt"]
        self.assertLessEqual(len(excerpt), 150)
        for leak in ("12345678", "example", "@", "123456789012"):
            self.assertNotIn(leak, excerpt)
        with self.assertRaises(ValueError):
            taobao.parse("reviews", TARGET, {"read": [], "items": [{"excerpt": "官网shop.example.com买更便宜"}]}, "manual")
        # Model numbers in titles and specs stay readable.
        row = dict(TB_SEARCH[0], title="Intel i7-13700K 处理器 <盒装>", price="¥2,599")
        item = self.parse("taobao", "search", {"query": "x"}, [row])[0][0]
        self.assertEqual(item["title"], "Intel i7-13700K 处理器 ＜盒装＞")


if __name__ == "__main__":
    unittest.main()
