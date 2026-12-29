"""End-to-end rental tests. All identifiers are synthetic. No network is needed."""

from copy import deepcopy
import itertools
import json
import re
import subprocess
import sys
import unittest

if __package__:
    from .cli_case import ROOT, CliTestCase
else:
    from cli_case import ROOT, CliTestCase

SOURCE = ROOT / "sources/xiaohongshu"
SKILL = ROOT / "skills/xhs-rent"
FIXTURES = ROOT / "tests/fixtures"
SCENARIO = ROOT / "tests/scenarios/xhs-rent"
NOTE = "a" * 24
OTHER = "b" * 24
BASE = {"url": "/explore/" + NOTE, "community": "大冲新城花园", "detail": True,
        "role": "owner", "status": "offer", "evidence": "作者自称是业主", "date": "2026-12-14",
        "rent": 6000, "fees": 0}
CHEAPER = dict(BASE, rent=5400, date="2026-12-17", fees=100)
REFERRAL = dict(BASE, url="/explore/" + OTHER, role="tenant", contract="owner",
                evidence="退租人称业主同意直接新签")
TODAY = ("--today", "2026-12-18")
TASK = ("--task", "大冲")
# The four-round case's user explicitly accepts tenant referrals; the skill's default does not.
ACCEPT = "--include-referrals"


def receipt(**changes):
    value = {"schema": "source-result/1", "source": "xiaohongshu", "action": "read",
             "via": ["host.browser"], "status": "partial",
             "attempts": [{"via": "host.browser", "result": "partial"}],
             "items": [{"key": "xiaohongshu:note:" + NOTE, "observed_at": "2026-12-18T10:00:00+08:00",
                        "source_time": "2026-12-17", "scope": "body", "excerpt": "作者自称业主出租"}],
             "missing": ["author_replies"], "error": None}
    value.update(changes)
    return value


