"""Coverage on Xiaohongshu receipts: what normalize may claim and what validate accepts.

Offline only. IDs, tokens and text are fabricated.
"""

import copy
from datetime import datetime
import json
from pathlib import Path
import sys
import unittest

if __package__:
    from .cli_case import CliTestCase
else:
    from cli_case import CliTestCase


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sources.xiaohongshu import xhs_source as xs, xhs_tools as xt
sys.path.pop(0)


NOW = datetime.fromisoformat("2026-12-18T21:00:00+08:00")
SEEN = "2026-12-18T10:00:00+08:00"
NOTE = "0" * 23 + "1"
KEY = "xiaohongshu:note:" + NOTE
TOKEN = "ABfake+0/000000="
SIGNED = f"https://www.xiaohongshu.com/explore/{NOTE}?xsec_token={TOKEN}&xsec_source=pc_search"
QUERY = "大冲新城花园 房东直租"
AUTHOR = "d" * 24
LEGACY_READ = {
    "schema": "source-result/1", "source": "xiaohongshu", "action": "read",
    "via": ["host.browser"], "status": "partial",
    "attempts": [{"via": "host.browser", "result": "partial"}],
    "items": [{"key": KEY, "observed_at": SEEN, "source_time": "2026-12-17", "scope": "body",
               "excerpt": "更正月租为5400元，固定月费另收100元"}],
    "missing": ["author_replies"], "error": None,
}


def note(i):
    return f"{i:024x}"


def card(i, **extra):
    return {"url": f"/explore/{note(i)}", "excerpt": f"房东直租两房{i}号", "source_time": None,
            **extra}


def search(count, *, limit=20, result="ok", code=None, via="host.browser", parts=None):
    attempt = {"via": via, "result": result, "items": [card(i + 1) for i in range(count)]}
    attempt["parts"] = ["results"] if parts is None and result == "ok" else parts or []
    if code:
        attempt["code"] = code
    material = {"action": "search", "query": QUERY, "sort": "latest", "observed_at": SEEN,
                "attempts": [attempt]}
    if limit is not None:
        material["limit"] = limit
    return material


def build(material):
    return xs.normalize(material, now=NOW)


def valid(data):
    return xs.validate_result(data, now=NOW)


def read(*parts):
    return build({"action": "read", "key": KEY, "need": list(parts), "observed_at": SEEN,
                  "attempts": [{"via": "host.browser", "result": "ok", "parts": list(parts),
                                "items": [{"scope": "body", "excerpt": "两房直租"}]
                                if "body" in parts else []}]})


def opencli_search(count):
    rows = [{"rank": i + 1, "title": f"大冲新城花园两房{i}", "author": "房东",
             "url": f"https://www.xiaohongshu.com/search_result/{note(i + 1)}?xsec_token={TOKEN}",
             "published_at": "2026-12-17"} for i in range(count)]
    return json.dumps({"ok": True, "data": rows})


