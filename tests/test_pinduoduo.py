"""Pinduoduo search prices, one-off host readings and group-buy qualifications."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "skills/shopping/scripts")]
from comparison import compare
from evidence import prepare
from core import platforms
from sources.pinduoduo import adapter
del sys.path[:2]

ID = "940000000001"
URL = "https://mobile.yangkeduo.com/goods.html?goods_id=" + ID
QUERY = {"query": "四件套", "limit": 5}
MATCH = {"model": "示例 A", "size": "200×230cm", "units": 4, "version": "标准"}


class PinduoduoTest(unittest.TestCase):
    def test_route_is_search_only_for_cli(self):
        search = adapter.routes("search", QUERY)
        self.assertEqual(search[0]["argv"], ["opencli", "pinduoduo", "search", "四件套", "--limit", "5", "-f", "json"])
        for action in ("detail", "reviews"):
            target = {"target": URL + "&share_uid=secret"}
            self.assertEqual([r["via"] for r in adapter.routes(action, target)], ["host.browser"])
            self.assertEqual(adapter.routes(action, target)[0]["open"], URL)
            with self.assertRaises(ValueError):
                platforms.execute("pinduoduo", action, target, "opencli")
        for bad in (URL + "&goods_id=123456", URL.replace("com/", "com.example.org/"), "https://p.pinduoduo.com/abc"):
            with self.assertRaises(ValueError):
                adapter.item_id(bad)

    def test_card_price_is_already_yuan_and_may_include_coupon(self):
        raw = [{"goods_id": ID, "title": "印花四件套", "price": "89.90", "group_price": "99.90",
                "price_label": "券后", "url": URL + "&tracking=SECRET"}]
        receipt = platforms.normalize("pinduoduo", "search", QUERY, "opencli", raw)
        self.assertNotIn("SECRET", str(receipt))
        card = prepare([receipt])["offers"][0]
        self.assertEqual(card["group_price"], "99.90")
        self.assertEqual(card["price"], "89.90")
        self.assertEqual(card["conditions"], ["coupon"])
        card.update(match=MATCH, shipping=0, condition="new", price_verified=True,
                    conditions_met=True, variant="四件套", mode="single")
        report = compare({"schema": "shopping-batch/1", "offers": [card]})
        self.assertIsNone(report["pending"][0]["total"])

    def test_group_price_needs_explicit_eligibility_and_separate_identity(self):
        data = {"read": ["price", "mode", "variant", "shipping"],
                "items": [{"price": "257.90", "price_note": "两人拼单，券后", "mode": "group",
                           "shipping": "包邮", "variant": "标准四件套"}]}
        receipt = platforms.normalize("pinduoduo", "detail", {"target": ID}, "manual", data)
        batch = prepare([receipt])
        group = batch["offers"][0]
        self.assertEqual(group["delivery"], "包邮")
        self.assertEqual(group["conditions"], ["group_buy", "coupon"])
        group.update(match=MATCH, price_verified=True, shipping=0, condition="new")
        self.assertIsNone(compare(batch)["pending"][0]["total"])
        group["conditions_met"] = True
        batch["offers"].append(dict(group, price=270, mode="single", price_note="单买", conditions=[]))
        result = compare(batch)["groups"][0]
        self.assertEqual([o["total"] for o in result["offers"]], ["257.90", "270.00"])
        self.assertEqual([o["mode"] for o in result["offers"]], ["group", "single"])
        self.assertEqual(len(set(o["key"] for o in result["offers"])), 2)

    def test_coupon_cannot_be_deducted_twice(self):
        row = {"source": "pinduoduo", "item_id": ID, "scope": "detail", "match": MATCH, "mode": "group",
               "variant": "四件套", "observed_at": "2025-01-02T00:00:00Z", "price": 259,
               "price_note": "券后", "conditions_met": True, "price_verified": True,
               "shipping": 0, "condition": "new", "discount": 20}
        with self.assertRaises(ValueError):
            compare({"schema": "shopping-batch/1", "offers": [row]})

    def test_reviews_are_linked_to_goods_without_promoting_other_variants(self):
        body = {"read": ["reviews"], "items": [{"variant": "枕套", "excerpt": "水洗变形", "date": "2025-01-01"}]}
        result = platforms.normalize("pinduoduo", "reviews", {"target": ID}, "host.browser", body)
        self.assertEqual(result["missing"], ["negative_reviews", "followups"])
        out = prepare([result])
        self.assertEqual(out["samples"][0]["key"], "pinduoduo:" + ID)
        self.assertFalse(out["offers"])


if __name__ == "__main__":
    unittest.main()