class RentalReplayTest(CliTestCase):
    def call(self, *args, data=None, fails=False, via_agent=False):
        command = [ROOT / "agent.py", "skill", "xhs-rent"] if via_agent else [SKILL / "scripts/search.py"]
        return self.run_json(*command, *args, data=data, fails=fails)

    def run_json(self, *args, data=None, fails=False):
        return self.command_json(*args, stdin=json.dumps(data) if data is not None else "",
                                 expected=None if fails else 0, timeout=8)

    def save(self, run, data, *opts, **kwargs):
        return self.call("track", *TASK, *TODAY, "--run", run, *opts, data=data, **kwargs)

    def test_plan_and_rank_from_both_entries_without_workspace(self):
        self.assertEqual(len(self.call("plan")), 4)
        self.assertEqual(len(self.call("plan", ACCEPT)), 5)
        self.assertFalse(self.call("plan", "--brief")["referrals"])
        self.assertEqual(self.call("plan", "--brief")["max_details"], 10)
        expected = self.call("rank", *TODAY, "--budget", "5600", data=[BASE, CHEAPER], via_agent=True)
        self.assertEqual(expected, self.call("rank", *TODAY, "--budget", "5600", data=[CHEAPER, BASE]))
        self.assertEqual(expected["分组"]["优先询问"][0]["monthly_total"], 5500)
        self.assertFalse(self.home.exists())
        self.call("view", *TASK, fails=True)
        self.assertFalse(self.home.exists())

    def test_host_guide_examples_work_with_the_rental_skill(self):
        host = (SOURCE / "hosts.md").read_text(encoding="utf-8")

        def source(*args, data=None):
            return self.run_json(SOURCE / "xhs_source.py", *args, data=data)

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

    def test_equivalent_timestamps_cannot_strand_a_saved_task(self):
        first = receipt()["items"][0]
        self.save("before", receipt())
        before = self.call("export", *TASK)
        for timestamp in ("2026-12-18T10:00:00.000+08:00", "2026-12-18T02:00:00Z",
                          "2026-12-17T21:00:00-05:00"):
            with self.subTest(timestamp=timestamp):
                second = dict(first, observed_at=timestamp)
                batch = {"schema": "rent-batch/1", "results": [receipt(items=[first, second])],
                         "facts": [{"ref": [0, 0], "role": "owner"}, {"ref": [0, 1], "rent": 6000}]}
                self.assertIn("摘录", self.call("rank", *TODAY, data=batch, fails=True))
                self.assertIn("摘录", self.save("duplicate", batch, fails=True))
        self.assertEqual(self.call("export", *TASK), before)
        self.assertEqual(self.call("view", *TASK, *TODAY)["最近轮次"], "before")
        later = dict(first, observed_at="2026-12-18T02:00:00.000001Z")
        self.save("distinct", receipt(items=[first, later]))
        rows = self.call("export", *TASK)["events"][-1]["rows"]
        self.assertEqual({r["observed_at"] for r in rows},
                         {first["observed_at"], "2026-12-18T02:00:00.000001+00:00"})
        self.call("forget", *TASK, "--note", NOTE)
        self.assertNotIn(NOTE, json.dumps(self.call("export", *TASK)))

    def test_manual_observation_must_have_a_replayable_local_day(self):
        self.save("before", [dict(BASE, observed_at="2026-12-17T16:00:00Z")])
        before = self.call("export", *TASK)
        for stamp in ("9999-12-31T23:30:00Z", "0001-01-01T00:00:00+12:00"):
            with self.subTest(stamp=stamp):
                self.assertIn("东八区", self.save("invalid", [dict(BASE, observed_at=stamp)], fails=True))
        self.assertEqual(self.call("export", *TASK), before)
        self.call("forget", *TASK, "--before", TODAY[1])
        self.assertEqual(self.call("view", *TASK, *TODAY)["候选"][NOTE]["最近见到"], TODAY[1])

    def test_only_the_local_day_needs_to_fit_in_the_calendar(self):
        for stamp, day in (("0001-01-01T00:00:00+08:00", "0001-01-01"),
                           ("0001-01-01T04:00:00+12:00", "0001-01-01"),
                           ("9999-12-31T15:59:59.999999Z", "9999-12-31")):
            with self.subTest(stamp=stamp):
                self.save("edge", [dict(BASE, observed_at=stamp)])
                backup = self.call("export", *TASK)
                self.call("forget", *TASK, "--all")
                self.call("import", *TASK, data=backup)
                self.assertEqual(self.call("view", *TASK, *TODAY)["候选"][NOTE]["最近见到"], day)
                self.call("forget", *TASK, "--all")

    def test_old_split_annotations_on_the_same_excerpt_can_be_recovered(self):
        # Different receipts may cite the same text. v1 could also produce both rows in
        # one receipt when two timestamp spellings normalized to the same observation.
        self.save("a", {"schema": "rent-batch/1", "results": [receipt(), receipt()],
                        "facts": [{"ref": [0, 0], "role": "owner"}, {"ref": [1, 0], "rent": 6000}]})
        saved = self.call("export", *TASK)
        run = saved["events"][0]
        first, second = run["coverage"]
        first["refs"] = sorted(first["refs"] + second["refs"])
        run["coverage"] = [first]
        self.call("import", "--task", "old", data=saved, fails=True)
        run["rules"] = "xhs-rent/1"
        self.call("import", "--task", "old", data=saved)
        self.assertEqual(self.call("export", "--task", "old"), saved)
        note = self.call("view", "--task", "old", *TODAY)["候选"][NOTE]
        self.assertEqual((note["role"], note["rent"]), ("owner", 6000))
        self.call("forget", "--task", "old", "--note", NOTE)
        self.assertNotIn(NOTE, json.dumps(self.call("export", "--task", "old")))

    def test_import_requires_all_receipt_observations_to_be_referenced(self):
        self.save("a", receipt())
        saved = self.call("export", *TASK)
        for rules in ("xhs-rent/1", "xhs-rent/2"):
            for remove_entry in (False, True):
                with self.subTest(rules=rules, remove_entry=remove_entry):
                    invalid = deepcopy(saved)
                    run = invalid["events"][0]
                    run["rules"] = rules
                    if remove_entry:
                        run["coverage"].clear()
                    else:
                        run["coverage"][0]["refs"].clear()
                    self.call("import", "--task", "copy", data=invalid, fails=True)
        self.call("import", "--task", "copy", data=saved)

    def test_search_range_survives_export_until_sample_changes(self):
        material = {"action": "search", "query": "不保留搜索词", "limit": 2,
                    "observed_at": "2026-12-18T10:00:00+08:00",
                    "attempts": [{"via": "host.browser", "result": "ok", "parts": ["results"],
                                  "items": [{"url": "/explore/" + key, "excerpt": "示例房源"}
                                            for key in (NOTE, OTHER)]}]}
        result = self.run_json(SOURCE / "xhs_source.py", "normalize", data=material)
        ranked = self.call("rank", *TODAY, data=result)
        self.assertEqual(ranked["覆盖"]["动作"][0]["range"]["stop_reason"], "user_limit")
        self.save("a", result)
        saved = self.call("export", *TASK)
        self.assertNotIn(material["query"], json.dumps(saved, ensure_ascii=False))
        self.call("import", "--task", "copy", data=saved)
        self.assertEqual(saved, self.call("export", "--task", "copy"))
        saved["events"][0]["coverage"][0]["range"]["returned"] = 1
        self.call("import", "--task", "bad", data=saved, fails=True)
        self.call("forget", *TASK, "--note", NOTE)
        remaining = self.call("export", *TASK)
        self.assertNotIn("range", remaining["events"][0]["coverage"][0])
        self.call("import", "--task", "after", data=remaining)

    def test_price_evidence_cannot_prove_role_or_override_takeover(self):
        reply = {"url": BASE["url"], "scope": "author_reply", "date": "2026-12-17",
                 "evidence": "降到5400元", "rent": 5400}
        missing = self.call("rank", *TODAY, data=[dict(BASE, evidence=""), reply])
        self.assertTrue(missing["分组"]["待核"])
        takeover = self.call("rank", *TODAY, data=[dict(BASE, contract="takeover"),
                                                   reply, dict(reply, rent=5500)])
        self.assertIn("需承接旧约", takeover["分组"]["排除"][0]["reasons"])

    def test_delta_replay_feedback_and_isolation(self):
        self.save("r1", [BASE], "--budget", "5600", via_agent=True)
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
        path = FIXTURES / "xhs-out-of-order.json"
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
        cumulative = []
        for fact in ("r1-facts.json", "r2-facts.json", "r3-facts.json"):
            data = json.loads((SCENARIO / fact).read_text(encoding="utf-8"))
            cumulative.extend(data)
            self.save(fact[:2], data, "--budget", "5600", ACCEPT)
        report = self.call("view", *TASK, *TODAY)
        self.assertEqual(report["候选"]["dc0000000000000000000001"]["monthly_total"], 5500)
        self.assertEqual(report["候选"]["dc0000000000000000000002"]["group"], "租客引荐")
        self.assertEqual(report["规则排除"]["dc0000000000000000000006"]["status"], "gone")
        # Without that sentence the same evidence keeps owner leads and drops the referral.
        default = self.call("rank", *TODAY, "--budget", "5600", data=cumulative)["分组"]
        self.assertNotIn("租客引荐", default)
        self.assertIn("dc0000000000000000000002", {r["path"][-24:] for r in default["排除"]})
        self.assertEqual([r["path"][-2:] for r in default["优先询问"]], ["01"])

    def test_source_failures_are_not_empty_and_keep_history(self):
        self.save("first", [CHEAPER])
        failures = json.loads((FIXTURES / "xhs-failures.json").read_text(encoding="utf-8"))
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
        def render(command, index):
            return subprocess.check_output([sys.executable, "-B", str(SCENARIO / "replay.py"),
                                            command, str(index)], cwd=self.tmp, text=True)

        cumulative = []
        self.assertNotIn("{{", render("prompt", 4))
        for index, detail_count in enumerate([5, 4, 1], 1):
            raw = (SCENARIO / f"r{index}-receipts.json").read_text(encoding="utf-8").strip()
            prompt = render("prompt", index)
            self.assertEqual(prompt.count(raw), 1)
            self.assertNotIn("{{", prompt)
            cumulative.extend(json.loads((SCENARIO / f"r{index}-facts.json").read_text()))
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
        raw = (FIXTURES / "furniture.json").read_text(encoding="utf-8")
        for r in json.loads(raw):
            result = self.run_json(SOURCE / "xhs_source.py", "validate", data=r)
            self.assertEqual(result["items"], r["items"])

    def test_decisions_from_incremental_receipts_with_user_feedback(self):
        def batch(round_id, facts):
            path = SCENARIO / f"r{round_id}-receipts.json"
            return {"schema": "rent-batch/1", "results": json.loads(path.read_text()), "facts": facts}

        def offer(index, role, rent, fees, **extra):
            return dict(ref=[index, 0], status="offer", role=role, rent=rent, fees=fees,
                        community=BASE["community"], layout="两房", **extra)

        first = self.call("track", *TASK, "--today", "2026-12-15", "--run", "one", ACCEPT,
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

    def test_new_tasks_are_owner_only_and_modes_switch_only_on_request(self):
        rank = self.call("rank", *TODAY, data=[BASE, REFERRAL])
        self.assertNotIn("租客引荐", rank["分组"])
        self.assertEqual(self.call("rank", *TODAY, ACCEPT, data=[BASE, REFERRAL])["分组"]["租客引荐"][0]
                         ["path"], REFERRAL["url"])
        self.call("rank", ACCEPT, "--owner-only", data=[], fails=True)
        first = self.save("a", [BASE, REFERRAL])
        self.assertFalse(first["条件"]["referrals"])
        groups = {r["id"]: (r["group"], r["reasons"]) for r in first["变化"]}
        self.assertEqual(groups[NOTE][0], "优先询问")
        self.assertEqual(groups[OTHER], ("排除", ["租客转租或引荐，默认只看业主本人"]))
        accepted = self.save("b", [], ACCEPT)
        self.assertEqual(accepted["条件调整"], {"referrals": [False, True]})
        self.assertEqual([(r["id"], r["变化"], r["group"]) for r in accepted["变化"]],
                         [(OTHER, ["筛选条件变化"], "租客引荐")])
        self.assertTrue(self.save("c", [])["条件"]["referrals"])
        self.call("feedback", *TASK, *TODAY, "--note", OTHER, "--action", "contacted")
        self.call("feedback", *TASK, *TODAY, "--note", NOTE, "--action", "rejected", "--reason", "托管")
        self.call("link", *TASK, *TODAY, NOTE, OTHER, "--relation", "different")
        owner_only = self.save("d", [], "--owner-only")
        self.assertEqual(owner_only["条件调整"], {"referrals": [True, False]})
        self.assertEqual(owner_only["变化"][0]["follow_up"], "contacted")
        view = self.call("view", *TASK, *TODAY, "--note", OTHER)
        self.assertEqual(view["规则排除"][OTHER]["follow_up"], "contacted")
        self.assertEqual([h["判断"][0] for h in view["历史"]], ["排除", "租客引荐", "租客引荐", "排除"])
        self.assertEqual([e["action"] for e in view["跟进"]], ["contacted"])
        self.assertEqual(len(view["关联"]), 1)
        self.assertEqual(self.call("view", *TASK, *TODAY)["用户排除"][NOTE]["reason"], "托管")
        self.save("e", [], ACCEPT)
        self.assertFalse(self.save("f", [], "--reset-filters")["条件"]["referrals"])
        exported = self.call("export", *TASK)
        self.call("import", "--task", "copy", data=exported)
        self.assertEqual(exported, self.call("export", "--task", "copy"))

    def test_records_saved_before_owner_only_default_keep_their_judgment(self):
        self.save("a", [BASE, REFERRAL], ACCEPT)
        self.call("feedback", *TASK, *TODAY, "--note", OTHER, "--action", "contacted")
        current = self.call("export", *TASK)
        # Earlier versions stored no referral choice and always accepted tenant referrals.
        for event in current["events"]:
            if event["type"] == "run":
                event["rules"] = "xhs-rent/1"
                del event["criteria"]["referrals"]
        task = self.home / "default/xhs-rent/大冲.jsonl"
        task.write_text("".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n"
                                for e in current["events"]), encoding="utf-8")
        self.assertEqual(self.call("export", *TASK), current)
        self.call("import", "--task", "old", data=current)
        before = self.call("view", *TASK, *TODAY)
        self.assertEqual(before, self.call("view", "--task", "old", *TODAY))
        self.assertTrue(before["条件"]["referrals"])
        self.assertEqual(before["候选"][OTHER]["group"], "租客引荐")
        self.assertEqual(before["候选"][OTHER]["follow_up"], "contacted")
        kept = self.save("b", [])
        self.assertEqual((kept["条件"]["referrals"], kept["条件调整"], kept["变化"]), (True, {}, []))
        switched = self.save("c", [], "--owner-only")
        self.assertEqual(switched["条件调整"], {"referrals": [True, False]})
        after = self.call("view", *TASK, *TODAY, "--note", OTHER)
        self.assertEqual(after["规则排除"][OTHER]["follow_up"], "contacted")
        self.assertEqual(len(after["历史"]), 3)

    def test_only_legacy_runs_can_omit_the_referral_choice(self):
        self.save("a", [BASE], ACCEPT)
        saved = self.call("export", *TASK)
        for rules, field in (("xhs-rent/1", "budget"), ("xhs-rent/2", "budget"),
                             ("xhs-rent/2", "referrals")):
            with self.subTest(rules=rules, field=field):
                invalid = deepcopy(saved)
                run = invalid["events"][0]
                run["rules"] = rules
                del run["criteria"][field]
                self.call("import", "--task", "copy", data=invalid, fails=True)
        self.call("import", "--task", "copy", data=saved)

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

    def test_forgetting_the_only_note_cannot_restore_superseded_filters(self):
        self.save("a", [], "--budget", "7000", ACCEPT)
        saved = self.save("b", receipt(), "--budget", "5000", "--owner-only")
        self.call("feedback", *TASK, *TODAY, "--note", NOTE, "--action", "rejected", "--reason", "太远")
        self.call("forget", *TASK, "--note", NOTE)
        view = self.call("view", *TASK, *TODAY)
        self.assertEqual((view["最近轮次"], view["条件"]), ("b", saved["条件"]))
        self.assertEqual(view["上轮覆盖"]["动作"], [])
        self.assertIn("无法核对", view["上轮覆盖"]["说明"])
        backup = self.call("export", *TASK)
        for deleted in (NOTE, "作者自称业主出租", "太远"):
            self.assertNotIn(deleted, json.dumps(backup, ensure_ascii=False))
        self.call("import", "--task", "copy", data=backup)
        self.assertEqual(view, self.call("view", "--task", "copy", *TODAY))
        # A stale retry must neither recreate the forgotten note nor change the filters.
        self.save("b", receipt(), fails=True)
        self.assertTrue(self.save("b", [])["重复导入"])
        next_run = self.save("c", [dict(REFERRAL, rent=6100)])
        self.assertEqual(next_run["条件"], saved["条件"])
        self.assertEqual(next_run["变化"][0]["group"], "排除")

    def test_retained_empty_search_does_not_describe_an_erased_round(self):
        empty = next(r for r in json.loads((FIXTURES / "xhs-failures.json").read_text())
                     if r["status"] == "empty")
        hit = dict(empty, status="ok", attempts=[{"via": "host.browser", "result": "ok"}],
                   items=[dict(receipt()["items"][0], scope="card")])
        self.save("a", {"schema": "rent-batch/1", "results": [empty, hit]})
        self.call("forget", *TASK, "--note", NOTE)
        self.call("import", "--task", "copy", data=self.call("export", *TASK))
        for args in (TASK, ("--task", "copy")):
            self.assertIn("无法确认整轮", self.call("view", *args, *TODAY)["上轮覆盖"]["说明"])

    def test_first_run_filters_survive_note_erasure_but_can_be_cleared(self):
        saved = self.save("a", [BASE], "--budget", "5400", "--layout", "两房", ACCEPT)
        for _ in range(2):
            self.call("forget", *TASK, "--note", NOTE)
        self.assertEqual(self.call("view", *TASK, *TODAY)["条件"], saved["条件"])
        self.call("forget", *TASK, "--before", TODAY[1])
        self.assertEqual(self.call("view", *TASK, *TODAY)["条件"], saved["条件"])
        self.call("forget", *TASK, "--before", "2026-12-19")
        self.call("view", *TASK, fails=True)

    def test_expiry_after_erasure_keeps_backdated_filter_changes(self):
        self.call("track", *TASK, "--today", "2026-12-19", "--run", "a",
                  "--budget", "7000", ACCEPT, data=[BASE])
        saved = self.save("b", [BASE], "--budget", "5000", "--owner-only")
        self.call("forget", *TASK, "--note", NOTE)
        self.call("forget", *TASK, "--before", "2026-12-19")
        self.assertEqual(self.call("view", *TASK, *TODAY)["条件"], saved["条件"])
        self.save("b", [BASE], fails=True)
        self.assertEqual(self.save("c", [REFERRAL])["变化"][0]["group"], "排除")

    def test_expiry_clears_unobserved_targets_from_a_retained_filter_snapshot(self):
        failed = [r for r in json.loads((FIXTURES / "xhs-failures.json").read_text(encoding="utf-8"))
                  if r["status"] in ("failed", "not_attempted")]
        self.call("track", *TASK, "--today", "2026-12-19", "--run", "a",
                  "--budget", "7000", ACCEPT, data=[])
        saved = self.save("b", [receipt(), *failed], "--budget", "5000", "--owner-only")
        self.call("forget", *TASK, "--note", NOTE)
        self.assertEqual(len(self.call("view", *TASK, *TODAY)["上轮覆盖"]["动作"]), 2)
        self.call("forget", *TASK, "--before", "2026-12-19")
        view = self.call("view", *TASK, *TODAY)
        self.assertEqual((view["条件"], view["上轮覆盖"]["动作"]), (saved["条件"], []))
        backup = self.call("export", *TASK)
        for entry in failed:
            self.assertNotIn(entry["input"]["key"].split(":")[-1], json.dumps(backup))
        self.call("import", "--task", "copy", data=backup)
        self.assertEqual(self.call("view", "--task", "copy", *TODAY), view)

    def test_expiry_keeps_failures_for_active_notes_without_reviving_expired_ones(self):
        failed = next(r for r in json.loads((FIXTURES / "xhs-failures.json").read_text(encoding="utf-8"))
                      if r["status"] == "failed")

        def failure(ident):
            return dict(failed, input={"key": "xiaohongshu:note:" + ident})

        self.save("a", [failure(NOTE), failure(OTHER)])
        self.save("b", [BASE, dict(BASE, url="/explore/" + OTHER)])
        self.call("feedback", *TASK, "--today", "2026-12-19", "--note", NOTE, "--action", "contacted")
        self.call("track", *TASK, "--today", "2026-12-19", "--run", "c", data=failure(OTHER))
        self.call("forget", *TASK, "--before", "2026-12-19")
        backup = self.call("export", *TASK)
        self.assertNotIn(OTHER, json.dumps(backup))
        self.assertEqual([c["target"] for e in backup["events"] for c in e.get("coverage", [])], [NOTE])


if __name__ == "__main__":
    unittest.main()
