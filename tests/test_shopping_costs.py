"""Public examples and synthetic changes only, no access to personal notes or accounts."""
from datetime import date
import json
import sys
import unittest
from unittest.mock import patch

if __package__:
    from .cli_case import ROOT, CliTestCase
else:
    from cli_case import ROOT, CliTestCase

sys.path[:0] = [str(ROOT), str(ROOT / "skills/shopping/scripts")]
import costs
from lifecycle import compare
del sys.path[:2]


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        offline = patch("socket.socket", side_effect=AssertionError("network"))
        offline.start()
        self.addCleanup(offline.stop)
        self.cases = costs.catalog()

    def run_case(self, name, *edits, months=36):
        case = self.cases[name]
        case["months"] = months
        costs.override(case, edits)
        return compare(case)

    def test_sources_and_all_sensitivity_examples_replay(self):
        self.assertTrue({"air", "brush", "clothes", "glasses", "phone", "telecom", "appliance", "rent"}
                        <= self.cases.keys())
        for name, case in self.cases.items():
            with self.subTest(name=name):
                self.assertTrue(all(case[k] for k in ("need", "check", "assumptions", "region", "evidence")))
                observed = date.fromisoformat(case["observed"])
                urls = set()
                for e in case["evidence"]:
                    if e["published"]:
                        self.assertLessEqual(date.fromisoformat(e["published"]), observed)
                    self.assertTrue(e["url"].startswith("https://") and e["level"] and e["fact"] and e["source"])
                    self.assertNotIn(e["url"], urls)
                    urls.add(e["url"])
                data = costs.report(case)
                self.assertEqual(data["months"], 36)
                self.assertGreaterEqual(len(data["variants"]), 2)
                self.assertTrue(costs.readable(data))
                self.assertIsNotNone(data["results"][data["baseline"]]["total"])

    def test_brush_pack_boundary_and_already_owned(self):
        for months, used, packs, spare in ((1, 1, 0, 1), (6, 2, 0, 0), (7, 3, 1, 7),
                                            (30, 10, 1, 0), (31, 11, 2, 7), (36, 12, 2, 6)):
            row = self.run_case("brush", months=months)["results"]["i2"]
            self.assertEqual(tuple(row["detail"][k] for k in ("used", "packs", "spare")), (used, packs, spare))
        data = self.run_case("brush")
        self.assertEqual(data["cheaper_in_scenario"], ["wave"])
        self.assertEqual(data["results"]["wave"]["saved"], "130.00")
        self.assertEqual(data["results"]["kit"]["threshold"]["max_to_save"], "508.89")
        self.assertIsNone(data["results"]["kit"]["saved"])
        self.assertEqual(self.run_case("brush", "wave.price=0", "wave.included=0")["results"]["wave"]["total"], "159.80")

    def test_brush_shipping_orders_no_inapplicable_costs(self):
        r = self.run_case("brush", "common.postage=5", "i2.packs_per_order=2")["results"]
        self.assertEqual((r["i2"]["total"], r["wave"]["total"]), ("593.80", "468.80"))
        r = self.run_case("brush", "common.interval=null", "common.pack=null", "common.pack_price=null",
                          "common.postage=null", months=6)["results"]["i2"]
        self.assertEqual(r["total"], "429.00")

    def test_air_power_short_replacement_life_and_included_filter(self):
        main = self.run_case("air")
        self.assertFalse(main["cheaper_in_scenario"])
        self.assertEqual(main["results"]["official"]["detail"]["kWh"], "126.144")
        self.assertEqual(main["results"]["official"]["items"]["电费"], "83.61")
        r = self.run_case("air", "compatible.interval=3", "compatible.eligible=true")["results"]["compatible"]
        self.assertEqual((r["saved"], r["threshold"]["max_to_save"]), ("-174.00", "74.49"))
        r = self.run_case("air", "common.included=1")["results"]
        self.assertEqual((r["official"]["detail"]["packs"], r["compatible"]["detail"]["packs"]), (5, 10))
        self.assertEqual(r["compatible"]["saved"], "-145.00")

    def test_clothes_identical_wears_and_actual_replacement(self):
        r = self.run_case("clothes")["results"]
        self.assertEqual((r["club"]["saved"], r["club"]["detail"]["per_wear"]), ("280.00", "4.62"))
        r = self.run_case("clothes", "club.durability=107", "club.exchange=8")["results"]
        self.assertEqual((r["club"]["detail"]["units"], r["club"]["saved"]), (2, "-227.00"))
        with self.assertRaises(ValueError):
            self.run_case("clothes", "club.wears_month=1")

    def test_glasses_threshold_and_missing_cost(self):
        r = self.run_case("glasses")["results"]
        self.assertEqual(r["reuse"]["saved"], "99.00")
        self.assertEqual(r["split"]["threshold"]["max_to_save"], "52.99")
        r = self.run_case("glasses", "reuse.redo=99", "split.fitting=null")["results"]
        self.assertEqual(r["reuse"]["saved"], "0.00")
        self.assertIsNone(r["split"]["total"])
        self.assertIsNone(r["split"]["threshold"]["max_to_save"])

    def test_phone_full_and_partial_lifetimes(self):
        r = self.run_case("phone")["results"]
        self.assertEqual((r["new"]["total"], r["used"]["outlay"], r["used"]["credit"]), ("3799.00", "9018.00", "3200.00"))
        r = self.run_case("phone", months=60)["results"]
        self.assertEqual((r["new"]["total"], r["used"]["total"], r["used"]["max_each_delivered"]),
                         ("5399.00", "9127.00", "2457.33"))
        self.assertEqual((r["used"]["detail"]["full_cycles"], r["used"]["detail"]["partial_months"]), (2, 12))
        r = self.run_case("phone", months=120)["results"]
        self.assertEqual((r["new"]["detail"]["units"], r["used"]["detail"]["units"]), (2, 5))
        self.assertEqual(r["used"]["credit"], "6000.00")

    def test_phone_missing_partial_credit_not_free(self):
        r = self.run_case("phone", months=37)["results"]
        self.assertIn("resale_37", r["new"]["pending"])
        self.assertIsNone(r["used"]["saved"])
        r = self.run_case("phone", "new.resale_37=1400", "used.resale_13=1800", months=37)["results"]
        self.assertEqual((r["new"]["total"], r["used"]["total"]), ("4599.00", "6018.00"))

    def test_telecom_prepaid_years_and_exit(self):
        r = self.run_case("telecom")["results"]["split"]
        self.assertEqual((r["saved"], r["threshold"]["max_to_save"]), ("660.00", "47.33"))
        r = self.run_case("telecom", months=12)["results"]
        self.assertIsNone(r["bundle"]["total"])
        self.assertIsNone(r["split"]["saved"])
        self.assertEqual(r["split"]["total"], "1448.00")
        r = self.run_case("telecom", "bundle.exit=300", months=13)["results"]
        self.assertEqual((r["bundle"]["total"], r["split"]["total"]), ("2107.00", "2577.00"))
        r = self.run_case("telecom", "bundle.term=12", "bundle.renew=169", months=36)["results"]
        self.assertEqual(r["bundle"]["total"], "5724.00")

    def test_usage_and_pending_baseline(self):
        r = self.run_case("telecom", "common.use_gb=50")["results"]["split"]
        self.assertIsNone(r["saved"])
        self.assertEqual(r["threshold"], {"field": "gb_price", "max_to_save": "0.61"})
        r = self.run_case("telecom", "split.gb_price=3")["results"]["split"]
        self.assertEqual(r["saved"], "-2580.00")
        r = self.run_case("telecom", "common.min_mbps=800")["results"]["split"]
        self.assertIn("带宽", r["pending"])
        self.assertFalse(self.run_case("telecom", "bundle.eligible=null")["cheaper_in_scenario"])

    def test_one_cent_can_reverse_the_contract_choice(self):
        for price, expected in (("47.33", "0.12"), ("47.34", "-0.24")):
            r = self.run_case("telecom", "split.mobile=" + price)["results"]["split"]
            self.assertEqual(r["saved"], expected)

    def test_excluded_product_stays_out_of_scenarios(self):
        case = self.cases["clothes"]
        case["plans"]["hm"]["eligible"] = False
        for variant in costs.report(case)["variants"]:
            self.assertIsNone(variant["results"]["hm"]["total"])
            self.assertNotIn("hm", variant["cheaper_in_scenario"])

    def test_repair_outlives_or_fails_before_horizon(self):
        r = self.run_case("appliance")["results"]["repair"]
        self.assertEqual((r["saved"], r["threshold"]["max_to_save"]), ("73.85", "753.84"))
        r = self.run_case("appliance", "repair.life=12")["results"]["repair"]
        self.assertEqual((r["total"], r["detail"]["kWh"]), ("2062.84", "730.000"))
        r = self.run_case("appliance", "repair.life=36", "repair.parts=null")["results"]["repair"]
        self.assertIsNone(r["total"])
        self.assertEqual(r["threshold"]["max_to_save"], "473.84")
        r = self.run_case("appliance", "repair.shipping=null")["results"]["repair"]
        self.assertNotIn("threshold", r)

    def test_rent_money_and_time_are_separate(self):
        r = self.run_case("rent")["results"]["far"]
        self.assertEqual(r["saved"], "7416.00")
        self.assertEqual(r["commute"], {"min_rent_drop":"94.01", "min_drop_with_time":"328.67",
                                       "extra_hours":"211.20", "saved_with_time":"-1032.00"})
        r = self.run_case("rent", "common.hour_value=null", "far.penalty=1200", months=12)["results"]["far"]
        self.assertEqual((r["saved"], r["commute"]["min_rent_drop"]), ("72.00", "294.01"))
        self.assertNotIn("saved_with_time", r["commute"])
        r = self.run_case("rent", "far.rent=null", "near.rent=null", "far.minutes=null", months=12)["results"]["far"]
        self.assertIsNone(r["total"])
        self.assertEqual(r["commute"], {"min_rent_drop": "294.01"})

    def test_bad_inputs_blocked(self):
        for name, change in (("brush","months=0"), ("brush","common.interval=0"), ("clothes","club.price=0.001"),
                             ("rent","common.days=32"), ("air","common.hours=25"), ("air","common.hours=true"),
                             ("phone","used.life=0"), ("glasses","reuse.lense=1"), ("phone","new.price=-20")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                case = costs.catalog()[name]
                costs.override(case, [change])
                compare(case)

    def test_natural_language_selects_one_case(self):
        for q, name, months in (("我准备买这款电动牙刷，未来三年一共多少", "brush", 36),
                                ("手机卡和宽带用十二个月", "telecom", 12), ("租房一年半", "rent", 18),
                                ("手机换新用五年", "phone", 60), ("衣服穿半年", "clothes", 6),
                                ("新机五年和二手旗舰两年", "phone", None),
                                ("未来四年，新机五年和二手旗舰两年", "phone", 48)):
            self.assertIs(costs.lookup(self.cases, q), self.cases[name])
            self.assertEqual(costs.period(q), months)
        with self.assertRaises(ValueError):
            costs.period("租房1.5年")
        with self.assertRaises(ValueError):
            costs.lookup(self.cases, "眼镜和衣服")


class CostCliTest(CliTestCase):
    def cli(self, *args, raw="", expected=0):
        return self.command_json(ROOT / "agent.py", "skill", "shopping", "cost", *args, stdin=raw, expected=expected)

    def test_show_change_replay_and_no_writes(self):
        self.assertIn("rent", self.cli("--json"))
        data = self.cli("我想租房两年", "--set", "common.days=12", "--show")
        self.assertEqual(data["months"], 24)
        self.assertEqual(data["common"]["days"], 12)
        out = self.cli("-", "--json", raw=json.dumps(data))
        self.assertEqual(out["input"], data)
        self.assertEqual(out["results"]["far"]["commute"]["min_rent_drop"], "99.01")
        self.assertFalse(self.home.exists())

    def test_single_order_is_all_in_only_once(self):
        data = json.loads((ROOT / "tests/fixtures/shopping_savings_shirt.json").read_text(encoding="utf-8"))
        self.cli("clothes", "--quote", "club=拼多多单买", "--json", raw=json.dumps(data), expected=2)
        for row in data["offers"]:
            row["match"]["model"] = "FN3885-010"
        for offer, amount in (("拼多多单买", "83.00"), ("天猫新开会员", "91.00"), ("天猫满减", "95.00")):
            out = self.cli("clothes", "--set", "club.shipping=8", "--quote", "club=" + offer, "--json",
                           raw=json.dumps(data))
            self.assertEqual(out["results"]["club"]["total"], amount)
            self.assertEqual(out["input"]["quotes"]["club"]["spend"], amount)
        self.cli("clothes", "--quote", "club=拼多多拼单", "--json", raw=json.dumps(data), expected=2)
        self.assertFalse(self.home.exists())