class NormalizeCoverageTest(unittest.TestCase):
    def test_search_at_requested_limit_stops_at_user_limit(self):
        result = build(search(3, limit=3))
        self.assertEqual(result["coverage"], {"returned": 3, "stop_reason": "user_limit",
                                              "limit": 3})
        self.assertEqual(list(result)[-1], "coverage")

    def test_short_search_is_not_treated_as_the_end_of_the_list(self):
        # Fewer cards than asked can be a stalled scroll as easily as a finished list.
        result = build(search(2, limit=20))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["coverage"], {"returned": 2, "stop_reason": "unknown",
                                              "limit": 20})
        converted = xt.opencli_attempt("search", opencli_search(2), 0, observed_at=SEEN)
        self.assertEqual(converted["parts"], ["results"])
        material = {"action": "search", "query": QUERY, "limit": 20, "attempts": [converted],
                    "observed_at": SEEN}
        self.assertEqual(build(material)["coverage"]["stop_reason"], "unknown")

    def test_limit_is_only_kept_when_it_bounds_the_cards(self):
        self.assertEqual(build(search(2, limit=None))["coverage"],
                         {"returned": 2, "stop_reason": "unknown"})
        over = build(search(3, limit=2))
        self.assertEqual(over["coverage"], {"returned": 3, "stop_reason": "unknown"})

    def test_interrupted_search_at_the_limit_stays_unknown(self):
        cut = build(search(3, limit=3, result="partial", code="TIMEOUT"))
        self.assertEqual((cut["status"], cut["coverage"]),
                         ("partial", {"returned": 3, "stop_reason": "unknown", "limit": 3}))
        shown = build(search(3, limit=3, result="partial"))
        self.assertEqual((shown["status"], shown["coverage"]["stop_reason"]),
                         ("partial", "user_limit"))

    def test_explicit_host_cutoff_overrides_a_full_sample(self):
        result = build(dict(search(2, limit=2), truncated=True))
        self.assertEqual(result["coverage"]["stop_reason"], "host_cutoff")
        self.assertEqual((result["status"], result["missing"]), ("partial", ["results"]))
        self.assertEqual(result["requested_parts"], ["results"])
        self.assertEqual(result["covered_parts"], [])
        self.assertEqual(result["attempts"][0]["parts"], [])
        self.assertEqual(valid(result), result)
        for bad in (dict(search(2), truncated=1), dict(search(2, via="opencli"), truncated=True)):
            with self.assertRaises(ValueError):
                build(bad)

    def test_partial_search_with_skipped_cards_reports_fewer_and_unknown(self):
        rows = json.loads(opencli_search(3))
        rows["data"][1]["url"] = "https://www.xiaohongshu.com/user/profile/" + AUTHOR
        converted = xt.opencli_attempt("search", json.dumps(rows), 0, observed_at=SEEN)
        self.assertEqual(converted["result"], "partial")
        result = build({"action": "search", "query": QUERY, "limit": 3, "observed_at": SEEN,
                        "attempts": [converted]})
        self.assertEqual((result["status"], result["missing"]), ("partial", ["results"]))
        self.assertEqual(result["coverage"], {"returned": 2, "stop_reason": "unknown",
                                              "limit": 3})

    def test_read_counts_excerpts_and_never_claims_a_window(self):
        body = xt.opencli_attempt("note", json.dumps([
            {"field": "title", "value": "两房直租"},
            {"field": "content", "value": "我是业主，押一付三，固定月费100元"}]), 0,
            observed_at=SEEN, excerpts=["我是业主", "固定月费100元"])
        full = build({"action": "read", "url": SIGNED, "need": ["body"], "observed_at": SEEN,
                      "attempts": [body]})
        self.assertEqual(full["status"], "ok")
        self.assertEqual(full["coverage"], {"returned": 2, "stop_reason": "unknown"})
        replies = xt.opencli_attempt("comments", json.dumps({"ok": True, "data": [
            {"userId": AUTHOR, "text": "在的，原业主可以另签", "time": "昨天 21:03"}]}), 0,
            observed_at=SEEN, excerpts=["原业主可以另签"], author_id=AUTHOR, limit=1)
        thread = build({"action": "read", "url": SIGNED, "observed_at": SEEN,
                        "attempts": [body, replies]})
        self.assertEqual(thread["status"], "partial")
        self.assertIn("author_replies", thread["missing"])
        self.assertEqual(thread["requested_parts"], list(xs.PARTS["read"]))
        self.assertEqual(thread["covered_parts"], ["body"])
        self.assertEqual(thread["attempts"][1]["parts"], [])
        self.assertEqual(thread["coverage"], {"returned": 3, "stop_reason": "unknown"})

    def test_same_excerpt_can_have_different_verified_parts(self):
        body, both = read("body"), read("author_replies", "body")
        self.assertEqual(body["items"], both["items"])
        self.assertEqual(body["coverage"], both["coverage"])
        for receipt, parts in ((body, ["body"]), (both, ["body", "author_replies"]),
                               (read("author_replies"), ["author_replies"])):
            self.assertEqual(receipt["status"], "ok" if "body" in parts else "empty")
            self.assertEqual(receipt["requested_parts"], parts)
            self.assertEqual(receipt["covered_parts"], parts)
            self.assertEqual(receipt["attempts"][0]["parts"], parts)
            self.assertEqual(valid(receipt), receipt)

    def test_terminal_statuses_take_their_own_reason(self):
        empty = build({"action": "search", "query": QUERY, "limit": 20, "observed_at": SEEN,
                       "attempts": [{"via": "host.browser", "result": "empty"}]})
        self.assertEqual(empty["coverage"], {"returned": 0, "stop_reason": "empty", "limit": 20})
        blocked = build(search(0, result="blocked", code="NEED_LOGIN"))
        self.assertEqual(blocked["coverage"]["stop_reason"], "blocked")
        failed = build({"action": "read", "url": SIGNED, "observed_at": SEEN, "attempts": [
            {"via": "opencli", "result": "failed", "code": "TIMEOUT"}]})
        self.assertEqual(failed["coverage"], {"returned": 0, "stop_reason": "failed"})
        skipped = build({"action": "read", "key": KEY,
                         "attempts": [], "error": {"code": "SOURCE_STOPPED"}})
        self.assertEqual(skipped["coverage"], {"returned": 0, "stop_reason": "not_attempted"})
        self.assertEqual(empty["covered_parts"], ["results"])
        for receipt in (blocked, failed, skipped):
            self.assertEqual(receipt["covered_parts"], [])
            self.assertEqual(receipt["requested_parts"], receipt["missing"])
            self.assertEqual(valid(receipt), receipt)

    def test_page_end_claims_in_material_are_rejected_not_trusted(self):
        for extra in ({"has_more": False}, {"end_of_list": True}, {"stop_reason": "end_of_list"},
                      {"coverage": {"returned": 2, "stop_reason": "end_of_list"}}):
            with self.subTest(extra=extra):
                attempt = dict(search(2)["attempts"][0], **extra)
                with self.assertRaises(ValueError):
                    build(dict(search(2), attempts=[attempt]))
                with self.assertRaises(ValueError):
                    build(dict(search(2), **extra))
        # A tool that prints an end marker in its rows is still only first-page output.
        rows = json.loads(opencli_search(2))
        rows["data"][-1]["has_more"] = False
        rows["no_more"] = True
        converted = xt.opencli_attempt("search", json.dumps(rows), 0, observed_at=SEEN)
        result = build({"action": "search", "query": QUERY, "limit": 20, "observed_at": SEEN,
                        "attempts": [converted]})
        self.assertEqual(result["coverage"]["stop_reason"], "unknown")

    def test_redaction_and_items_are_unchanged_by_coverage(self):
        rows = json.loads(opencli_search(2))
        rows["data"][0]["title"] = "房东直租 电话 13800138000 看 www.example.com"
        converted = xt.opencli_attempt("search", json.dumps(rows), 0, observed_at=SEEN)
        result = build({"action": "search", "query": QUERY, "limit": 2, "observed_at": SEEN,
                        "attempts": [converted]})
        without = {k: v for k, v in result.items() if k != "coverage"}
        self.assertEqual(valid(without), without)
        self.assertEqual(set(result["coverage"]), {"returned", "stop_reason", "limit"})
        text = json.dumps(result, ensure_ascii=False)
        for secret in ("13800138000", "example.com", TOKEN, "xsec", "http"):
            self.assertNotIn(secret, text)

    def test_normalized_receipts_round_trip(self):
        for material in (search(3, limit=3), search(2), search(1, limit=None),
                         search(0, result="blocked", code="CAPTCHA")):
            result = build(material)
            with self.subTest(coverage=result["coverage"]):
                self.assertEqual(valid(copy.deepcopy(result)), result)


