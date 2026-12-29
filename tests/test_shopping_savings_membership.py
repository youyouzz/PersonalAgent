"""Offline membership decisions for already planned, equivalent orders."""

import json
import sys
import unittest

if __package__:
    from .cli_case import ROOT
else:
    from cli_case import ROOT

sys.path[:0] = [str(ROOT), str(ROOT / "skills/shopping/scripts")]
from membership import compare_memberships
del sys.path[:2]


class ShoppingMembershipTest(unittest.TestCase):
    def setUp(self):
        fixture = ROOT / "tests/fixtures/shopping_savings_membership.json"
        self.data = json.loads(fixture.read_text(encoding="utf-8"))
        self.card = self.data["plans"][0]

    def test_only_eligible_uses_count_and_unverified_price_cannot_win(self):
        report = compare_memberships(self.data)
        self.assertEqual(report["baseline_total"], "479.40")
        even, best = report["plans"]
        self.assertEqual((even["break_even_orders"], even["first_saving_orders"]), (4, None))
        self.assertEqual((even["uses"], even["net_saving"]), (4, "0.00"))
        self.assertEqual((best["break_even_orders"], best["first_saving_orders"]), (5, 5))
        self.assertEqual((best["uses"], best["total"], best["net_saving"]), (5, "477.90", "1.50"))
        self.assertEqual(report["recommend"], ["竹卡"])
        self.assertEqual([p["name"] for p in report["pending"]], ["云卡"])

    def test_exact_break_even_is_not_a_reason_to_buy(self):
        card = dict(self.card, limit="unlimited", fee="0.06", price="79.88")
        data = dict(self.data, plans=[card], orders=3)
        report = compare_memberships(data)
        plan = report["plans"][0]
        self.assertEqual((plan["break_even_orders"], plan["first_saving_orders"]), (3, 4))
        self.assertEqual(report["recommend"], [])
        other = dict(card, name="同价卡")
        extra = compare_memberships(dict(data, orders=4, plans=[card, other]))
        self.assertEqual(extra["recommend"], ["棉卡", "同价卡"])
        self.assertEqual(extra["plans"][0]["net_saving"], "0.02")

    def test_optional_minimum_is_net_of_the_fee_and_limited_by_eligible_orders(self):
        close = compare_memberships(dict(self.data, min_saving="1.50"))
        self.assertEqual(close["recommend"], ["竹卡"])
        self.assertEqual(close["plans"][1]["target_orders"], 5)
        short = compare_memberships(dict(self.data, min_saving="1.51"))
        self.assertEqual(short["recommend"], [])
        self.assertIsNone(short["plans"][1]["target_orders"])
        self.assertEqual(short["plans"][1]["first_saving_orders"], 5)
        more = compare_memberships(dict(self.data, plans=[dict(self.card, limit=10)], min_saving=10))
        self.assertEqual(more["plans"][0]["target_orders"], 6)
        self.assertEqual(more["recommend"], ["棉卡"])

    def test_avoid_costlier_member_price_and_account_for_sunk_fee(self):
        costlier = dict(self.card, price="80.01", fee="1.23")
        existing = dict(self.card, name="已有卡", fee=0)
        report = compare_memberships(dict(self.data, plans=[costlier, existing]))
        skip, use = report["plans"]
        self.assertEqual((skip["uses"], skip["per_order_saving"], skip["net_saving"]), (0, "-0.11", "-1.23"))
        self.assertIsNone(skip["break_even_orders"])
        self.assertIsNone(skip["first_saving_orders"])
        self.assertEqual((use["break_even_orders"], use["first_saving_orders"]), (0, 1))
        self.assertEqual(report["recommend"], ["已有卡"])

    def test_unknown_orders_only_give_thresholds_and_zero_orders_still_pay_fee(self):
        unknown = compare_memberships(dict(self.data, orders=None))
        self.assertIsNone(unknown["baseline_total"])
        self.assertEqual(unknown["recommend"], [])
        self.assertEqual(unknown["plans"][1]["first_saving_orders"], 5)
        for key in ("uses", "total", "net_saving"):
            self.assertIsNone(unknown["plans"][1][key])
        empty = compare_memberships(dict(self.data, orders=0))
        self.assertEqual(empty["recommend"], [])
        self.assertEqual(empty["plans"][1]["net_saving"], "-18.50")

    def test_missing_evidence_does_not_imply_free_or_unlimited(self):
        for patch in (dict(baseline=None), dict(baseline_verified=1),
                      *(dict(plans=[dict(self.card, **{k: None})]) for k in ("fee", "price", "limit", "verified"))):
            with self.subTest(patch=patch):
                out = compare_memberships(dict(self.data, **patch))
                self.assertTrue(out["pending"])
                self.assertEqual(out["plans"], [])
                self.assertEqual(out["recommend"], [])
        zero = compare_memberships(dict(self.data, plans=[dict(self.card, limit=0)]))["plans"][0]
        self.assertIsNone(zero["break_even_orders"])
        self.assertEqual(zero["net_saving"], "-20.00")

    def test_reject_ambiguous_inputs(self):
        for patch in (dict(orders=True), dict(orders=-1), dict(plans=[self.card, self.card]),
                      dict(plans=[dict(self.card, limit=False)]), dict(plans=[dict(self.card, fee="1.001")])):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                compare_memberships(dict(self.data, **patch))
