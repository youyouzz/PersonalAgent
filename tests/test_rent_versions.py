"""Replay a synthetic rental task saved before the withdrawal-card rule changed."""

import copy
import json
import unittest

from core.receipts import fingerprint

if __package__:
    from . import test_replay as replay
else:
    import test_replay as replay


NOTE, OTHER, TASK, TODAY = replay.NOTE, replay.OTHER, replay.TASK, replay.TODAY
ORIGINAL = ["优先询问", ["本人自述，尚未核实产权、是否仍在租及实际签约方"]]
CURRENT = ["待核", ["卡片显示已租，需复查详情"]]


def legacy_backup():
    """The v1 export in its original observation order, independent of today's evaluator.

    On the 16th the card said the flat was taken. The reply on the 17th only gave
    the fee. Version 1 treated that reply as fresher evidence of availability.
    """
    row = {"id": NOTE, "scope": "detail", "detail": True, "caution": False, "correction": False,
           "related": "", "status": "unknown", "role": "unknown", "contract": "unknown",
           "payee": "unknown", "community": "", "layout": "", "rent": None, "fees": None,
           "available": None, "episode": None, "observed_at": None, "via": ["manual"]}
    offer = dict(row, **{k: v for k, v in replay.BASE.items() if k != "url"})
    fees = dict(row, scope="author_reply", fees=100, date="2026-12-17", evidence="管理费每月100元")
    gone = dict(row, scope="card", detail=False, status="gone", date="2026-12-16", evidence="卡片标注已租出")
    event = {"schema": "rent-event/1", "day": TODAY[1]}
    run = dict(event, type="run", run="old", rules="xhs-rent/1", coverage=[],
               criteria={"community": offer["community"], "budget": None, "layout": None,
                         "move_in": None, "days": 30, "referrals": False},
               rows=[fees, dict(offer, id=OTHER), offer, gone],
               decisions={key: copy.deepcopy(ORIGINAL) for key in (NOTE, OTHER)})
    contacted = dict(event, type="feedback", note=NOTE, episode=None, action="contacted", reason="")
    rejected = dict(event, type="feedback", note=OTHER, episode=None, action="rejected", reason="通勤太远")
    return {"schema": "rent-export/1", "events": [run, contacted, rejected]}


