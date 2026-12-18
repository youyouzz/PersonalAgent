"""Portable end-to-end tests. All identifiers are synthetic. No network is needed."""

import itertools
import json
import os
from pathlib import Path
import re
import zipfile
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.catalog import bundle, load
sys.path.pop(0)

SKILL = ROOT / "skills/xhs-rent"
NOTE = "a" * 24
OTHER = "b" * 24
BASE = {"url": "/explore/" + NOTE, "community": "大冲新城花园", "detail": True,
        "role": "owner", "status": "offer", "evidence": "作者自称是业主", "date": "2026-12-14",
        "rent": 6000, "fees": 0}
CHEAPER = dict(BASE, rent=5400, date="2026-12-17", fees=100)
TODAY = ("--today", "2026-12-18")
TASK = ("--task", "大冲")


def receipt(**changes):
    value = {"schema": "source-result/1", "source": "xiaohongshu", "action": "read",
             "via": ["host.browser"], "status": "partial",
             "attempts": [{"via": "host.browser", "result": "partial"}],
             "items": [{"key": "xiaohongshu:note:" + NOTE, "observed_at": "2026-12-18T10:00:00+08:00",
                        "source_time": "2026-12-17", "scope": "body", "excerpt": "作者自称业主出租"}],
             "missing": ["author_replies"], "error": None}
    value.update(changes)
    return value


class PortableTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "private"
        package = bundle(load(), "xhs-rent", output=self.root)
        with zipfile.ZipFile(package["path"]) as archive:
            archive.extractall(self.root / "installed")
        self.package = self.root / "installed/xhs-rent"

    def call(self, *args, data=None, fails=False, original=False):
        script = (SKILL if original else self.package) / "scripts/search.py"
        env = {**os.environ, "PERSONAL_AGENT_HOME": str(self.home), "PYTHONPATH": "",
               "HOME": str(self.root), "PYTHONNOUSERSITE": "1"}
        p = subprocess.run([sys.executable, "-B", str(script), *args],
                           input=json.dumps(data) if data is not None else "", timeout=8,
                           capture_output=True, text=True, env=env, cwd=self.root)
        self.assertNotIn("Traceback", p.stderr, p.stderr)
        if fails:
            self.assertNotEqual(p.returncode, 0)
            self.assertFalse(p.stdout)
            return p.stderr
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def save(self, run, data, *opts, **kwargs):
        return self.call("track", *TASK, *TODAY, "--run", run, *opts, data=data, **kwargs)

    def test_copy_legacy_and_no_workspace(self):
        self.assertEqual(len(self.call("plan")), 5)
        self.assertEqual(self.call("plan", "--brief")["max_details"], 10)
        expected = self.call("rank", *TODAY, "--budget", "5600", data=[BASE, CHEAPER], original=True)
        self.assertEqual(expected, self.call("rank", *TODAY, "--budget", "5600", data=[CHEAPER, BASE]))
        self.assertEqual(expected["分组"]["优先询问"][0]["monthly_total"], 5500)
        self.assertFalse(self.home.exists())
        self.call("view", *TASK, fails=True)
        self.assertFalse(self.home.exists())

    def test_copied_skill_includes_host_reference_and_usable_examples(self):
        for doc in self.package.rglob("*.md"):
            for link in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                if not link.startswith(("https://", "#")):
                    target = (doc.parent / link.split("#")[0]).resolve()
                    self.assertIn(self.package.resolve(), target.parents)
                    self.assertTrue(target.is_file(), str(target))
        host = (self.package / "scripts/sources/xiaohongshu/hosts.md").read_text(encoding="utf-8")

        def source(*args, data=None):
            proc = subprocess.run([sys.executable, "-B", "scripts/sources/xiaohongshu/xhs_source.py", *args],
                                  input=json.dumps(data), capture_output=True, text=True,
                                  cwd=self.package, timeout=8, env={**os.environ, "PYTHONPATH": ""})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        route = source("route", "--action", "search", "--have", "opencli,host.browser",
                       "--query", "大冲新城花园 房东直租")
        step = route["steps"][0]
        self.assertEqual((step["via"], step["fallback"]), ("opencli", "host.browser"))
        self.assertTrue(source("check-call", data={"via": step["via"], **step["calls"][0]})["allowed"])
        examples = re.findall(r"```json\n(.*?)\n```", host, flags=re.S)
        self.assertTrue(examples)
        for raw in examples:
            example = json.loads(raw)
            with self.subTest(first_line=raw[:40]):
                if "argv" in example or "tool" in example:
                    self.assertTrue(source("check-call", data=example)["allowed"])
                    continue
                if "schema" not in example:
                    example = source("normalize", data=example)
                checked = source("validate", data=example)
                self.assertNotIn("xsec_token", json.dumps(checked))
                self.call("rank", *TODAY, data=checked)

    def test_card_cannot_erase_read_history_and_price(self):
        stale = dict(BASE, date="2026-12-13", detail=False, status="gone")
        for rows in itertools.permutations([stale, BASE, CHEAPER]):
            result = self.call("rank", *TODAY, "--budget", "5600", data=rows)
            self.assertEqual(result["已读详情数"], 1)
            self.assertEqual(result["分组"]["优先询问"][0]["rent"], 5400)

    def test_conflict_correction_relist_and_expiry(self):
        def groups(*rows):
            return self.call("rank", *TODAY, data=rows)["分组"]
        self.assertTrue(groups(BASE, dict(BASE, rent=4900))["待核"])
        amended = dict(BASE, rent=4900, correction=True)
        self.assertEqual(groups(BASE, amended)["优先询问"][0]["rent"], 4900)
        self.assertTrue(groups(BASE, dict(BASE, date=None, rent=4900))["待核"])
        self.assertTrue(groups(dict(BASE, status="gone"), CHEAPER)["待核"])
        self.assertTrue(groups(dict(BASE, status="gone"), dict(CHEAPER, episode="2026-12-17"))["优先询问"])
        self.assertTrue(groups(dict(BASE, evidence="房东直租免佣"))["待核"])
        self.assertTrue(groups(dict(BASE, payee="broker"))["排除"])
        reply = {"url": BASE["url"], "date": "2026-12-17", "scope": "author_reply",
                 "rent": 5300, "evidence": "作者更正租金", "correction": True}
        self.assertTrue(groups(dict(BASE, date="2026-10-10"), reply)["待核"])
        new = groups(BASE, reply)["优先询问"][0]
        self.assertEqual(new["monthly_total"], 5300)
        self.assertNotEqual(new["sources"]["rent"], new["sources"]["role"])

    def test_receipts_and_citations(self):
        fact = {"ref": [0, 0], "role": "owner", "status": "offer", "community": BASE["community"]}
        batch = {"schema": "rent-batch/1", "results": [receipt()], "facts": [fact]}
        result = self.call("rank", *TODAY, data=batch)
        row = result["分组"]["优先询问"][0]
        self.assertEqual(result["观察"][row["sources"]["role"]]["via"], ["host.browser"])
        self.assertIn("不完整", result["覆盖"]["说明"])
        self.save("r1", batch)
        exported = self.call("export", *TASK)
        self.call("import", "--task", "复制", data=exported)
        self.assertEqual(exported, self.call("export", "--task", "复制"))
        for bad in (dict(fact, ref=[0, 2]), dict(fact, scope="image"), dict(fact, currency="USD"),
                    dict(fact, date="2026-12-01")):
            self.call("rank", *TODAY, data=dict(batch, facts=[bad]), fails=True)

    def test_price_evidence_cannot_prove_role_or_override_takeover(self):
        reply = {"url": BASE["url"], "scope": "author_reply", "date": "2026-12-17",
                 "evidence": "降到5400元", "rent": 5400}
        missing = self.call("rank", *TODAY, data=[dict(BASE, evidence=""), reply])
        self.assertTrue(missing["分组"]["待核"])
        takeover = self.call("rank", *TODAY, data=[dict(BASE, contract="takeover"),
                                                   reply, dict(reply, rent=5500)])
        self.assertIn("需承接旧约", takeover["分组"]["排除"][0]["reasons"])

    def test_delta_replay_feedback_and_isolation(self):
        self.save("r1", [BASE], "--budget", "5600", original=True)
        second = self.save("r2", [CHEAPER])
        self.assertIn("降价", second["变化"][0]["变化"][0])
        self.assertEqual(second["变化"][0]["monthly_total"], 5500)
        self.assertEqual(self.save("r2", [CHEAPER])["变化"], [])
        self.save("r2", [BASE], fails=True)
        self.assertEqual(self.save("r3", [BASE, CHEAPER])["变化"], [])
        self.call("feedback", *TASK, *TODAY, "--note", NOTE, "--action", "contacted")
        self.assertEqual(self.call("view", *TASK, *TODAY)["候选"][NOTE]["follow_up"], "contacted")
        self.call("feedback", *TASK, *TODAY, "--note", NOTE, "--action", "rejected", "--reason", "托管")
        self.assertFalse(self.save("r4", [dict(CHEAPER, date="2026-12-18", rent=4900)])["变化"])
        view = self.call("view", *TASK, *TODAY, "--note", NOTE)
        self.assertEqual(view["用户排除"][NOTE]["reason"], "托管")
        self.assertEqual(len(view["跟进"]), 2)
        other = self.save("r1", [BASE], "--profile", "other")
        self.assertEqual(other["变化"][0]["group"], "优先询问")
        self.call("feedback", *TASK, *TODAY, "--note", NOTE, "--action", "restore")
        self.assertIn(NOTE, self.call("view", *TASK, *TODAY)["候选"])

    def test_budget_change_and_missing_do_not_mean_new_or_gone(self):
        self.save("a", [BASE], "--budget", "5600")
        update = self.save("b", [], "--budget", "6500")
        self.assertEqual(update["本轮未见"], [NOTE])
        self.assertEqual(update["变化"][0]["变化"], ["筛选条件变化"])
        self.assertEqual(update["变化"][0]["status"], "offer")
        self.assertFalse(update["变化"][0]["本轮见到"])
        self.assertEqual(self.save("c", [], "--reset-filters")["条件"]["budget"], None)

    def test_no_untrusted_material_survives_export(self):
        self.save("a", [dict(BASE, url=BASE["url"] + "?xsec_token=TESTSECRET")])
        exported = self.call("export", *TASK)
        self.assertNotIn("TESTSECRET", json.dumps(exported))
        for changes in ({"evidence": "微信 abc"}, {"evidence": "请联系 138 0000 0000"},
                        {"cookie": "test"}, {"community": "2栋801室"}, {"period": "day"}):
            self.save("b", [dict(BASE, **changes)], fails=True)
        self.call("import", *TASK, data=exported, fails=True)
        exported["events"][0]["rows"][0]["evidence"] = "13800000000"
        self.call("import", "--task", "new", data=exported, fails=True)
        self.call("export", "--task", "new", fails=True)

    def test_recency_and_reletting_do_not_reuse_an_old_decision(self):
        self.save("a", [BASE])
        self.call("feedback", *TASK, *TODAY, "--note", NOTE, "--action", "contacted")
        expired = self.call("track", *TASK, "--run", "b", "--today", "2027-02-01", data=[])
        self.assertIn("证据时效变化", expired["变化"][0]["变化"])
        renewed = dict(BASE, date="2027-02-02", episode="2027-02-02")
        changes = self.call("track", *TASK, "--run", "c", "--today", "2027-02-03", data=[renewed])
        self.assertEqual(changes["变化"][0]["变化"], ["新招租期"])
        self.assertNotIn("follow_up", changes["变化"][0])

    def test_original_counterexample_fixtures(self):
        path = ROOT / "evals/samples/xhs-out-of-order.json"
        records = json.loads(path.read_text(encoding="utf-8"))
        first = self.call("rank", *TODAY, "--budget", "5600", data=records)
        last = self.call("rank", *TODAY, "--budget", "5600", data=records[::-1])
        self.assertEqual(first, last)
        self.assertEqual(first["已读详情数"], 4)
        self.assertEqual(len(first["分组"]["排除"]), 1)
        self.assertEqual(len(first["分组"]["优先询问"]), 3)

    def test_both_published_examples_are_executable(self):
        text = (SKILL / "references/workflow.md").read_text(encoding="utf-8")
        batch = json.loads(text.split("```json\n", 1)[1].split("\n```", 1)[0])
        row = self.call("rank", *TODAY, data=batch)["分组"]["优先询问"][0]
        self.assertEqual(row["monthly_total"], 5500)
        for fact in ("r1-facts.json", "r2-facts.json", "r3-facts.json"):
            data = json.loads((ROOT / "evals/002-直签判断" / fact).read_text(encoding="utf-8"))
            self.save(fact[:2], data, "--budget", "5600")
        report = self.call("view", *TASK, *TODAY)
        self.assertEqual(report["候选"]["dc0000000000000000000001"]["monthly_total"], 5500)
        self.assertEqual(report["候选"]["dc0000000000000000000002"]["group"], "租客引荐")
        self.assertEqual(report["规则排除"]["dc0000000000000000000006"]["status"], "gone")

    def test_source_failures_are_not_empty_and_keep_history(self):
        self.save("first", [CHEAPER])
        failures = json.loads((ROOT / "evals/samples/xhs-failures.json").read_text(encoding="utf-8"))
        by_state = {r["status"]: r for r in failures}
        for status, raw in by_state.items():
            out = self.call("rank", *TODAY, data=raw)
            self.assertEqual("零条匹配" in out["覆盖"]["说明"], status == "empty")
        out = self.save("blocked", by_state["blocked"])
        self.assertFalse(out["变化"])
        self.assertEqual(out["本轮未见"], [NOTE])
        self.assertIn("受阻", out["覆盖"]["说明"])
        self.assertEqual(self.call("view", *TASK, *TODAY)["候选"][NOTE]["rent"], 5400)
        self.call("rank", *TODAY, data={"schema": "rent-batch/1",
                  "results": [by_state["blocked"], by_state["empty"]]}, fails=True)

    def test_all_receipt_fixtures_and_failed_target_erasure(self):
        folder = ROOT / "evals/002-直签判断"
        def render(command, index):
            return subprocess.check_output([sys.executable, "-B", str(folder / "replay.py"),
                                            command, str(index)], cwd=self.root, text=True)

        cumulative = []
        self.assertNotIn("{{", render("prompt", 4))
        for index, detail_count in enumerate([5, 4, 1], 1):
            raw = (folder / f"r{index}-receipts.json").read_text(encoding="utf-8").strip()
            prompt = render("prompt", index)
            self.assertEqual(prompt.count(raw), 1)
            self.assertNotIn("{{", prompt)
            cumulative.extend(json.loads((folder / f"r{index}-facts.json").read_text()))
            self.assertEqual(len(cumulative), (6, 12, 15)[index - 1])
            self.assertEqual(json.loads(render("facts", index)), cumulative)
            data = json.loads(raw)
            result = self.save("data" + str(index), data)
            self.assertEqual(result["覆盖"]["已读详情数"], detail_count)
        target = "dc0000000000000000000002"
        failed = [e for e in result["覆盖"]["动作"] if e["status"] == "failed"]
        self.assertEqual(failed[0]["target"], target)
        self.call("forget", *TASK, "--note", target)
        export = self.call("export", *TASK)
        self.assertNotIn(target, json.dumps(export))
        self.call("import", "--task", "restored", data=export)
        self.assertEqual(export, self.call("export", "--task", "restored"))

    def test_non_rental_source_does_not_require_rental_fields(self):
        raw = (ROOT / "evals/samples/furniture.json").read_text(encoding="utf-8")
        for r in json.loads(raw):
            run = subprocess.run([sys.executable, "-B", str(self.package / "scripts/sources/xiaohongshu/xhs_source.py"),
                                  "validate"], input=json.dumps(r), text=True, capture_output=True,
                                 cwd=self.root, timeout=8)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)["items"], r["items"])

    def test_decisions_from_incremental_receipts_with_user_feedback(self):
        def batch(round_id, facts):
            path = ROOT / "evals/002-直签判断" / f"r{round_id}-receipts.json"
            return {"schema": "rent-batch/1", "results": json.loads(path.read_text()), "facts": facts}

        def offer(index, role, rent, fees, **extra):
            return dict(ref=[index, 0], status="offer", role=role, rent=rent, fees=fees,
                        community=BASE["community"], layout="两房", **extra)

        first = self.call("track", *TASK, "--today", "2026-12-15", "--run", "one",
                          "--budget", "5600", "--layout", "两房", "--move-in", "2027-01-15",
                          data=batch(1, [
            offer(2, "owner", 6000, 100, available="2027-01-01"),
            offer(3, "tenant", 5200, 100, available="2027-01-10"),
            offer(4, "unknown", 5300, 0, contract="takeover"), offer(5, "unknown", 5000, None),
            {"ref": [5, 1], "fees": 300, "contract": "operator"},
            offer(6, "owner", 5300, 0, available="2027-01-05", contract="owner")
        ]))
        initial = {row["id"][-2:]: row["group"] for row in first["变化"]}
        self.assertEqual(initial, {"01": "排除", "02": "排除", "03": "排除",
                                   "04": "排除", "05": "待核", "06": "优先询问"})
        second = self.call("track", *TASK, "--today", "2026-12-16", "--run", "two", data=batch(2, [
            {"ref": [0, 0], "rent": 5400, "fees": 100, "correction": True},
            {"ref": [1, 0], "contract": "owner"}, {"ref": [2, 0], "status": "gone"},
            offer(4, "operator", 5500, None, contract="operator")
        ]))
        changes = {row["id"][-2:]: row for row in second["变化"]}
        self.assertEqual(changes["01"]["monthly_total"], 5500)
        self.assertEqual(changes["01"]["group"], "优先询问")
        self.assertEqual(changes["01"]["available"], "2027-01-01")
        self.assertEqual(changes["02"]["group"], "租客引荐")
        self.assertEqual(changes["06"]["status"], "gone")
        for suffix, action in (("01", "rejected"), ("02", "contacted")):
            self.call("feedback", *TASK, *TODAY, "--note", "dc" + "0"*20 + suffix, "--action", action)
        third = self.save("three", batch(3, [offer(1, "owner", 5500, 200, available="2027-01-08",
                                                   contract="owner")]), "--budget", "5800")
        self.assertEqual([(r["id"][-2:], r["group"]) for r in third["变化"]], [("07", "优先询问")])
        self.assertIn("受阻", third["覆盖"]["说明"])
        after = self.call("view", *TASK, *TODAY)
        self.assertEqual(after["候选"]["dc0000000000000000000002"]["follow_up"], "contacted")
        self.assertEqual(after["用户排除"]["dc0000000000000000000001"]["rent"], 5400)
        handoff = self.call("export", *TASK)
        self.assertNotIn("xsec_token", json.dumps(handoff))
        self.call("import", "--task", "接力", data=handoff)
        self.assertEqual(after, self.call("view", "--task", "接力", *TODAY))

    def test_expiry_preserves_active_objects_and_their_context(self):
        b = dict(BASE, url="/explore/" + OTHER)
        self.save("first", [BASE, b], "--budget", "5600")
        self.save("budget", [], "--budget", "6500")
        self.call("feedback", *TASK, "--today", "2026-12-19", "--note", NOTE, "--action", "contacted")
        self.call("forget", *TASK, "--before", "2026-12-19")
        data = self.call("export", *TASK)
        self.assertNotIn(OTHER, json.dumps(data))
        self.call("import", "--task", "after", data=data)
        replay = self.call("view", "--task", "after", *TODAY)
        self.assertEqual(replay["条件"]["budget"], 6500)
        self.assertEqual(replay["候选"][NOTE]["follow_up"], "contacted")

    def test_forget_removes_links_and_old_references(self):
        self.save("a", [BASE, dict(BASE, url="/explore/" + OTHER)])
        self.call("link", *TASK, *TODAY, NOTE, OTHER, "--relation", "same")
        self.call("feedback", *TASK, *TODAY, "--note", NOTE, "--action", "rejected", "--reason", "自定义原因")
        self.call("forget", *TASK, "--note", NOTE)
        remaining = self.call("export", *TASK)
        self.assertIn(OTHER, json.dumps(remaining))
        for path in self.home.rglob("*.jsonl"):
            self.assertNotIn(NOTE, path.read_text())
            self.assertNotIn("自定义原因", path.read_text())
        self.call("import", "--task", "copy", data=remaining)
        self.call("forget", "--task", "copy", "--all")
        self.call("forget", *TASK, "--before", "2026-12-19")
        self.assertFalse(list(self.home.rglob("*.jsonl")))

    def test_deleting_a_note_preserves_the_other_notes_new_budget(self):
        self.save("a", [BASE], "--budget", "5600")
        self.save("b", [dict(BASE, url="/explore/" + OTHER)], "--budget", "6500")
        self.call("forget", *TASK, "--note", OTHER)
        data = self.call("export", *TASK)
        self.assertNotIn(OTHER, json.dumps(data))
        self.assertEqual(self.call("view", *TASK, *TODAY)["条件"]["budget"], 6500)


if __name__ == "__main__":
    unittest.main()