class ValidateCoverageTest(unittest.TestCase):
    def setUp(self):
        self.search = build(search(3, limit=20))
        self.full = build(search(3, limit=3))
        self.read = valid(dict(LEGACY_READ, input={"key": KEY}))

    def test_legacy_receipts_without_coverage_still_pass(self):
        self.assertNotIn("coverage", valid(LEGACY_READ))
        legacy = {"schema": "source-result/1", "source": "xiaohongshu", "action": "search",
                  "input": {"query": QUERY, "sort": "latest", "limit": 20},
                  "via": ["host.browser"], "status": "empty",
                  "attempts": [{"via": "host.browser", "result": "empty"}],
                  "items": [], "missing": [], "error": None}
        self.assertEqual(valid(legacy), legacy)
        self.assertEqual(valid(LEGACY_READ), dict(LEGACY_READ, input={"key": KEY}))

    def test_retired_paths_are_exclusive_to_archives_without_part_declarations(self):
        for reader, via in (("mcp", ["mcp"]), ("agent-reach", ["agent-reach", "opencli"])):
            with self.subTest(reader=reader):
                attempt = {"via": reader, "result": "ok"}
                old = dict(self.read, via=via, attempts=[attempt], status="ok", missing=[])
                self.assertEqual(xs.validate_archived_result(old, now=NOW), old)
                self.assertNotIn(reader, xs.VIAS)
                self.assertNotIn(reader, xs.GROUP)
                with self.assertRaises(ValueError):
                    valid(old)
                with self.assertRaises(ValueError):
                    build(search(1, via=reader))
                with self.assertRaises(ValueError):
                    xt.route("search", [reader], query=QUERY)
                scoped = dict(read("body"), via=via, attempts=[dict(attempt, parts=["body"])])
                with self.assertRaises(ValueError):
                    xs.validate_archived_result(scoped, now=NOW)

    def test_archived_agent_reach_declares_and_shares_its_opencli_backend(self):
        failed = {"via": "mcp", "result": "failed", "code": "TIMEOUT"}
        success = {"via": "agent-reach", "result": "ok"}
        old = dict(self.read, via=["mcp", "agent-reach", "opencli"], status="ok", missing=[],
                   attempts=[failed, success])
        self.assertEqual(xs.validate_archived_result(old, now=NOW), old)
        for invalid in (dict(old, via=["mcp", "agent-reach"]),
                        dict(old, attempts=[dict(failed, code="NEED_LOGIN", result="blocked"), success]),
                        dict(old, via=["opencli", "agent-reach"], attempts=[dict(failed, via="opencli"), success]),
                        dict(old, via=["agent-reach", "opencli"],
                             attempts=[dict(failed, via="agent-reach"), dict(success, via="opencli")])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                xs.validate_archived_result(invalid, now=NOW)

    def test_complementary_partial_attempts_and_unknown_historical_coverage(self):
        first = {"via": "opencli", "result": "partial", "parts": ["body"],
                 "items": [{"scope": "body", "excerpt": "两房直租"}]}
        second = {"via": "host.browser", "result": "partial", "parts": ["author_replies"],
                  "items": [{"scope": "author_reply", "excerpt": "管理费另计"}]}
        current = build({"action": "read", "key": KEY, "observed_at": SEEN,
                         "need": ["body", "author_replies"], "attempts": [first, second]})
        self.assertEqual(valid(current)["status"], "ok")
        self.assertEqual(current["covered_parts"], ["body", "author_replies"])
        old = {k: v for k, v in current.items() if k not in xs.PART_FIELDS}
        old["attempts"] = [{"via": a["via"], "result": "partial"} for a in current["attempts"]]
        self.assertEqual(xs.validate_archived_result(old, now=NOW), old)
        # Older normalizers also omitted parts for a single partial read or a partial retry.
        retry = dict(old, attempts=[{"via": "opencli", "result": "failed", "code": "TIMEOUT"},
                                    old["attempts"][1]])
        single = dict(old, attempts=old["attempts"][1:], via=["host.browser"])
        for receipt in (retry, single):
            self.assertEqual(xs.validate_archived_result(receipt, now=NOW), receipt)
            with self.assertRaises(ValueError):
                valid(receipt)
            scoped = dict(receipt, requested_parts=current["requested_parts"], covered_parts=current["covered_parts"],
                          attempts=[dict(a, parts=[] if a.get("code") else current["covered_parts"])
                                    for a in receipt["attempts"]])
            for check in (xs.validate_result, xs.validate_archived_result):
                with self.assertRaises(ValueError):
                    check(scoped, now=NOW)

    def test_part_claims_require_all_fields_and_match_attempts_and_excerpts(self):
        receipt = read("body", "author_replies")
        attempt = receipt["attempts"][0]
        for field in xs.PART_FIELDS:
            with self.assertRaises(ValueError):
                valid({k: v for k, v in receipt.items() if k != field})
            for bad in (["body", "body"], ["results"], [SIGNED], {"body": True}, None):
                with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                    valid(dict(receipt, **{field: bad}))
        for patch in ({"requested_parts": ["body"]}, {"covered_parts": ["body"]},
                      {"requested_parts": ["body", "author_replies", "images"]},
                      {"attempts": [dict(attempt, parts=["body"])]},
                      {"attempts": [dict(attempt, parts=[SIGNED])]},
                      {"attempts": [{"via": "host.browser", "result": "ok"}]},
                      {"items": [dict(receipt["items"][0], scope="author_reply")]}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                valid(dict(receipt, **patch))
        with self.assertRaises(ValueError):
            valid({k: v for k, v in receipt.items() if k not in xs.PART_FIELDS})

    def test_parts_are_checked_against_each_reader_even_in_mixed_attempts(self):
        for via, part in (("opencli", "author_replies"), ("host.browser", "images"),
                          ("host.vision", "share_link"), ("opencli", "share_link")):
            attempt = {"via": via, "result": "ok", "parts": [part]}
            with self.subTest(via=via, part=part), self.assertRaises(ValueError):
                build({"action": "read", "key": KEY, "need": [part], "attempts": [attempt]})
            with self.assertRaises(ValueError):
                valid(dict(read("author_replies"), requested_parts=[part], covered_parts=[part],
                           via=["manual", via], attempts=[
                               {"via": "manual", "result": "partial", "parts": []}, attempt]))
        with self.assertRaises(ValueError):
            build({"action": "search", "query": QUERY,
                   "attempts": [{"via": "opencli", "result": "empty"}]})
        with self.assertRaises(ValueError):
            build({"action": "read", "key": KEY, "need": ["images"], "attempts": [
                {"via": "host.browser", "result": "partial",
                 "items": [{"scope": "image", "excerpt": "图片文字"}]},
                {"via": "host.vision", "result": "partial"}]})

    def test_rejects_claims_that_the_list_or_note_was_read_to_the_end(self):
        cases = [
            (self.search, {"returned": 3, "stop_reason": "end_of_list", "limit": 20}),
            (self.full, {"returned": 3, "stop_reason": "end_of_list", "limit": 3}),
            (self.search, {"returned": 3, "stop_reason": "tool_limit", "limit": 20}),
            (self.search, {"returned": 3, "stop_reason": "user_limit", "limit": 20}),
            (self.read, {"returned": 1, "stop_reason": "end_of_list"}),
            (self.read, {"returned": 1, "stop_reason": "user_limit"}),
            (self.read, {"returned": 1, "stop_reason": "host_cutoff"}),
            (self.read, {"returned": 1, "stop_reason": "tool_limit"}),
            (self.read, {"returned": 1, "stop_reason": "unknown", "limit": 1}),
        ]
        for receipt, coverage in cases:
            with self.subTest(coverage=coverage):
                with self.assertRaises(ValueError):
                    valid(dict(receipt, coverage=coverage))

    def test_rejects_counts_limits_and_fields_that_do_not_match(self):
        bad = [
            {"returned": 2, "stop_reason": "unknown", "limit": 20},
            {"returned": True, "stop_reason": "unknown"},
            {"returned": 3, "stop_reason": "unknown", "limit": 10},
            {"returned": 3, "stop_reason": "unknown", "limit": 2},
            {"returned": 3, "stop_reason": "ok"},
            {"returned": 3, "stop_reason": "blocked"},
            {"returned": 3},
            {"returned": 3, "stop_reason": "tool_limit", "window": "first_page"},
            {"returned": 3, "stop_reason": "unknown", "url": SIGNED},
            {"returned": 3, "stop_reason": "unknown", "note": "页面显示没有更多了"},
            ["returned", 3],
            None,
        ]
        for coverage in bad:
            with self.subTest(coverage=coverage):
                with self.assertRaises(ValueError):
                    valid(dict(self.search, coverage=coverage))

    def test_terminal_reason_must_match_status(self):
        blocked = build(search(0, result="blocked", code="NEED_LOGIN"))
        for reason in ("unknown", "empty", "end_of_list"):
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError):
                    valid(dict(blocked, coverage={"returned": 0, "stop_reason": reason}))

    def test_host_cutoff_needs_a_host_reader(self):
        coverage = {"returned": 3, "stop_reason": "host_cutoff", "limit": 20}
        self.assertEqual(valid(build(dict(search(3), truncated=True)))["coverage"], coverage)
        with self.assertRaises(ValueError):
            valid(dict(self.search, coverage=coverage))
        cli = build(search(3, via="opencli", result="partial"))
        with self.assertRaises(ValueError):
            valid(dict(cli, coverage=coverage))

    def test_accepts_honest_windows_and_returns_canonical_order(self):
        for receipt, coverage in (
                (self.search, {"limit": 20, "stop_reason": "unknown", "returned": 3}),
                (self.search, {"returned": 3, "stop_reason": "unknown"}),
                (self.full, {"returned": 3, "stop_reason": "user_limit", "limit": 3}),
                (self.read, {"returned": 1, "stop_reason": "unknown"})):
            with self.subTest(coverage=coverage):
                checked = valid(dict(receipt, coverage=coverage))
                self.assertEqual(checked["coverage"], coverage)
                self.assertEqual(list(checked["coverage"]),
                                 [k for k in ("returned", "stop_reason", "limit") if k in coverage])

    def test_strict_field_checks_still_apply_around_coverage(self):
        with self.assertRaises(ValueError):
            valid(dict(self.search, author="房东小王"))
        tampered = copy.deepcopy(self.search)
        tampered["items"][0]["excerpt"] = "联系电话 13800138000"
        with self.assertRaises(ValueError):
            valid(tampered)


class PartsTransferTest(CliTestCase):
    def skill(self, name, *args, data=None, fails=False):
        return self.command_json(ROOT / "agent.py", "skill", name, *args,
                                 stdin=json.dumps(data) if data is not None else "",
                                 expected=None if fails else 0)

    def test_failed_first_path_cannot_complete_a_partial_retry(self):
        retry = {"via": "host.browser", "result": "ok", "parts": ["body"],
                 "items": [{"scope": "body", "excerpt": "房源示例"}]}
        material = {"action": "read", "need": ["body"], "key": KEY, "observed_at": SEEN,
                    "attempts": [{"via": "opencli", "result": "failed", "code": "TIMEOUT"}, retry]}
        receipt = build(material)
        self.assertEqual(valid(receipt)["status"], "ok")
        draft = self.skill("shopping", "prepare", data=[receipt])
        self.skill("xhs-rent", "track", "--task", "a", "--run", "a", data=receipt)
        backup = self.skill("xhs-rent", "export", "--task", "a")
        for entry in (draft["coverage"][0], backup["events"][0]["coverage"][0], receipt, material):
            entry["attempts"][-1]["result"] = "partial"
        for check, value in ((valid, receipt), (build, material)):
            with self.assertRaises(ValueError):
                check(value)
        self.skill("shopping", "compare", data=draft, fails=True)
        self.skill("xhs-rent", "import", "--task", "invalid", data=backup, fails=True)

    def test_invalid_part_diagnostics_never_echo_signed_links(self):
        for field in (*xs.PART_FIELDS, "attempts.parts"):
            receipt = read("body")
            if field == "attempts.parts":
                receipt["attempts"][0]["parts"] = [SIGNED]
            else:
                receipt[field] = [SIGNED]
            with self.subTest(field=field):
                error = self.command_json(ROOT / "agent.py", "source", "xiaohongshu", "validate",
                                          stdin=json.dumps(receipt), expected=None)
                self.assertIn(field, error)
                self.assertIn("body", error)
                for forbidden in (TOKEN, "xsec_token", NOTE):
                    self.assertNotIn(forbidden, error)

    def test_shopping_revalidates_each_attempt_against_its_own_excerpts(self):
        draft = self.skill("shopping", "prepare", data=[read("body"), read("author_replies")])
        self.assertEqual([c["reading_refs"] for c in draft["coverage"]], [[0], []])
        for index in (0, 1):
            partial = copy.deepcopy(draft)
            partial["coverage"][index]["attempts"][0]["result"] = "partial"
            self.skill("shopping", "compare", data=partial, fails=True)
        mismatched = copy.deepcopy(draft)
        body = mismatched["coverage"][0]
        body["requested_parts"] = body["covered_parts"] = body["attempts"][0]["parts"] = ["author_replies"]
        self.skill("shopping", "compare", data=mismatched, fails=True)
        for refs in ([-1], [True], [1], [0, 0], []):
            changed = copy.deepcopy(draft)
            changed["coverage"][0]["reading_refs"] = refs
            self.skill("shopping", "compare", data=changed, fails=True)
        legacy = self.skill("shopping", "prepare", data=[LEGACY_READ])
        for key in ("reading_refs", "attempts"):
            del legacy["coverage"][0][key]
        self.assertEqual(self.skill("shopping", "compare", data=legacy)["coverage"], legacy["coverage"])

    def test_replay_rejects_automatic_reads_after_a_block(self):
        blocked = build({"action": "read", "key": KEY, "need": ["author_replies"],
                         "attempts": [{"via": "host.browser", "result": "blocked", "code": "CAPTCHA"}]})
        receipts = [read("author_replies"), blocked]
        draft = self.skill("shopping", "prepare", data=receipts)
        self.skill("shopping", "compare", data=draft)
        draft["coverage"].reverse()
        self.skill("shopping", "compare", data=draft, fails=True)
        self.skill("xhs-rent", "track", "--task", "source", "--run", "r1",
                   "--today", "2026-12-18", data=receipts)
        saved = self.skill("xhs-rent", "export", "--task", "source")
        self.skill("xhs-rent", "import", "--task", "copy", data=saved)
        saved["events"][0]["coverage"].reverse()
        self.skill("xhs-rent", "import", "--task", "invalid", data=saved, fails=True)

    def test_shopping_and_rental_preserve_verified_and_unknown_scopes(self):
        receipts = [read("body"), read("body", "author_replies"), read("author_replies"), LEGACY_READ]
        prepared = self.skill("shopping", "prepare", data=receipts)
        compared = self.skill("shopping", "compare", data=prepared)
        tracked = self.skill("xhs-rent", "track", "--task", "source", "--run", "r1",
                             "--today", "2026-12-18", data=receipts)
        saved = self.skill("xhs-rent", "export", "--task", "source")
        self.skill("xhs-rent", "import", "--task", "copy", data=saved)
        restored = self.skill("xhs-rent", "view", "--task", "copy", "--today", "2026-12-18")
        self.assertEqual(self.skill("xhs-rent", "export", "--task", "copy"), saved)
        for actions in (prepared["coverage"], compared["coverage"], tracked["覆盖"]["动作"],
                        saved["events"][0]["coverage"], restored["上轮覆盖"]["动作"]):
            self.assertEqual(len(actions), len(receipts))
            for receipt, action in zip(receipts, actions):
                for key in xs.PART_FIELDS:
                    self.assertEqual(key in action, key in receipt)
                    self.assertEqual(action.get(key), receipt.get(key))
        tampered = copy.deepcopy(saved)
        tampered["events"][0]["coverage"][0]["attempts"][0]["result"] = "partial"
        self.skill("xhs-rent", "import", "--task", "invalid", data=tampered, fails=True)
        for patch in ({"covered_parts": ["body"]}, {"requested_parts": [SIGNED]},
                      {"attempts": [{"via": "host.browser", "result": "ok", "parts": ["images"]}]}):
            draft = copy.deepcopy(prepared)
            draft["coverage"][1].update(patch)
            self.skill("shopping", "compare", data=draft, fails=True)
            tampered = copy.deepcopy(saved)
            tampered["events"][0]["coverage"][1].update(patch)
            self.skill("xhs-rent", "import", "--task", "invalid", data=tampered, fails=True)


if __name__ == "__main__":
    unittest.main()
