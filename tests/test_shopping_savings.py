"""Offline checks for the full purchase, not a displayed unit price."""

import copy
import json
import sys
import unittest
from unittest.mock import patch

if __package__:
    from .cli_case import ROOT, CliTestCase
else:
    from cli_case import ROOT, CliTestCase

SCRIPTS = ROOT / "skills/shopping/scripts"
sys.path[:0] = [str(ROOT), str(SCRIPTS)]
from savings import compare_spending
del sys.path[:2]


def fixture(name):
    return json.loads((ROOT / f"tests/fixtures/shopping_savings_{name}.json").read_text(encoding="utf-8"))


class SavingsCliTest(CliTestCase):
    def replay(self, name):
        result = self.command_json(SCRIPTS / "savings.py", stdin=json.dumps(fixture(name)))
        self.assertFalse(self.home.exists())
        return result

    def test_shirt_order_discounts_and_exchange_can_reverse_savings(self):
        result = self.replay("shirt")
        self.assertEqual(result["switch_to"], ["拼多多单买"])
        self.assertEqual(result["baseline_spend"], "89.00")
        best, original, member, coupon = result["same"]
        self.assertEqual([r["spend"] for r in result["same"]], ["83.00", "89.00", "91.00", "95.00"])
        self.assertEqual((best["saved"], best["after_exchange"], original["after_exchange"]),
                         ("6.00", "91.00", "89.00"))
        self.assertEqual((coupon["filler"], coupon["extra_cost"], member["extra_cost"]), ("16.00", "6.00", "2.00"))
        bulk, used, group = result["surplus"][0], result["resale"][0], result["pending"][0]
        self.assertEqual((bulk["extra_units"], bulk["spend"], bulk["moq"]), (1, "71.00", 2))
        self.assertEqual((used["listing"], used["spend"], used["exchange"]), (True, "56.00", "none"))
        self.assertEqual((group["mode"], group["spend"]), ("group", None))
        for row in (bulk, used, group):
            self.assertNotIn("saved", row)

    def test_two_layers_only_a_functional_substitute_is_cheaper(self):
        result = self.replay("layers")
        self.assertEqual((result["switch_to"], result["baseline_spend"]), ([], "202.00"))
        self.assertEqual([r["id"] for r in result["same"]], ["原选两件"])
        alt, = result["alternatives"]
        self.assertEqual((alt["goods"], alt["spend"], alt["saved"], alt["after_exchange"]),
                         ("136.00", "144.00", "58.00", "156.00"))
        self.assertIn("克重", alt["alternative"])
        self.assertEqual({r["id"] for r in result["pending"]}, {"同图不同面料", "不支持换码"})

    def test_membership_cli_and_malformed_input_do_not_persist(self):
        report = self.replay("membership")
        self.assertEqual(report["recommend"], ["竹卡"])
        for raw in ("null", "{}", "[]", '{"schema":"shopping-batch/1","offers":[{}],"savings":{}}'):
            self.command_json(SCRIPTS / "savings.py", stdin=raw, expected=2)
        self.assertFalse(self.home.exists())


