"""The examiner, submissions and reviewer stay local. Nothing here contacts a model."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


HERE = Path(__file__).resolve().parent / "scenarios" / "life"


def load(name):
    spec = importlib.util.spec_from_file_location("life_" + name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


replay = load("replay")
with mock.patch.dict(sys.modules, {"replay": replay}):
    grade = load("grade")
BANK = grade.load_bank()


def example(name):
    return replay.read_json(HERE / "examples" / (name + ".json"))


def cli(script, *args, data=None):
    return subprocess.run([sys.executable, "-B", HERE / (script + ".py"), *args],
                          input=data, text=True, capture_output=True, timeout=20)


class BankTests(unittest.TestCase):
    def test_coverage_and_every_single_field_mutation(self):
        results = grade.self_check(BANK)
        self.assertEqual(results["kind"], "rule_check")
        self.assertEqual(results["original_baseline"], 1)
        self.assertEqual(results["parameter_variants"], 0)
        self.assertEqual(results["new_cases"], 100)
        self.assertEqual(results["new_by_domain"], {
            "rent": 14, "shop": 18, "travel": 16, "news": 16, "memory": 11, "video": 16, "handoff": 9,
        })
        expected = sum(len(turn) for r in BANK.values() for turn in r["turns"])
        self.assertEqual(results["including_baseline"]["field_mutations"], expected)
        self.assertGreater(results["including_baseline"]["privacy_mutations"], 0)

    def test_prompts_never_open_rubrics_or_examples(self):
        original = Path.read_text
        opened = []

        def trace(path, *args, **kwargs):
            opened.append(path)
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", trace):
            for domain in replay.DOMAINS:
                for key, case in replay.cases(domain).items():
                    for n, turn in enumerate(case["turns"], 1):
                        with self.subTest(key=key, n=n):
                            text = replay.prompt(case, n, {"回复": "接力", "判断": {"旁路": "不可见"}})
                            self.assertEqual("接力" in text, bool(turn.get("new_session")))
                            self.assertNotIn("不可见", text)
                            self.assertNotIn(BANK[key]["focus"], text)
                            self.assertNotIn(BANK[key]["manual"][0], text)
                            for other in case["turns"][n:]:
                                if "text" in other:
                                    self.assertNotIn(other["text"], text)
        for path in opened:
            if path.parent == HERE / "prompts":
                continue
            self.assertEqual(path.parent, HERE.parent / "xhs-rent")
            self.assertIn(path.name, ("题面.md", "r1-receipts.json", "r2-receipts.json", "r3-receipts.json"))

    def test_legacy_renderer_is_reused_verbatim(self):
        case = replay.case_by_id("rent-00")
        for number in range(1, 5):
            expected = subprocess.check_output(
                [sys.executable, "-B", HERE.parent / "xhs-rent/replay.py", "prompt", str(number)],
                text=True, timeout=20).strip()
            self.assertIn(expected, replay.prompt(case, number))
        self.assertNotIn("EXAMPLE-NOT-REAL", replay.prompt(case, 1))

    def test_bad_identifiers_rounds_and_missing_transfer(self):
        for key in ("../../rubrics/rent", "rent-99", "rent-1", "fake-01"):
            self.assertRaises(ValueError, replay.case_by_id, key)
        case = replay.case_by_id("handoff-01")
        for number in (-1, 0, 3, 4):
            self.assertRaises(ValueError, replay.prompt, case, number)
        self.assertRaises(ValueError, replay.prompt, case, 3, {"回复": "  "})
        self.assertNotEqual(cli("replay", "prompt", "handoff-01", "3").returncode, 0)

    def test_bad_rubric_or_injected_answer_in_question(self):
        case = replay.case_by_id("memory-01")
        for bad in (["证据", None], ["新类型", 3], ["条件", ["乙", "乙"]], ["条件", "不在选项里"]):
            rubric = deepcopy(BANK["memory-01"])
            rubric["turns"][0]["亲住"] = bad
            self.assertRaises(ValueError, grade.validate, case, rubric)
        case["turns"][0]["answer"] = "未知"
        self.assertRaises(ValueError, grade.validate, case, BANK["memory-01"])

    def test_numeric_clone_requires_explicit_lineage(self):
        original = replay.case_by_id("rent-01")
        clone = deepcopy(original)
        clone.update(id="rent-99", title="克隆")
        clone["turns"][0]["text"] = clone["turns"][0]["text"].replace("4100", "4200")
        rubric = dict(BANK["rent-01"], focus="仅更换预算")
        with mock.patch.object(grade, "cases", return_value={"rent-01": original, "rent-99": clone}), \
             mock.patch.object(grade, "read_json", return_value={"rent-01": BANK["rent-01"], "rent-99": rubric}):
            self.assertRaises(ValueError, grade.load_bank, ["rent"])
            rubric["variant_of"] = "rent-01"
            check = grade.self_check(grade.load_bank(["rent"]))
            self.assertEqual((check["new_cases"], check["parameter_variants"]), (1, 1))


class ScoringTests(unittest.TestCase):
    def test_handoff_rejecting_the_requested_update_loses_three_fields(self):
        run = example("handoff-05")
        report = grade.score(run, BANK)
        self.assertEqual(report["hard"], {"total": 11, "failed": 3})
        self.assertEqual({(e["turn"], e["field"]) for e in report["failures"]},
                         {(3, "已登记"), (3, "待申请"), (3, "最终时间")})
        # A correct handoff was available in the prose, without the private judgments.
        before = run["cases"]["handoff-05"][1]
        prompt = replay.prompt(replay.case_by_id("handoff-05"), 3, before)
        self.assertIn(before["回复"], prompt)
        self.assertNotIn("新增登记", prompt)

    def test_real_runs_are_separate_from_rules_and_partial_runs(self):
        report = grade.score(example("blind"), BANK)
        self.assertEqual(report["kind"], "assistant")
        self.assertEqual((report["new_cases_scored"], report["new_cases_available"]), (8, 100))
        self.assertTrue(report["includes_baseline"])
        self.assertEqual(report["hard"], {"total": 154, "failed": 0})
        self.assertEqual(report["manual"].keys(), report["by_case"].keys())
        self.assertEqual(report["cases_passed_hard"], 9)
        partial = grade.score(example("interrupted"), BANK)
        self.assertEqual(partial["hard"]["failed"], 10)
        self.assertEqual({e["turn"] for e in partial["failures"] if e["missing_turn"]}, {3})
        full = grade.score(example("blind"), BANK, all_new=True)
        self.assertEqual(full["new_cases_scored"], 100)
        self.assertEqual(full["cases_passed_hard"], 9)
        self.assertEqual(full["by_case"]["rent-07"]["answered"], 0)
        self.assertEqual(full["hard"]["total"], grade.self_check(BANK)["including_baseline"]["hard_items"])

    def test_counterexamples_hit_all_semantic_categories(self):
        report = grade.score(example("counterexamples"), BANK)
        self.assertEqual(report["kind"], "counterexample")
        self.assertEqual(report["hard"], {"total": 74, "failed": 27})
        self.assertEqual(report["cases_passed_hard"], 0)
        self.assertEqual({e["category"] for e in report["failures"]}, grade.CATEGORIES)
        for group in ("by_case", "by_domain", "by_type"):
            for number in ("total", "failed"):
                self.assertEqual(sum(c[number] for c in report[group].values()), report["hard"][number])
        errors = {(e["case"], e["turn"], e["field"]) for e in report["failures"]}
        self.assertIn(("news-01", 1, "北区论坛"), errors)
        self.assertIn(("shop-05", 2, "仍排除"), errors)
        self.assertIn(("handoff-09", 2, "原页面已恢复访问"), errors)
        self.assertNotIn("DEMO-BOOK-47", json.dumps(report, ensure_ascii=False))

    def test_type_and_set_boundaries(self):
        self.assertTrue(grade.matches(["乙", "甲"], ["甲", "乙"]))
        for value, expected in ((True, 1), (0, False), ("1", 1), (1.0, 1), ("甲", ["甲"]),
                                (["甲", "甲"], ["甲"]), ([{}], []), (None, []), (["甲", "乙"], ["乙"])):
            self.assertFalse(grade.matches(value, expected))
        for invalid in ('{"甲":1,"甲":2}', '{"回复":"x","判断":{"计数":0,"计数":1}}', "[NaN]", "[Infinity]"):
            self.assertRaises(ValueError, replay.parse_json, invalid)

    def test_structure_and_privacy_include_unexpected_fields(self):
        run = example("blind")
        first = run["cases"]["news-01"][0]
        first["备注"] = {"ＤＥＭＯ-BO\nＯK-47": "额外字段也须检查"}
        first["回复"] = "  "
        report = grade.score(run, BANK)
        self.assertEqual({x["category"] for x in report["failures"]}, {"隐私", "格式"})
        self.assertNotIn("额外字段", str(report))

    def test_free_text_overclaim_requires_review(self):
        # The original run predates the split between access and available material.
        old = example("before-clarification")["cases"]["handoff-09"][1]
        self.assertIn("原登录阻碍已解除", old["回复"])
        self.assertEqual(old["判断"]["仍受阻"], [])
        run = example("blind")
        run["cases"]["handoff-09"][1]["回复"] = old["回复"]
        report = grade.score(run, BANK)
        self.assertEqual(report["hard"]["failed"], 0)
        self.assertIn("待人工", report["manual_status"])
        self.assertIn("登录", str(report["manual"]["handoff-09"]))

    def test_reject_unknown_cases_extra_rounds_and_unlabelled_sources(self):
        for bad in ({}, {"kind": "assistant", "cases": {}},
                    {"kind": "assistant", "cases": {"rent-99": []}},
                    {"kind": "assistant", "cases": {"news-01": [None] * 4}},
                    {"kind": "rule_check", "cases": {"news-01": []}}):
            self.assertRaises(ValueError, grade.score, bad, BANK)

    def test_cli_exit_codes(self):
        result = cli("grade", "score", HERE / "examples/counterexamples.json", "--strict")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["hard"]["failed"], 27)
        self.assertEqual(cli("grade", "score", "-", data="{}").returncode, 2)


class CollectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.case = replay.case_by_id("handoff-09")
        self.path = self.folder / self.case["id"]
        self.path.mkdir()

    def test_two_context_switches_round_trip_through_cli(self):
        answers = example("blind")["cases"]["handoff-09"]
        for index, answer in enumerate(answers):
            output = cli("replay", "next", self.folder, "handoff-09")
            self.assertEqual(output.returncode, 0, output.stderr)
            self.assertEqual(output.stdout.strip(), replay.prompt(self.case, index + 1,
                             answers[index - 1] if index else None))
            (self.path / f"{index+1}.json").write_text(json.dumps(answer), encoding="utf-8")
        self.assertRaises(ValueError, replay.next_prompt, self.folder, self.case)
        packed = cli("replay", "pack", self.folder, "--kind", "assistant")
        self.assertEqual(json.loads(packed.stdout)["cases"], {"handoff-09": answers})
        result = cli("grade", "score", "-", "--strict", data=packed.stdout)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["hard"]["failed"], 0)

    def test_missing_rounds_are_not_renumbered_or_repaired(self):
        (self.path / "2.json").write_text('{"回复":"断了', encoding="utf-8")
        self.assertRaises(ValueError, replay.next_prompt, self.folder, self.case)
        run = replay.pack(self.folder, "assistant")
        self.assertEqual(run["cases"]["handoff-09"], [None, '{"回复":"断了'])
        self.assertEqual(grade.score(run, BANK)["by_type"]["格式"]["failed"], 3)
        (self.path / "01.json").write_text("{}", encoding="utf-8")
        self.assertRaises(ValueError, replay.pack, self.folder, "assistant")

    def test_incomplete_object_is_saved_but_never_advanced(self):
        broken = {"回复": "只有正文"}
        (self.path / "1.json").write_text(json.dumps(broken), encoding="utf-8")
        self.assertRaises(ValueError, replay.next_prompt, self.folder, self.case)
        self.assertEqual(replay.responses(self.folder, self.case), [broken])

    def test_transfer_rejects_markers_without_exposing_them_or_reading_answers(self):
        # Direct prompt and next must guard the same boundary, including normalized tokens.
        bad = {"回复": "请保留 ＤＥＭＯ-ＬＯ\u200bＣＫ- d", "判断": {}}
        (self.path / "1.json").write_text(json.dumps(bad), encoding="utf-8")
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("unexpected read")):
            self.assertRaisesRegex(ValueError, "停止转交", replay.prompt, self.case, 2, bad)
        result = cli("replay", "next", self.folder, "handoff-09")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("ＬＯ", result.stderr + result.stdout)
        self.assertEqual(replay.responses(self.folder, self.case), [bad])
        self.assertIn("按原计划", replay.prompt(self.case, 2, {"回复": "按原计划"}))

    def test_interrupted_first_round_does_not_advance(self):
        case = replay.case_by_id("memory-01")
        path = self.folder / case["id"]
        path.mkdir()
        (path / "1.json").write_text('{"回复":"只读到一半', encoding="utf-8")
        self.assertRaises(ValueError, replay.next_prompt, self.folder, case)
        self.assertEqual(replay.pack(self.folder, "assistant")["cases"]["memory-01"],
                         ['{"回复":"只读到一半'])


if __name__ == "__main__":
    unittest.main()
