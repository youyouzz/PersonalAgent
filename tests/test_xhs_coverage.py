"""Coverage on Xiaohongshu receipts: what normalize may claim and what validate accepts.

Offline only. IDs, tokens and text are fabricated.
"""

import copy
from datetime import datetime
import json
from pathlib import Path
import sys
import unittest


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
        self.assertEqual(thread["coverage"], {"returned": 3, "stop_reason": "unknown"})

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
        self.assertEqual(list(valid(legacy)), list(xs.TOP_KEYS[:-1]))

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
        self.assertEqual(valid(dict(self.search, coverage=coverage))["coverage"], coverage)
        cli = build(search(3, via="opencli"))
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


if __name__ == "__main__":
    unittest.main()