class RentalVersionTest(replay.CliTestCase):
    # Reuse the CLI harness without inheriting the other test module's cases.
    call = replay.RentalReplayTest.call
    run_json = replay.RentalReplayTest.run_json
    save = replay.RentalReplayTest.save

    def write_legacy(self, backup):
        path = self.home / "default" / "xhs-rent" / (TASK[1] + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in backup["events"]),
                        encoding="utf-8")
        return path

    def check_history(self, task, *, mixed):
        view = self.call("view", *task, *TODAY, "--note", NOTE)
        note = view["候选"][NOTE]
        self.assertEqual([note["group"], note["reasons"]], CURRENT)
        self.assertEqual(note["follow_up"], "contacted")
        expected = [("old", "xhs-rent/1", ORIGINAL)]
        if mixed:
            expected.append(("new", "xhs-rent/2", CURRENT))
        self.assertEqual([(h["轮次"], h["规则版本"], h["判断"]) for h in view["历史"]], expected)
        self.assertEqual([e["action"] for e in view["跟进"]], ["contacted"])

    def test_local_read_and_export_do_not_rewrite_the_old_task(self):
        backup = legacy_backup()
        path = self.write_legacy(backup)
        original = path.read_bytes(), path.stat().st_mtime_ns
        self.check_history(TASK, mixed=False)
        self.assertEqual(self.call("export", *TASK), backup)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), original)
        self.save("new", [])
        self.check_history(TASK, mixed=True)
        self.assertEqual(self.call("export", *TASK)["events"][:-1], backup["events"])

    def test_local_records_keep_criteria_separate_from_evidence_and_projections(self):
        self.save("first", [replay.BASE], "--budget", "7000", replay.ACCEPT)
        self.save("second", [replay.CHEAPER])
        self.save("third", [], "--budget", "5000", "--owner-only")
        path = self.home / "default" / "xhs-rent" / (TASK[1] + ".jsonl")

        def entries():
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        before = entries()
        self.assertEqual([e["type"] for e in before], [
            "criteria", "observations", "projection", "observations", "projection",
            "criteria", "observations", "projection"])
        filters = [e for e in before if e["type"] == "criteria"]
        self.assertEqual([e["criteria"]["budget"] for e in filters], [7000, 5000])
        for entry in before:
            self.assertEqual("rows" in entry, entry["type"] == "observations")
            self.assertEqual("criteria" in entry, entry["type"] == "criteria")
            self.assertEqual("decisions" in entry, entry["type"] == "projection")
        self.call("forget", *TASK, "--note", NOTE)
        self.assertNotIn(NOTE, path.read_text(encoding="utf-8"))
        self.assertEqual([e for e in entries() if e["type"] == "criteria"], filters)
        self.assertEqual(self.call("view", *TASK, *TODAY)["条件"], filters[-1]["criteria"])

    def test_incomplete_or_crossed_records_are_never_repaired_by_appending(self):
        self.save("first", [replay.BASE])
        path = self.home / "default" / "xhs-rent" / (TASK[1] + ".jsonl")
        filters, observations, projection = map(json.loads, path.read_text(encoding="utf-8").splitlines())
        for events in ([filters], [filters, observations], [observations, projection],
                       [filters, observations, dict(projection, run="other")],
                       [filters, dict(observations, day="2026-12-17"), projection]):
            raw = "".join(json.dumps(e) + "\n" for e in events)
            path.write_text(raw, encoding="utf-8")
            self.call("export", *TASK, fails=True)
            self.save("next", [], fails=True)
            self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_missing_filter_change_cannot_silently_restore_prior_preferences(self):
        self.save("a", [replay.BASE], "--budget", "7000", replay.ACCEPT)
        self.save("b", [], "--budget", "6500", "--owner-only")
        path = self.home / "default" / "xhs-rent" / (TASK[1] + ".jsonl")
        log = list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
        partial = copy.deepcopy(log)
        del partial[3]["criteria"]["referrals"]
        for changed in (log[:3] + log[4:], partial):
            raw = "".join(json.dumps(e) + "\n" for e in changed)
            path.write_text(raw, encoding="utf-8")
            self.call("view", *TASK, *TODAY, fails=True)
            self.save("c", [replay.REFERRAL], fails=True)
            self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_normalized_retry_and_portable_event_count(self):
        self.save("a", [], "--layout", " 两房 ")
        self.assertTrue(self.save("a", [], "--layout", " 两房 ")["重复导入"])
        backup = self.call("export", *TASK)
        self.assertEqual(self.call("import", "--task", "copy", data=backup)["事件数"], 1)
        del backup["events"][0]["criteria"]["referrals"]
        self.call("import", "--task", "missing", data=backup, fails=True)

    def test_historical_readers_and_partial_attempts_are_replay_only(self):
        self.save("old", replay.receipt())
        original = self.call("export", *TASK)
        for name, paths in (("oldmcp", ["mcp"]), ("oldcli", ["agent-reach", "opencli"]),
                            ("oldparts", ["host.browser", "host.vision"])):
            backup = copy.deepcopy(original)
            run = backup["events"][0]
            run["rules"] = "xhs-rent/1"
            entry, row = run["coverage"][0], run["rows"][0]
            entry["via"] = row["via"] = paths
            entry["refs"] = [fingerprint(row)]
            entry["attempts"][0]["via"] = paths[0]
            if name == "oldparts":
                entry.update(status="ok", missing=[])
                entry["attempts"].append({"via": "host.vision", "result": "partial"})
            task = ("--task", name)
            self.call("import", *task, data=backup)
            self.assertEqual(self.call("export", *task), backup)
            self.call("track", *task, *TODAY, "--run", "next", data=[])
            self.assertEqual(len(self.call("view", *task, *TODAY, "--note", NOTE)["历史"]), 2)
            self.call("forget", *task, "--note", NOTE)
            self.assertNotIn(NOTE, json.dumps(self.call("export", *task)))
            if name != "oldparts":
                run["rules"] = "xhs-rent/2"
                self.call("import", "--task", "invalid", data=backup, fails=True)

    def test_legacy_split_facts_keep_the_original_range_and_both_references(self):
        # v1 normalized two spellings of the same time after counting the excerpts.
        self.save("old", {"schema": "rent-batch/1", "results": [replay.receipt(), replay.receipt()],
                          "facts": [{"ref": [0, 0], "role": "owner"}, {"ref": [1, 0], "rent": 6000}]})
        backup = self.call("export", *TASK)
        run = backup["events"][0]
        run["rules"] = "xhs-rent/1"
        paths = ["host.browser", "host.vision"]
        for row in run["rows"]:
            row["via"] = paths
        run["rows"].sort(key=fingerprint)
        run["coverage"] = [dict(run["coverage"][0], via=paths, status="ok", missing=[],
                                attempts=[{"via": path, "result": "partial"} for path in paths],
                                refs=list(map(fingerprint, run["rows"])),
                                range={"returned": 2, "stop_reason": "unknown"})]
        path = self.write_legacy(backup)
        original = path.read_bytes()
        note = self.call("view", *TASK, *TODAY)["候选"][NOTE]
        self.assertEqual((note["role"], note["rent"]), ("owner", 6000))
        self.assertEqual(self.call("export", *TASK), backup)
        self.assertEqual(path.read_bytes(), original)
        self.save("new", [])
        mixed = self.call("export", *TASK)
        self.assertEqual(mixed["events"][0], run)
        self.call("import", "--task", "copy", data=mixed)
        self.assertEqual(self.call("export", "--task", "copy"), mixed)
        self.call("forget", *TASK, "--note", NOTE)
        self.assertNotIn(NOTE, json.dumps(self.call("export", *TASK)))
        for count in (1, 3):
            run["coverage"][0]["range"]["returned"] = count
            self.call("import", "--task", "invalid", data=backup, fails=True)

    def test_import_append_mixed_export_and_forget_keep_original_judgments(self):
        backup = legacy_backup()
        self.call("import", *TASK, data=backup)
        self.assertEqual(self.call("export", *TASK), backup)
        self.check_history(TASK, mixed=False)
        self.save("new", [])
        mixed = self.call("export", *TASK)
        self.assertEqual(mixed["events"][:-1], backup["events"])
        self.assertEqual(mixed["events"][-1]["rules"], "xhs-rent/2")
        self.assertEqual(mixed["events"][-1]["decisions"][NOTE], CURRENT)
        forged = copy.deepcopy(mixed)
        forged["events"][-1]["decisions"][NOTE] = ORIGINAL
        self.call("import", "--task", "copy", data=forged, fails=True)
        self.call("import", "--task", "copy", data=mixed)
        self.assertEqual(self.call("export", "--task", "copy"), mixed)
        self.check_history(("--task", "copy"), mixed=True)
        rejected = self.call("view", "--task", "copy", *TODAY)["用户排除"][OTHER]
        self.assertEqual((rejected["follow_up"], rejected["reason"]), ("rejected", "通勤太远"))
        self.call("forget", "--task", "copy", "--note", OTHER)
        cleaned = self.call("export", "--task", "copy")
        for forgotten in (OTHER, "通勤太远"):
            self.assertNotIn(forgotten, json.dumps(cleaned, ensure_ascii=False))
        self.call("import", "--task", "clean", data=cleaned)
        self.check_history(("--task", "clean"), mixed=True)

    def test_unknown_rules_and_mislabelled_judgments_cannot_be_replayed(self):
        for rules, judgment in (("xhs-rent/999", ORIGINAL), ("xhs-rent/1", CURRENT),
                                ("xhs-rent/2", ORIGINAL)):
            with self.subTest(rules=rules, judgment=judgment):
                bad = legacy_backup()
                bad["events"][0]["rules"] = rules
                bad["events"][0]["decisions"][NOTE] = judgment
                self.call("import", "--task", "copy", data=bad, fails=True)
                path = self.write_legacy(bad)
                original = path.read_bytes()
                self.call("view", *TASK, *TODAY, "--note", NOTE, fails=True)
                self.call("export", *TASK, fails=True)
                self.save("new", [], fails=True)
                self.assertEqual(path.read_bytes(), original)
        self.call("import", "--task", "copy", data=legacy_backup())


if __name__ == "__main__":
    unittest.main()
