"""Offline tests for shopping decisions, minimal history and the local CLI."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/shopping/scripts"
sys.path[:0] = [str(ROOT), str(SCRIPTS)]
from comparison import compare
from evidence import prepare
del sys.path[:2]


def fixture(name="shopping"):
    return json.loads((ROOT / f"tests/fixtures/{name}.json").read_text(encoding="utf-8"))


def batch(*rows):
    return {"schema": "shopping-batch/1", "offers": list(rows)}


class ShoppingDecisionTest(unittest.TestCase):
    def setUp(self):
        self.pillow, self.tmall, self.single, self.used, self.group_buy = fixture()["offers"]

    def test_same_item_different_skus_lowest_and_delivery(self):
        out = compare(fixture())
        self.assertEqual(len(out["groups"]), 2)
        group = next(g for g in out["groups"] if g["match"]["units"] == 4)
        self.assertEqual([r["total"] for r in group["offers"]], ["277.00", "280.50"])
        self.assertEqual(group["lowest"], ["taobao:900000000001:910000000002"])
        self.assertIn("detail.tmall.com", group["offers"][0]["url"])
        self.assertTrue(all(r["total"] is None for r in out["pending"]))
        pending = {r["key"].split(":")[0]: r["blockers"] for r in out["pending"]}
        self.assertIn("运费或自提成本未知", pending["xianyu"])
        self.assertIn("价格或优惠条件未确认", pending["pinduoduo"])
        eligible = compare(batch(self.tmall, self.single, dict(self.group_buy, conditions_met=True)))
        ranked = eligible["groups"][0]["offers"]
        self.assertEqual([r["total"] for r in ranked], ["257.90", "277.00", "280.50"])
        self.assertEqual(ranked[0]["key"].rsplit(":", 1)[0], ranked[2]["key"].rsplit(":", 1)[0])
        self.assertTrue(ranked[0]["key"].endswith(":group"))
        self.assertTrue(ranked[2]["key"].endswith(":single"))
        self.assertEqual(compare(batch(*reversed(fixture()["offers"]))), out)

    def test_retail_tax_is_extra_when_declared_and_unknown_is_not_free(self):
        priced = compare(batch(dict(self.tmall, tax="4.90")))
        self.assertEqual(priced["groups"][0]["offers"][0]["total"], "281.90")
        pending = compare(batch(dict(self.tmall, tax=None)))
        self.assertIn("额外税费未核实", pending["pending"][0]["blockers"])
        self.assertIsNone(pending["pending"][0]["total"])

    def test_tie_preserved(self):
        other = dict(self.single, price="277.00")
        group = compare(batch(other, self.tmall))["groups"][0]
        self.assertEqual(len(group["lowest"]), 2)

    def test_same_product_requires_every_dimension(self):
        for field, value in (("model", "示例 B"), ("size", "2m"), ("version", "旗舰"), ("units", 5)):
            other = dict(self.single, match=dict(self.single["match"], **{field: value}))
            groups = compare(batch(other, self.tmall))["groups"]
            self.assertEqual(len(groups), 2)
            self.assertTrue(all(not g["lowest"] for g in groups))
        for other in (dict(self.used, shipping=0, condition="new"), dict(self.single, condition="used")):
            self.assertEqual(len(compare(batch(other, self.tmall))["groups"]), 2)

    def test_card_and_uncertainty_never_compete(self):
        for patch in ({"scope": "card"}, {"price": None}, {"conditions_met": False},
                      {"available": False}, {"observed_at": None}, {"match": None},
                      {"price_verified": False}, {"condition": "unknown"}, {"sku_id": None},
                      {"match": dict(self.tmall["match"], size="未知")}):
            with self.subTest(patch=patch):
                out = compare(batch(dict(self.tmall, **patch)))
                self.assertFalse(out["groups"])
                self.assertIsNone(out["pending"][0]["total"])

    def test_material_and_review_scope(self):
        row = compare(batch(self.tmall))["groups"][0]["offers"][0]
        self.assertEqual(row["material"]["via"], "label")
        self.assertEqual(row["specs"]["工艺"], "平纹")
        self.assertEqual(row["gaps"], ["缺少同规格追评样本"])
        no_evidence = dict(self.single, title="百分之百纯棉", material=None)
        self.assertIn("材质未核实", compare(batch(no_evidence))["groups"][0]["offers"][0]["gaps"])
        with self.assertRaises(ValueError):
            compare(batch(dict(self.single, material={"via": "title", "value": "纯棉"})))

    def test_invalid_money_identifiers_and_promotions(self):
        for patch in ({"price": -1}, {"price": True}, {"price": "NaN"}, {"shipping": "1.111"},
                      {"price": 0.1}, {"discount": 301}, {"conditions": []}, {"conditions": ["foo"]},
                      {"conditions_met": 1}, {"item_id": "../1"}, {"sku_id": "1&token=bad"},
                      {"title": "微信: example123"}, {"observed_at": "2099-01-01T00:00:00Z"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                compare(batch(dict(self.tmall, **patch)))
        with self.assertRaises(ValueError):
            compare(batch(self.single, dict(self.single, price=1)))

    def test_xhs_evidence_never_becomes_a_market_offer(self):
        prepared = prepare(fixture("furniture"))
        self.assertEqual(prepared["offers"], [])
        self.assertEqual([r["scope"] for r in prepared["reading"]], ["card", "body", "image", "author_reply"])
        self.assertEqual(len(compare(prepared)["coverage"]), 2)


class ShoppingCLITest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.home = self.tmp / "private"
        self.env = {**os.environ, "HOME": str(self.tmp), "PERSONAL_AGENT_HOME": str(self.home),
                    "PYTHONNOUSERSITE": "1", "PYTHONPATH": ""}
        self.row = fixture()["offers"][1]

    def run_cli(self, *args, data=None, fail=False, via_agent=False):
        command = [ROOT / "agent.py", "skill", "shopping"] if via_agent else [SCRIPTS / "shop.py"]
        p = subprocess.run([sys.executable, "-B", *command, *args], env=self.env, cwd=self.tmp,
                           text=True, input=json.dumps(data), capture_output=True, timeout=10)
        if fail:
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertNotIn("Traceback", p.stderr)
            self.assertFalse(p.stdout)
            return
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def save(self, run, row, *more, fail=False):
        return self.run_cli("track", "--task", "cotton", "--run", run, *more, data=batch(row), fail=fail)

    def test_no_state_by_default_and_no_empty_history(self):
        self.run_cli("compare", data=fixture())
        self.run_cli("prepare", data=fixture("furniture"))
        self.run_cli("view", "--task", "cotton")
        self.save("r1", dict(self.row, shipping=None), fail=True)
        self.run_cli("compare", data={"offers": []}, fail=True)
        self.run_cli("compare", data=[{}], fail=True)
        self.assertFalse(self.home.exists())

    def test_overseas_reports_and_wholesale_are_separate_opt_ins(self):
        args = ("plan", "--query", "示例 A 四件套", "--have", "opencli")
        usual = self.run_cli(*args)
        self.assertEqual([s["source"] for s in usual["experience"]], ["zhihu", "xiaohongshu"])
        reports = self.run_cli(*args, "--overseas", via_agent=True)
        self.assertEqual(reports["products"], usual["products"])
        self.assertEqual([s["source"] for s in reports["experience"]], ["zhihu", "xiaohongshu", "reddit", "x"])
        both = self.run_cli(*args, "--overseas", "--include-1688", via_agent=True)
        self.assertEqual([s["source"] for s in both["products"]], ["taobao", "pinduoduo", "1688"])
        self.assertEqual(reports["experience"], both["experience"])
        self.assertFalse(both["executed"])
        self.assertFalse(self.home.exists())

    def test_series_decisions_across_entry_points(self):
        saved = self.save("r1", self.row)
        series = saved["prices"][0]["series"]
        args = ("feedback", "--task", "cotton", "--series", series, "--action")
        self.run_cli(*args, "reject", "--profile", "other", fail=True)
        self.run_cli(*args, "reject", "--reason", "接缝扎手", via_agent=True)
        later = self.save("r2", dict(self.row, price="260", observed_at="2025-01-03T12:00:00+08:00"))
        self.assertEqual(later["prices"][0]["decision"], {"action": "reject", "reason": "接缝扎手"})
        self.run_cli(*args, "restore")
        history = self.run_cli("view", "--task", "cotton", via_agent=True)
        self.assertEqual([d["action"] for d in history["decisions"]], ["reject", "restore"])
        self.assertEqual(history["runs"], ["r1", "r2"])

    def test_wholesale_decision_does_not_cross_order_sizes(self):
        bulk = dict(fixture()["offers"][0], source="1688", scope="detail", quantity=100, unit="个",
                    moq=2, price="13.50", tax=0, shipping=8, tiers={"2": "15.80", "100": "13.50"})
        small = dict(bulk, quantity=5, price="15.80")
        limited = compare(batch(dict(bulk, stock="8", available=True)))
        self.assertFalse(limited["groups"])
        self.assertIn("所选规格库存少于采购量", limited["pending"][0]["blockers"])
        result = self.run_cli("track", "--task", "bulk", "--run", "first", data=batch(bulk, small))
        by_total = {p["total"]: p["series"] for p in result["prices"]}
        self.assertEqual(set(by_total), {"87.00", "1358.00"})
        self.run_cli("feedback", "--task", "bulk", "--series", by_total["1358.00"], "--action", "reject")
        rows = self.run_cli("view", "--task", "bulk")["prices"]
        self.assertEqual([r["total"] for r in rows if r["decision"]], ["1358.00"])

    def test_idempotence_out_of_order_eligibility_and_forget(self):
        later = dict(self.row, price="288.99", observed_at="2025-01-03T12:00:00+08:00")
        earlier = dict(self.row, price="310.90", observed_at="2025-01-02T12:00:00+08:00")
        self.save("r3", later)
        self.save("r1", self.row)
        self.save("r2", earlier)
        result = self.save("r2", earlier)
        self.assertEqual(result["prices"][0]["change"], "-21.91")
        self.assertEqual(len(result["prices"][0]["history"]), 3)
        self.save("r2", self.row, fail=True)
        self.save("different", dict(self.row, price=200), fail=True)
        conditional = dict(self.row, conditions=["member"])
        self.assertEqual(len(self.save("member", conditional)["prices"]), 2)
        self.save("r1", self.row, "--profile", "second")
        path = self.home / "default/shopping/cotton.jsonl"
        content = path.read_text()
        for word in ("缩水", "面料", "示例", "title", "reviews", "excerpt", "query", "material", "http"):
            self.assertNotIn(word, content)
        self.run_cli("forget", "--task", "cotton", fail=True)
        self.assertTrue(path.exists())
        self.run_cli("forget", "--task", "cotton", "--all")
        self.assertFalse(path.exists())
        self.assertEqual(self.run_cli("view", "--task", "cotton")["prices"], [])
        self.assertEqual(len(self.run_cli("view", "--task", "cotton", "--profile", "second")["prices"]), 1)

    def test_retired_source_history_survives_without_an_adapter(self):
        self.save("old", self.row)
        path = self.home / "default/shopping/cotton.jsonl"
        event = json.loads(path.read_text())
        archived = event["prices"][0]
        archived["key"] = "retired:910000000001"
        path.write_text(json.dumps(event) + "\n")
        self.run_cli("compare", data=batch(dict(self.row, source="retired")), fail=True)
        self.assertEqual(self.run_cli("view", "--task", "cotton")["prices"][0]["key"], archived["key"])
        saved = self.save("new", self.row)
        self.assertEqual(saved["saved"], 1)
        self.assertEqual({r["key"] for r in saved["prices"]}, {archived["key"], "taobao:900000000001:910000000002"})
        self.assertEqual(json.loads(path.read_text().splitlines()[0]), event)

    def test_repository_and_skill_commands_share_results_and_history(self):
        self.assertEqual(self.run_cli("compare", data=fixture(), via_agent=True), compare(fixture()))
        args = ("plan", "--query", "棉被", "--have", "host.browser")
        plan = self.run_cli(*args)
        self.assertEqual(plan, self.run_cli(*args, via_agent=True))
        self.assertEqual([r["source"] for r in plan["products"]], ["taobao", "pinduoduo"])
        saved = self.save("r1", self.row)
        history = self.run_cli("view", "--task", "cotton", via_agent=True)
        self.assertEqual(history["prices"], saved["prices"])


if __name__ == "__main__":
    unittest.main()