class SavingsTest(unittest.TestCase):
    def setUp(self):
        guard = patch("socket.socket", side_effect=AssertionError("offline only"))
        guard.start()
        self.addCleanup(guard.stop)
        self.data = fixture("shirt")
        self.original, self.coupon, self.single, self.group, self.member, self.bulk, self.used = self.data["offers"]

    def compare(self, *others, **options):
        return compare_spending(dict(self.data, offers=[self.original, *others],
                                     savings=dict(self.data["savings"], **options)))

    def pending(self, other):
        result = self.compare(other)
        self.assertEqual(result["switch_to"], [])
        row, = result["pending"]
        self.assertTrue(row["blockers"])
        self.assertIsNone(row["spend"])

    def test_no_estimates_or_uncertain_conditions(self):
        for edit in (dict(available=None), dict(stock=0), dict(price_verified=False), dict(tax=None),
                     dict(shipping=None), dict(scope="card"), dict(conditions_met=False), dict(observed_at=None),
                     dict(price_note="会员专享价"), dict(price_note="新人价"), dict(price_note="定金"),
                     dict(price_note="起"), dict(price_note="预估到手价"), dict(buy={"id": "未确认"}),
                     dict(conditions=["trade_in"], conditions_met=True)):
            with self.subTest(edit=edit):
                self.pending(dict(self.single, **edit))
        self.pending(dict(self.used, condition_note="未知"))
        self.pending(dict(self.member, buy={"id": "开卡费未知", "verified": True}))
        self.pending(dict(self.group, buy=dict(self.group["buy"], verified=True)))
        ok = dict(self.group, conditions_met=True, buy=dict(self.group["buy"], verified=True))
        self.assertEqual(self.compare(ok)["switch_to"], ["拼多多拼单"])

    def test_coupon_only_counts_eligible_goods_and_is_never_applied_twice(self):
        for extra in ({"coupon_min": None}, {"filler": None}, {"filler": 10}):
            with self.subTest(extra=extra):
                self.pending(dict(self.coupon, shipping=8, buy=dict(self.coupon["buy"], **extra)))
        prepaid = dict(self.coupon, price=79, discount=0, price_note="券后")
        self.pending(prepaid)
        one = dict(prepaid, buy=dict(prepaid["buy"], coupon_min=0, filler=0))
        self.assertEqual(self.compare(one)["same"][0]["spend"], "79.00")
        with self.assertRaises(ValueError):
            self.compare(dict(one, discount=10))
        self.pending(dict(one, discount=10, conditions=["coupon", "member"],
                          buy=dict(one["buy"], member_fee=0)))

    def test_hard_constraints_and_distinct_packages_do_not_merge(self):
        for key, value in (("model", "虚构云页 Y18 衬衫"), ("size", "L"), ("version", "旧版")):
            self.pending(dict(self.single, match=dict(self.single["match"], **{key: value})))
        self.pending(dict(self.single, material=None))
        self.pending(dict(self.single, material={"via": "label", "value": "棉80%"}))
        self.pending(dict(self.single, buy=dict(self.single["buy"], alternative="待核")))
        self.original["material"]["value"] = self.single["material"]["value"] = "待核"
        self.assertEqual(len(self.compare(self.single)["pending"]), 2)
        data = fixture("layers")
        other = data["offers"][3]
        other["buy"].update(exchange=0, packs=1)
        other["match"]["units"] = 2
        self.assertFalse(compare_spending(data)["switch_to"])

    def test_quantities_and_existing_wholesale_checks(self):
        self.pending(dict(self.bulk, quantity=1))
        self.pending(dict(self.bulk, price=28))
        self.pending(dict(self.bulk, tax=None))
        self.original["buy"]["packs"] = 2
        result = self.compare(self.single, self.bulk, need=2)
        self.assertEqual(result["baseline_spend"], "178.00")
        self.assertEqual(result["wholesale"][0]["spend"], "71.00")
        self.assertEqual(result["pending"][0]["id"], "拼多多单买")
        self.assertEqual(result["switch_to"], [])
        self.single.update(stock="1")
        self.single["buy"]["packs"] = 2
        self.assertEqual(len(self.compare(self.single, need=2)["pending"]), 1)

    def test_no_synthetic_baseline_or_discount_from_a_single_quote(self):
        self.assertEqual(self.compare()["switch_to"], [])
        self.original.update(available=False)
        result = self.compare(self.single)
        self.assertIsNone(result["baseline_spend"])
        self.assertIsNone(result["same"][0]["saved"])
        self.assertIsNone(result["same"][0]["meets_min"])
        self.assertEqual(result["switch_to"], [])
        with self.assertRaises(ValueError):
            self.compare(baseline="不存在的划线价")

    def test_threshold_ties_and_receipts(self):
        self.data["coverage"] = [{"source": "taobao", "missing": ["reviews"], "stop_reason": "unknown"}]
        second = dict(self.member, buy=dict(self.member["buy"], member_fee=14))
        result = self.compare(second, self.single)
        self.assertEqual(result["coverage"], self.data["coverage"])
        self.assertEqual(set(result["switch_to"]), {"天猫新开会员", "拼多多单买"})
        self.assertEqual(self.compare(self.single, min_saving="6.01")["switch_to"], [])
        self.assertEqual(self.compare(dict(self.single, price=85), min_saving=0)["switch_to"], [])
        unchanged = copy.deepcopy(self.data)
        compare_spending(self.data)
        self.assertEqual(self.data, unchanged)

    def test_reject_duplicate_conflicting_or_invalid_options(self):
        with self.assertRaises(ValueError):
            self.compare(self.single, dict(self.single, price=2))
        for options in ({"need": True}, {"need": 0}, {"require_exchange": 1}, {"min_saving": -1},
                        {"min_saving": None}, {"min_savings": 3}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.compare(self.single, **options)
        for edit in ({"packs": 0}, {"id": "天猫单买"}, {"exchange": 0.1}, {"fees": 100}):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.compare(dict(self.single, buy=dict(self.single["buy"], **edit)))
