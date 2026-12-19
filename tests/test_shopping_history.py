"""Offline tests for the user's shopping decisions on tracked price series."""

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
from core.workspace import Store
import history
del sys.path[:2]

# Written by the version before decisions existed. Its series ID must stay the same.
OLD_LINE = ('{"schema":"shopping-prices/1","type":"prices","run":"old","prices":[{"key":"taobao:900000000001:'
            '910000000002","match_id":"34b7637d82a542364063d4c6","condition":"new","observed_at":'
            '"2025-01-01T01:02:00+00:00","total":"277.00","conditions":["coupon"]}]}')
OLD_SERIES = "e7961f9b387a075585c78b94"
TMALL = "taobao:900000000001:910000000002"


def batch(*rows):
    return {"schema": "shopping-batch/1", "offers": list(rows)}


def numbers(rows):
    return [{k: v for k, v in row.items() if k != "decision"} for row in rows]


class ShoppingFeedbackTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.root = self.tmp / "private"
        offers = json.loads((ROOT / "tests/fixtures/shopping.json").read_text(encoding="utf-8"))["offers"]
        self.tmall, self.single = offers[1], offers[2]
        self.single_key = compare(batch(self.single))["groups"][0]["offers"][0]["key"]
        self.cheaper = dict(self.tmall, price="259.00", observed_at="2025-01-02T09:02:00+08:00")

    def store(self, task="cotton", profile="default"):
        return Store(task, profile, skill="shopping", schema=history.SCHEMA, root=str(self.root))

    def path(self, task="cotton", profile="default"):
        return self.root / profile / "shopping" / f"{task}.jsonl"

    def track(self, run, *rows, task="cotton", profile="default"):
        return history.track(self.store(task, profile), run, compare(batch(*rows)))

    def view(self, task="cotton", profile="default"):
        return history.view(self.store(task, profile))

    def series(self, key=TMALL, conditions=("coupon",), task="cotton", profile="default"):
        return next(r["series"] for r in self.view(task, profile)["prices"]
                    if r["key"] == key and r["conditions"] == list(conditions))

    def decide(self, series, action, reason="", task="cotton", profile="default"):
        return history.feedback(self.store(task, profile), series, action, reason)

    def test_only_explicit_decisions_on_existing_series_are_saved(self):
        with self.assertRaises(ValueError):
            self.decide("0" * 24, "reject")
        self.assertFalse(self.root.exists())
        self.track("r1", self.tmall)
        self.track("r1", self.single, task="other")
        series, elsewhere = self.series(), self.series(self.single_key, (), task="other")
        saved = self.path().read_bytes()
        for bad in (None, 7, "", series.upper(), series[:-1], series + "0", f" {series}", "0" * 24, elsewhere):
            with self.subTest(series=bad), self.assertRaises(ValueError):
                self.decide(bad, "reject")
        for bad in (None, "", "Reject", "delete", "shortlist ", ["reject"]):
            with self.subTest(action=bad), self.assertRaises(ValueError):
                self.decide(series, bad)
        with self.assertRaises(ValueError):
            self.decide(series, "restore")
        self.assertEqual(self.path().read_bytes(), saved)
        self.assertEqual(self.view()["decisions"], [])

    def test_reason_is_one_short_sanitized_chinese_sentence(self):
        self.track("r1", self.tmall)
        series = self.series()
        for reason, kept in (("尺寸偏小", "尺寸偏小"),
                             ("  比 1299 元那款贵，\u3000追评说起球 ", "比 1299 元那款贵， 追评说起球"),
                             ("WH1000XM5 降噪更好", "WH1000XM5 降噪更好"),
                             ("等 11 号活动，5 楼没电梯", "等 11 号活动，5 楼没电梯"),
                             ("三座沙发，两室放不下", "三座沙发，两室放不下"),
                             ("2025-01-03 降价后再看", "2025-01-03 降价后再看"),
                             ("<加厚>款更暖", "＜加厚＞款更暖"), ("   ", ""), (None, "")):
            with self.subTest(reason=reason):
                self.assertEqual(self.decide(series, "shortlist", reason)["decision"]["reason"], kept)
        saved = self.path().read_bytes()
        for reason in ("cookie 已过期", "token=ab12 才能看", "密码是 2580", "验证码 4567", "复制淘口令打开",
                       "￥AbCdEfGh12￥ 更便宜", "看 QWERTYUIOPASDFGH 那个", "订单 1234567",
                       "卡号 6222 0000 1111 2222", "身份证 11010119900307123X", "号码１３８００１３８０００",
                       "电话幺三八零零一三八零零零", "https://example.com 便宜", "看 m.tb.cn/abc 更便宜",
                       "ｗｗｗ．ｅｘａｍｐｌｅ．ｃｏｍ 有货", "example.org 有货", "taobao://item 有货",
                       "送到中山路12号", "放3栋2单元门口", "1203室太远", "放 3-2-501 门口", "门牌不好找",
                       "加微信 abc12345", "邮箱 a@b.com", "问 @店小二", "尺寸\n偏小", "尺寸\t偏小", "偏小\u200b",
                       "偏小\x00", "偏小\u202e", "偏小\u2028", "too small", "!!!", "太" * 41, 123, ["尺寸偏小"]):
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError) as caught:
                    self.decide(series, "reject", reason)
                if isinstance(reason, str):
                    self.assertNotIn(reason, str(caught.exception))
        self.assertEqual(self.path().read_bytes(), saved)

    def test_repeats_are_idempotent_and_every_change_is_kept(self):
        self.track("r1", self.tmall)
        series = self.series()
        first = self.decide(series, "shortlist", "面料合适")
        self.assertEqual((first["changed"], first["key"], first["previous"]), (True, TMALL, None))
        saved = self.path().read_bytes()
        self.assertFalse(self.decide(series, "shortlist", " 面料合适 ")["changed"])
        self.assertEqual(self.path().read_bytes(), saved)
        moved = self.decide(series, "reject", "尺寸偏小")
        self.assertEqual(moved["previous"], {"action": "shortlist", "reason": "面料合适"})
        steps = (("reject", "尺寸偏小"), ("restore", ""), ("restore", ""))
        self.assertEqual([self.decide(series, *step)["changed"] for step in steps], [False, True, False])
        with self.assertRaises(ValueError):
            self.decide(series, "restore", "改主意了")
        self.assertTrue(self.decide(series, "reject", "还是偏小")["changed"])
        self.assertTrue(self.decide(series, "reject")["changed"])
        out = self.view()
        self.assertEqual(out["runs"], ["r1"])
        self.assertEqual([(d["action"], d["reason"], d["effective"]) for d in out["decisions"]],
                         [("shortlist", "面料合适", False), ("reject", "尺寸偏小", False), ("restore", "", False),
                          ("reject", "还是偏小", False), ("reject", "", True)])
        self.assertEqual({(d["series"], d["key"]) for d in out["decisions"]}, {(series, TMALL)})
        self.assertEqual(out["prices"][0]["decision"], {"action": "reject", "reason": ""})

    def test_price_drops_keep_decisions_and_rejection_never_changes_numbers(self):
        for task in ("cotton", "baseline"):
            self.track("r1", self.tmall, self.single, task=task)
        series = self.series()
        self.decide(series, "reject", "颜色不喜欢")
        tracked = {task: self.track("r2", self.cheaper, task=task) for task in ("cotton", "baseline")}
        row = next(r for r in tracked["cotton"]["prices"] if r["series"] == series)
        self.assertEqual((row["total"], row["previous"], row["change"]), ("237.00", "277.00", "-40.00"))
        self.assertEqual(row["decision"], {"action": "reject", "reason": "颜色不喜欢"})
        self.assertEqual(numbers(tracked["cotton"].pop("prices")), numbers(tracked["baseline"].pop("prices")))
        self.assertEqual(tracked["cotton"], tracked["baseline"])
        out = self.view()
        self.assertEqual(numbers(out["prices"]), numbers(self.view("baseline")["prices"]))
        self.assertEqual([r["decision"] for r in out["prices"] if r["series"] != series], [None])
        self.assertEqual([d["effective"] for d in out["decisions"]], [True])

    def test_decisions_stay_with_their_series_task_and_profile(self):
        self.track("r1", self.tmall, self.single)
        self.track("member", dict(self.tmall, conditions=["member"]))
        for task, profile in (("other", "default"), ("cotton", "second")):
            self.track("r1", self.tmall, task=task, profile=profile)
        series = self.series()
        self.decide(series, "reject", "太贵")
        decisions = {(r["key"], tuple(r["conditions"])): r["decision"] for r in self.view()["prices"]}
        self.assertEqual(decisions, {(TMALL, ("coupon",)): {"action": "reject", "reason": "太贵"},
                                     (TMALL, ("member",)): None, (self.single_key, ()): None})
        for task, profile in (("other", "default"), ("cotton", "second")):
            with self.subTest(task=task, profile=profile):
                self.assertEqual(self.series(task=task, profile=profile), series)
                out = self.view(task, profile)
                self.assertEqual((out["prices"][0]["decision"], out["decisions"]), (None, []))
        self.decide(series, "shortlist", task="other")
        self.assertEqual(self.view()["decisions"][-1]["action"], "reject")

    def test_old_logs_track_and_forget_with_decisions(self):
        path = self.path()
        path.parent.mkdir(parents=True)
        path.write_text(OLD_LINE + "\n", encoding="utf-8")
        old = self.view()
        self.assertEqual((old["runs"], old["decisions"]), (["old"], []))
        self.assertEqual([(r["series"], r["total"], r["decision"]) for r in old["prices"]],
                         [(OLD_SERIES, "277.00", None)])
        self.decide(OLD_SERIES, "reject", "太贵")
        for _ in range(2):
            self.track("r2", self.cheaper)
        self.track("old", self.tmall)
        for run, row in (("r2", self.tmall), ("r3", dict(self.cheaper, price="1.00"))):
            with self.subTest(run=run), self.assertRaises(ValueError):
                self.track(run, row)
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], OLD_LINE)
        self.assertEqual([json.loads(line)["type"] for line in lines], ["prices", "decision", "prices"])
        out = self.view()
        self.assertEqual(out["runs"], ["old", "r2"])
        self.assertEqual([(r["series"], r["change"], r["decision"]) for r in out["prices"]],
                         [(OLD_SERIES, "-40.00", {"action": "reject", "reason": "太贵"})])
        self.store().delete()
        self.assertEqual(self.view(), {"runs": [], "prices": [], "decisions": []})
        self.track("r1", self.tmall)
        self.assertIsNone(self.view()["prices"][0]["decision"])

    def test_hand_edited_series_lose_effect_and_unknown_events_fail_closed(self):
        self.track("r1", self.tmall)
        series = self.series()
        self.decide(series, "reject", "太贵")
        path = self.path()
        prices, decision = path.read_text(encoding="utf-8").splitlines()
        moved = json.loads(prices)
        moved["prices"][0]["key"] = "retired:910000000001"
        path.write_text(json.dumps(moved) + "\n" + decision + "\n", encoding="utf-8")
        out = self.view()
        self.assertIsNone(out["prices"][0]["decision"])
        self.assertEqual(out["decisions"], [{"series": series, "action": "reject", "reason": "太贵",
                                             "key": None, "effective": False}])
        with self.assertRaises(ValueError):
            self.decide(series, "restore")
        for event in ({"type": "note"}, {"type": "decision", "series": series, "action": "hide", "reason": ""},
                      {"type": "decision", "series": series.upper(), "action": "reject", "reason": ""},
                      {"type": "decision", "series": series, "action": "reject", "reason": None}):
            path.write_text(prices + "\n" + json.dumps({"schema": history.SCHEMA, **event}) + "\n", encoding="utf-8")
            with self.subTest(event=event), self.assertRaises(ValueError):
                self.view()

    def test_existing_cli_reads_and_extends_logs_with_decisions(self):
        env = {**os.environ, "HOME": str(self.tmp), "PERSONAL_AGENT_HOME": str(self.root),
               "PYTHONNOUSERSITE": "1", "PYTHONPATH": ""}

        def cli(*args, data=None):
            p = subprocess.run([sys.executable, "-B", SCRIPTS / "shop.py", *args], env=env, cwd=self.tmp,
                               text=True, input=json.dumps(data), capture_output=True, timeout=10)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

        first = cli("track", "--task", "cotton", "--run", "r1", data=batch(self.tmall))
        self.assertIsNone(first["prices"][0]["decision"])
        self.decide(first["prices"][0]["series"], "shortlist", "面料合适")
        later = cli("track", "--task", "cotton", "--run", "r2", data=batch(self.cheaper))
        self.assertEqual(later["prices"][0]["decision"], {"action": "shortlist", "reason": "面料合适"})
        out = cli("view", "--task", "cotton")
        self.assertEqual((out["runs"], out["prices"]), (["r1", "r2"], later["prices"]))
        self.assertEqual([d["effective"] for d in out["decisions"]], [True])


if __name__ == "__main__":
    unittest.main()
