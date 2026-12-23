"""Offline behaviour of the Xiaohongshu source layer. IDs, tokens and text are fabricated."""

import copy
from datetime import datetime
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "sources/xiaohongshu"
sys.path.insert(0, str(ROOT))
from sources.xiaohongshu import xhs_source as xs, xhs_tools as xt
from sources.xiaohongshu.xhs_source import normalize, note_id, validate_result
sys.path.pop(0)


NOW = datetime.fromisoformat("2026-12-18T21:00:00+08:00")
SEEN = "2026-12-18T10:00:00+08:00"
NOTE = "0" * 23 + "1"
OTHER = "0" * 23 + "2"
KEY = "xiaohongshu:note:" + NOTE
TOKEN = "ABfake+0/000000="
SIGNED = f"https://www.xiaohongshu.com/explore/{NOTE}?xsec_token={TOKEN}&xsec_source=pc_search"
QUERY = "大冲新城花园 房东直租"
AUTHOR = "d" * 24
VISITOR = "c" * 24
PLAN = {
    "schema": "source-result/1", "source": "xiaohongshu", "action": "read",
    "via": ["host.browser"], "status": "partial",
    "attempts": [{"via": "host.browser", "result": "partial"}],
    "items": [{"key": KEY, "observed_at": SEEN, "source_time": "2026-12-17", "scope": "body",
               "excerpt": "更正月租为5400元，固定月费另收100元"}],
    "missing": ["author_replies"], "error": None,
}


def receipt(**changes):
    value = copy.deepcopy(PLAN)
    value.update(copy.deepcopy(changes))
    return value


def search_receipt(**changes):
    value = {"schema": "source-result/1", "source": "xiaohongshu", "action": "search",
             "input": {"query": QUERY, "sort": "latest", "limit": 20},
             "via": ["host.browser"], "status": "empty",
             "attempts": [{"via": "host.browser", "result": "empty"}],
             "items": [], "missing": [], "error": None}
    value.update(copy.deepcopy(changes))
    return value


def item(excerpt="作者自称业主出租", **changes):
    value = {"key": KEY, "observed_at": SEEN, "source_time": "2026-12-17", "scope": "body",
             "excerpt": excerpt}
    value.update(changes)
    return value


def comment(text, user=VISITOR, *, reply=False, time="昨天 21:03"):
    """One row of `opencli xiaohongshu comments -f json`. Every row shares one nickname."""
    profile = "https://www.xiaohongshu.com/user/profile/" + user if user else ""
    return {"author": "房东小王", "userId": user, "profileUrl": profile, "text": text,
            "likes": 0, "time": time, "is_reply": reply, "reply_to": "路人" if reply else "",
            "images": []}


def printed(*rows):
    """OpenCLI 2.1.0 prints {"ok": true, "data": rows} with exit code 0 and ranks every row."""
    return {"ok": True, "data": [dict(row, rank=i + 1) for i, row in enumerate(rows)]}


def valid(data):
    return validate_result(data, now=NOW)


def build(material):
    return normalize(material, now=NOW)


class NoteIdTest(unittest.TestCase):
    def test_accepts_opened_note_paths_and_lowercases(self):
        upper = NOTE.replace("1", "A")
        for url in ("/explore/" + NOTE, "/explore/" + NOTE + "/",
                    "/search_result/" + NOTE + "?source=search",
                    "https://www.xiaohongshu.com/discovery/item/" + NOTE + "?type=normal",
                    "https://xiaohongshu.com/explore/" + NOTE + "#comments",
                    f"https://www.xiaohongshu.com/user/profile/{'a' * 24}/{NOTE}",
                    "HTTPS://WWW.XIAOHONGSHU.COM/explore/" + NOTE, SIGNED):
            with self.subTest(url=url):
                self.assertEqual(note_id(url), NOTE)
        self.assertEqual(note_id("/explore/" + upper), upper.lower())

    def test_rejects_other_hosts_pages_and_tricks(self):
        for url in ("http://www.xiaohongshu.com/explore/" + NOTE,
                    "https://example.com/explore/" + NOTE,
                    "https://www.xiaohongshu.com.example.com/explore/" + NOTE,
                    "https://user@www.xiaohongshu.com/explore/" + NOTE,
                    "https://www.xiaohongshu.com:443/explore/" + NOTE,
                    "//www.xiaohongshu.com/explore/" + NOTE,
                    "https://xhslink.com/a/AbCdEf",
                    "https://www.xiaohongshu.com/search_result?keyword=" + NOTE,
                    "https://www.xiaohongshu.com/user/profile/" + NOTE,
                    "/explore/" + NOTE[:-1], "/explore/" + NOTE + "0",
                    "/explore/" + NOTE + "/comments", " /explore/" + NOTE,
                    "/explore/" + NOTE + "\\", "/explore/" + NOTE + "　", "",
                    "/explore/" + NOTE + "?" + "a" * 3000, None, 1):
            with self.subTest(url=url), self.assertRaises(ValueError):
                note_id(url)
        with self.assertRaisesRegex(ValueError, "短链"):
            note_id("https://xhslink.com/a/AbCdEf")


class ReceiptTest(unittest.TestCase):
    def test_plan_sample_round_trips_without_changing_values(self):
        original = copy.deepcopy(PLAN)
        out = valid(PLAN)
        self.assertEqual(PLAN, original)
        self.assertEqual(out["input"], {"key": KEY})
        self.assertEqual(out["items"], PLAN["items"])
        for field in ("schema", "source", "action", "via", "status", "attempts", "missing",
                      "error"):
            self.assertEqual(out[field], PLAN[field])
        self.assertEqual(valid(out), out)
        self.assertEqual(valid(json.loads(json.dumps(out))), out)

    def test_times_need_a_zone_and_cannot_run_ahead(self):
        for good in ("2026-12-18T02:00:00Z", "2026-12-18T10:00:00.123+08:00",
                     "2026-12-18T21:05:00+08:00"):
            self.assertEqual(valid(receipt(items=[item(observed_at=good)]))["items"][0]
                             ["observed_at"], good)
        for bad in ("2026-12-18T10:00:00", "2026-12-18 10:00:00+08:00", "2026-12-18",
                    "2026-12-19T10:00:00+08:00", "2026-12-18T21:00:00+00:00",
                    "2026-12-18T10:00:00.1+08:00", "2026-13-01T10:00:00+08:00",
                    "2012-12-31T10:00:00+08:00", 1766023200, None):
            with self.subTest(observed_at=bad), self.assertRaises(ValueError):
                valid(receipt(items=[item(observed_at=bad)]))
        self.assertIsNone(valid(receipt(items=[item(source_time=None)]))["items"][0]
                          ["source_time"])
        for bad in ("2026-12-17T00:00:00+08:00", "2026/12/17", "2026-02-30", "2026-12-20",
                    "2012-12-31", 20261217):
            with self.subTest(source_time=bad), self.assertRaises(ValueError):
                valid(receipt(items=[item(source_time=bad)]))

    def test_unknown_sensitive_or_rental_fields_are_refused(self):
        with self.assertRaisesRegex(ValueError, "敏感字段 author"):
            valid(receipt(author="某人"))
        with self.assertRaisesRegex(ValueError, "敏感字段 url"):
            valid(receipt(items=[item(url=SIGNED)]))
        for bad in (receipt(raw={}), receipt(items=[item(rent=5400)]),
                    receipt(items=[dict(item(), fees=100)]),
                    receipt(error={"code": "TIMEOUT", "message": "see log"}),
                    receipt(attempts=[{"via": "host.browser", "result": "partial",
                                       "detail": "x"}]),
                    {k: v for k, v in PLAN.items() if k != "missing"}, [PLAN], None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                valid(bad)

    def test_excerpts_must_be_short_single_line_and_redacted(self):
        for good in ("租金6000-6500，押一付一", "智能密码锁，2026-12-25可入住", "两室一厅 89平",
                     "地铁站500米，可短租3个月"):
            self.assertEqual(valid(receipt(items=[item(good)]))["items"][0]["excerpt"], good)
        for bad in ("请联系13800000000", "电话 138 0013 8000", "座机0755-88889999",
                    "详见 https://example.com", "xhslink 短链", "vx: abc12345", "加微信abcde123",
                    "邮箱 a@example.com", "@小明 帮转", "3栋1502", "1502室", "3-2-1502",
                    "xsec_token=abc", "密码：1234", "看\u200b这里", "第一行\n第二行", " 首部空格",
                    "字" * 141, "", 5400, None):
            with self.subTest(excerpt=bad), self.assertRaises(ValueError):
                valid(receipt(items=[item(bad)]))

    def test_write_actions_and_unknown_paths_are_refused(self):
        for action in ("comment", "like", "delete-note", "publish", "download", "follow"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "写操作"):
                valid(receipt(action=action))
        for bad in (receipt(action="profile"), receipt(via=["chrome"]),
                    receipt(via=["host.browser", "host.browser"]),
                    receipt(attempts=[{"via": "opencli-write", "result": "partial"}])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                valid(bad)

    def test_keys_scopes_and_inputs_match_the_action(self):
        for bad in (receipt(items=[item(key=KEY.upper())]),
                    receipt(items=[item(key="xhs:note:" + NOTE)]),
                    receipt(items=[item(key=KEY[:-1])]),
                    receipt(items=[item(scope="card")]),
                    receipt(items=[item(), item(key="xiaohongshu:note:" + OTHER)]),
                    receipt(input={"key": "xiaohongshu:note:" + OTHER}),
                    receipt(input={"key": KEY, "query": QUERY}),
                    receipt(items=[item(), item()]),
                    receipt(status="failed", items=[], error={"code": "TIMEOUT"},
                            attempts=[{"via": "host.browser", "result": "failed",
                                       "code": "TIMEOUT"}]),
                    search_receipt(input=None), search_receipt(input={"query": "看 www.x.cn"}),
                    search_receipt(input={"query": "-v"}),
                    search_receipt(input={"query": QUERY, "limit": True}),
                    search_receipt(input={"query": QUERY, "sort": "hot"}),
                    search_receipt(status="ok", attempts=[{"via": "host.browser",
                                                           "result": "ok"}],
                                   items=[item(scope="body")]),
                    search_receipt(status="ok", attempts=[{"via": "host.browser",
                                                           "result": "ok"}],
                                   items=[item(scope="card"), item("另一张卡片", scope="card")])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                valid(bad)

    def test_zero_items_say_whether_search_ran_was_blocked_or_was_skipped(self):
        empty = valid(search_receipt())
        blocked = valid(search_receipt(status="blocked", via=["opencli"], attempts=[
            {"via": "opencli", "result": "blocked", "code": "NEED_LOGIN"}],
            missing=["results"], error={"code": "NEED_LOGIN"}))
        skipped = valid(search_receipt(status="not_attempted", via=[], attempts=[],
                                       missing=["results"], error={"code": "SOURCE_STOPPED"}))
        unconfirmed = valid(search_receipt(status="failed", via=["opencli"], attempts=[
            {"via": "opencli", "result": "failed", "code": "NO_CONTENT"}],
            missing=["results"], error={"code": "NO_CONTENT"}))
        self.assertEqual([r["status"] for r in (empty, blocked, skipped, unconfirmed)],
                         ["empty", "blocked", "not_attempted", "failed"])
        for bad in (search_receipt(attempts=[{"via": "host.browser", "result": "ok"}]),
                    search_receipt(error={"code": "NO_CONTENT"}),
                    search_receipt(missing=["results"]),
                    search_receipt(status="empty", via=["opencli"], attempts=[
                        {"via": "opencli", "result": "blocked", "code": "NEED_LOGIN"}],
                        error={"code": "NEED_LOGIN"}),
                    search_receipt(status="blocked", via=["opencli"], attempts=[
                        {"via": "opencli", "result": "blocked", "code": "NEED_LOGIN"}],
                        error={"code": "NEED_LOGIN"}),
                    search_receipt(status="not_attempted", missing=["results"],
                                   error={"code": "SKIPPED"}),
                    search_receipt(status="not_attempted", via=[], attempts=[],
                                   missing=["results"], error=None),
                    search_receipt(status="not_attempted", via=[], attempts=[],
                                   missing=["results"], error={"code": "TIMEOUT"}),
                    search_receipt(via=["host.browser", "opencli"], attempts=[
                        {"via": "host.browser", "result": "empty"},
                        {"via": "opencli", "result": "ok"}]),
                    receipt(status="empty", items=[], missing=[],
                            input={"key": KEY}, attempts=[{"via": "host.browser",
                                                           "result": "empty"}])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                valid(bad)

    def test_statuses_follow_items_missing_and_error(self):
        ok = receipt(status="ok", missing=[], attempts=[{"via": "host.browser", "result": "ok"}])
        self.assertEqual(valid(ok)["status"], "ok")
        nothing_new = receipt(status="empty", items=[], missing=[], input={"key": KEY},
                              attempts=[{"via": "host.browser", "result": "ok"}])
        self.assertEqual(valid(nothing_new)["status"], "empty")
        stopped = receipt(status="partial", error={"code": "NEED_LOGIN"}, attempts=[
            {"via": "host.browser", "result": "partial", "code": "NEED_LOGIN"}])
        self.assertEqual(valid(stopped)["error"], {"code": "NEED_LOGIN"})
        for bad in (dict(ok, missing=["images"]), dict(ok, status="partial"),
                    dict(ok, error={"code": "TIMEOUT"}), dict(PLAN, status="ok"),
                    dict(stopped, error=None), dict(PLAN, error={"code": "TIMEOUT"}),
                    dict(PLAN, missing=["results"]), dict(PLAN, status="done"),
                    dict(PLAN, attempts=[]), dict(nothing_new, status="ok")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                valid(bad)

    def test_retry_chains_stop_after_blocks_and_one_replacement(self):
        def chain(*attempts, via=None):
            names = via or list(dict.fromkeys(a["via"] for a in attempts))
            return receipt(status="ok", missing=[], via=names, attempts=list(attempts))

        failed = {"via": "opencli", "result": "failed", "code": "TIMEOUT"}
        browser = {"via": "host.browser", "result": "ok"}
        self.assertEqual(len(valid(chain(failed, browser))["attempts"]), 2)
        reach = {"via": "agent-reach", "result": "failed", "code": "TIMEOUT"}
        self.assertEqual(valid(chain(reach, browser, via=["agent-reach", "opencli",
                                                          "host.browser"]))["via"],
                         ["agent-reach", "opencli", "host.browser"])
        for bad in (
                chain({"via": "opencli", "result": "blocked", "code": "NEED_LOGIN"}, browser),
                chain({"via": "opencli", "result": "failed", "code": "NOT_FOUND"}, browser),
                chain(failed, {"via": "mcp", "result": "failed", "code": "TIMEOUT"}, browser),
                chain(reach, {"via": "opencli", "result": "ok"},
                      via=["agent-reach", "opencli"]),
                chain({"via": "host.browser", "result": "failed", "code": "TIMEOUT"},
                      {"via": "host.vision", "result": "ok"}),
                chain(failed, browser, {"via": "opencli", "result": "ok"}),
                chain(reach, browser), chain(browser, via=["host.browser", "mcp"]),
                chain({"via": "opencli", "result": "failed"}, browser),
                chain({"via": "host.browser", "result": "ok", "code": "TIMEOUT"}),
                chain({"via": "opencli", "result": "blocked", "code": "TIMEOUT"}, browser),
                chain({"via": "opencli", "result": "failed", "code": "NEED_LOGIN"}, browser),
                chain({"via": "opencli", "result": "failed", "code": "SOURCE_STOPPED"}, browser),
                chain(*[{"via": "host.browser", "result": "partial"}] * 4, browser)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                valid(bad)

    def test_image_text_needs_vision_or_user_material(self):
        image = item("图中价签月租5400", scope="image")
        with self.assertRaisesRegex(ValueError, "视觉"):
            valid(receipt(items=[image]))
        seen = receipt(via=["host.browser", "host.vision"], items=[item(), image], attempts=[
            {"via": "host.browser", "result": "partial"}, {"via": "host.vision", "result": "ok"}])
        self.assertEqual(len(valid(seen)["items"]), 2)
        manual = receipt(via=["manual"], items=[image],
                         attempts=[{"via": "manual", "result": "partial"}])
        self.assertEqual(valid(manual)["via"], ["manual"])


class NormalizeTest(unittest.TestCase):
    def material(self, *attempts, **changes):
        value = {"action": "read", "url": SIGNED, "observed_at": SEEN, "attempts": list(attempts)}
        value.update(changes)
        return value

    def test_material_becomes_receipt_without_links_or_tokens(self):
        out = build(self.material({
            "via": "host.browser", "result": "ok", "parts": ["body", "author_replies", "share_link"],
            "items": [{"scope": "body", "source_time": "2026-12-17", "excerpt": "更正月租为5400元"},
                      {"scope": "author_reply", "source_time": None, "excerpt": "原业主可以另签"}]}))
        self.assertEqual((out["status"], out["missing"], out["input"]),
                         ("partial", ["images"], {"key": KEY}))
        self.assertEqual(out["items"][1]["observed_at"], SEEN)
        text = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("xsec", text)
        self.assertNotIn("https", text)

    def test_status_via_and_error_are_derived(self):
        with self.assertRaisesRegex(ValueError, "未知字段 status"):
            build(self.material({"via": "host.browser", "result": "ok", "parts": ["body"]},
                                status="ok"))
        out = build(self.material(
            {"via": "agent-reach", "result": "failed", "code": "TIMEOUT"},
            {"via": "host.browser", "result": "ok", "parts": ["body"],
             "items": [{"scope": "body", "excerpt": "作者自称业主出租"}]}, need=["body"]))
        self.assertEqual((out["status"], out["via"], out["error"]),
                         ("ok", ["agent-reach", "opencli", "host.browser"], None))
        stopped = build(self.material(
            {"via": "host.browser", "result": "partial", "code": "NEED_LOGIN",
             "items": [{"scope": "body", "excerpt": "作者自称业主出租"}]}))
        self.assertEqual((stopped["status"], stopped["error"]),
                         ("partial", {"code": "NEED_LOGIN"}))
        blocked = build(self.material({"via": "opencli", "result": "blocked",
                                       "code": "CAPTCHA"}))
        self.assertEqual((blocked["status"], blocked["missing"]),
                         ("blocked", list(xs.PARTS["read"])))
        with self.assertRaises(ValueError):
            build(self.material({"via": "opencli", "result": "blocked", "code": "CAPTCHA"},
                                error={"code": "CAPTCHA"}))

    def test_confirmed_zero_is_separate_from_tool_silence(self):
        base = {"action": "search", "query": QUERY, "observed_at": SEEN}
        self.assertEqual(build(dict(base, attempts=[{"via": "host.browser",
                                                     "result": "empty"}]))["status"], "empty")
        silent = build(dict(base, attempts=[{"via": "opencli", "result": "failed",
                                             "code": "NO_CONTENT"}]))
        self.assertEqual((silent["status"], silent["missing"]), ("failed", ["results"]))
        with self.assertRaisesRegex(ValueError, "result=empty"):
            build(dict(base, attempts=[{"via": "host.browser", "result": "ok",
                                        "parts": ["results"]}]))
        with self.assertRaises(ValueError):
            build(dict(base, attempts=[{"via": "host.browser", "result": "empty",
                                        "items": [{"key": KEY, "excerpt": "卡片"}]}]))

    def test_not_attempted_needs_a_reason(self):
        out = build({"action": "read", "key": KEY, "attempts": [],
                     "error": {"code": "SOURCE_STOPPED"}})
        self.assertEqual((out["status"], out["via"], out["missing"]),
                         ("not_attempted", [], list(xs.PARTS["read"])))
        for error in (None, {"code": "TIMEOUT"}, {"code": "NO_ROUTE", "why": "x"}):
            with self.subTest(error=error), self.assertRaises(ValueError):
                build({"action": "read", "key": KEY, "attempts": [], "error": error})

    def test_parts_and_excerpts_must_agree(self):
        with self.assertRaisesRegex(ValueError, "body"):
            build(self.material({"via": "host.browser", "result": "ok", "parts": ["body"]}))
        with self.assertRaisesRegex(ValueError, "parts"):
            build(self.material({"via": "host.browser", "result": "ok", "parts": ["body"],
                                 "items": [{"scope": "body", "excerpt": "正文"},
                                           {"scope": "author_reply", "excerpt": "回复"}]}))
        with self.assertRaises(ValueError):
            build(self.material({"via": "host.browser", "result": "ok"}))
        with self.assertRaises(ValueError):
            build(self.material({"via": "opencli", "result": "failed", "code": "TIMEOUT",
                                 "parts": ["body"]}))
        none_yet = build(self.material({"via": "host.browser", "result": "ok",
                                        "parts": ["author_replies"]}, need=["author_replies"]))
        self.assertEqual((none_yet["status"], none_yet["items"]), ("empty", []))
        cut = build(self.material({"via": "opencli", "result": "partial"},
                                  need=["author_replies"]))
        self.assertEqual((cut["status"], cut["missing"]), ("partial", ["author_replies"]))
        for via in ("opencli", "agent-reach"):
            with self.subTest(via=via), self.assertRaisesRegex(ValueError, "author_replies"):
                build(self.material({"via": via, "result": "ok", "parts": ["author_replies"]},
                                    need=["author_replies"]))

    def test_search_cards_are_keyed_and_deduplicated(self):
        out = build({"action": "search", "query": QUERY, "observed_at": SEEN, "attempts": [
            {"via": "host.browser", "result": "ok", "parts": ["results"], "items": [
                {"url": SIGNED, "excerpt": "两房业主自租"},
                {"url": "/search_result/" + NOTE, "excerpt": "两房业主自租（重复卡片）"},
                {"key": "xiaohongshu:note:" + OTHER, "excerpt": "转租 可重签"}]}]})
        self.assertEqual([i["key"] for i in out["items"]], [KEY, "xiaohongshu:note:" + OTHER])
        self.assertEqual(out["items"][0]["excerpt"], "两房业主自租")
        self.assertEqual(out["input"], {"query": QUERY, "sort": None, "limit": None})
        with self.assertRaises(ValueError):
            build({"action": "search", "query": QUERY, "attempts": [
                {"via": "host.browser", "result": "ok", "parts": ["results"],
                 "items": [{"url": SIGNED, "key": KEY, "excerpt": "卡片"}]}]})
        with self.assertRaises(ValueError):
            build({"action": "search", "url": SIGNED, "attempts": []})

    def test_read_merges_only_identical_excerpts_across_attempts(self):
        body = {"scope": "body", "excerpt": "可以直接签约"}
        out = build(self.material(
            {"via": "opencli", "result": "ok", "parts": ["body"], "items": [body]},
            {"via": "manual", "result": "ok", "parts": ["body", "author_replies"],
             "items": [body, dict(body, scope="author_reply"), dict(body, source_time="2026-12-17")]},
            need=["body", "author_replies"]))
        self.assertEqual([(i["scope"], i["source_time"]) for i in out["items"]],
                         [("body", None), ("author_reply", None), ("body", "2026-12-17")])
        self.assertEqual(out["coverage"], {"returned": 3, "stop_reason": "unknown"})


class RouteTest(unittest.TestCase):
    def test_structured_tools_get_exact_read_only_commands(self):
        plan = xt.route("read", ["opencli", "host.browser", "host.vision"],
                        url=SIGNED + "&utm=share")
        steps = {s["via"]: s for s in plan["steps"]}
        self.assertEqual(steps["opencli"]["parts"], ["body", "author_replies"])
        self.assertEqual([c["argv"] for c in steps["opencli"]["calls"]], [
            ["opencli", "xiaohongshu", "note", SIGNED, "-f", "json"],
            ["opencli", "xiaohongshu", "comments", SIGNED, "--limit", "20", "--with-replies",
             "true", "-f", "json"]])
        self.assertEqual(steps["opencli"]["fallback"], "host.browser")
        self.assertEqual(steps["host.browser"]["parts"], ["share_link"])
        self.assertEqual(steps["host.vision"]["parts"], ["images"])
        self.assertEqual((plan["unavailable"], plan["replacements_left"]), ([], 1))
        search = xt.route("search", ["opencli"], query=QUERY, limit=10)
        self.assertEqual(search["steps"][0]["calls"][0]["argv"], [
            "opencli", "xiaohongshu", "search", QUERY, "--limit", "10", "--sort", "latest",
            "-f", "json"])
        reach = xt.route("search", ["agent-reach"], query=QUERY)
        self.assertEqual(reach["steps"][0]["calls"][0]["argv"],
                         ["agent-reach", "xiaohongshu", "search", QUERY, "--limit", "20"])

    def test_existing_mcp_comes_first(self):
        plan = xt.route("read", ["opencli", "mcp"], url=SIGNED, need=["body", "author_replies"])
        self.assertEqual(plan["steps"][0]["calls"], [{"tool": "get_feed_detail", "arguments": {
            "feed_id": NOTE, "xsec_token": TOKEN, "load_all_comments": True,
            "click_more_replies": True, "limit": 20}}])
        self.assertEqual(plan["steps"][0]["fallback"], "opencli")
        search = xt.route("search", ["mcp", "host.browser"], query=QUERY, sort="comprehensive")
        self.assertEqual(search["steps"][0]["calls"][0], {"tool": "search_feeds", "arguments": {
            "keyword": QUERY, "filters": {"sort_by": "综合"}}})

    def test_missing_vision_and_unsigned_links_are_reported(self):
        plan = xt.route("read", ["opencli", "host.browser"], url=SIGNED)
        self.assertEqual(plan["unavailable"], ["images"])
        unsigned = xt.route("read", ["opencli", "host.browser"], url="/explore/" + NOTE)
        self.assertEqual([s["via"] for s in unsigned["steps"]], ["host.browser"])
        self.assertEqual(unsigned["steps"][0]["calls"],
                         [{"open": "https://www.xiaohongshu.com/explore/" + NOTE}])
        self.assertIn("xsec_token", unsigned["hint"])
        alone = xt.route("read", ["opencli"], url="/explore/" + NOTE)
        self.assertEqual((alone["steps"], len(alone["unavailable"])), ([], 4))

    def test_blocks_and_final_errors_stop_the_source(self):
        for code in sorted(xs.BLOCK | xs.FINAL):
            plan = xt.route("search", ["opencli", "mcp", "host.browser"], query=QUERY,
                            tried=[("opencli", code)])
            with self.subTest(code=code):
                self.assertEqual((plan["stop"]["code"], plan["steps"], plan["unavailable"]),
                                 (code, [], ["results"]))
        reason = xt.route("search", ["host.browser"], query=QUERY,
                          tried=[("host.browser", "CAPTCHA")])["stop"]["reason"]
        self.assertIn("不换工具", reason)

    def test_one_replacement_from_an_independent_path(self):
        have = ["agent-reach", "opencli", "host.browser", "host.vision"]
        plan = xt.route("search", have, query=QUERY, tried=[("agent-reach", "TIMEOUT")])
        self.assertEqual([s["via"] for s in plan["steps"]], ["host.browser"])
        self.assertEqual((plan["replacements_left"], plan["steps"][0]["fallback"]), (0, None))
        spent = xt.route("search", have, query=QUERY,
                         tried=[("opencli", "TIMEOUT"), ("host.browser", "TOOL_ERROR")])
        self.assertEqual(spent["stop"]["code"], "TOOL_ERROR")
        browser = xt.route("read", have, url=SIGNED, tried=[("host.browser", "TIMEOUT")])
        self.assertNotIn("host.vision", [s["via"] for s in browser["steps"]])
        self.assertEqual(browser["unavailable"], ["images", "share_link"])

    def test_a_user_chosen_tool_is_never_switched(self):
        plan = xt.route("read", ["opencli", "host.browser"], url=SIGNED, only="opencli")
        self.assertEqual([s["via"] for s in plan["steps"]], ["opencli"])
        self.assertEqual((plan["steps"][0]["fallback"], plan["replacements_left"]), (None, 0))
        failed = xt.route("read", ["opencli", "host.browser"], url=SIGNED, only="opencli",
                          tried=[("opencli", "TIMEOUT")])
        self.assertEqual(failed["stop"]["code"], "TIMEOUT")
        with self.assertRaises(ValueError):
            xt.route("read", ["host.browser"], url=SIGNED, only="opencli")

    def test_inputs_are_checked(self):
        for kwargs in (dict(query="-v"), dict(query="请联系13800000000"), dict(query=" 空格"),
                       dict(query=QUERY, limit=0), dict(query=QUERY, limit=51),
                       dict(query=QUERY, sort="hot"), dict(query=QUERY, limit=True),
                       dict(query=QUERY, tried=[("opencli", "OOPS")]),
                       dict(query=QUERY, tried=[("curl", "TIMEOUT")])):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                xt.route("search", ["opencli"], **kwargs)
        for args in ((["chrome"],), (["opencli", "opencli"],)):
            with self.assertRaises(ValueError):
                xt.route("search", *args, query=QUERY)
        with self.assertRaises(ValueError):
            xt.route("comment", ["opencli"], query=QUERY)
        with self.assertRaises(ValueError):
            xt.route("read", ["opencli"], url=SIGNED + "&xsec_token=again")

    def test_every_planned_call_passes_the_allowlist(self):
        paths = ["mcp", "opencli", "agent-reach", "host.browser", "host.vision"]
        for size in range(1, len(paths) + 1):
            for have in itertools.combinations(paths, size):
                for plan in (xt.route("search", have, query=QUERY),
                             xt.route("read", have, url=SIGNED),
                             xt.route("read", have, url="/explore/" + NOTE)):
                    for step in plan["steps"]:
                        for call in step["calls"]:
                            with self.subTest(call=call):
                                self.assertTrue(xt.check_call(dict(call, via=step["via"])))


class CheckCallTest(unittest.TestCase):
    def cli(self, via, *args):
        return {"via": via, "argv": [via, "xiaohongshu", *args]}

    def test_allowed_forms(self):
        for call in (self.cli("opencli", "search", QUERY, "--limit=10", "--format=json"),
                     self.cli("opencli", "search", QUERY, "--publish-time", "week", "-f", "json"),
                     self.cli("opencli", "comments", SIGNED, "--with-replies", "false", "-f",
                              "json"),
                     self.cli("agent-reach", "search", "大冲", "房东直租", "--limit", "5"),
                     self.cli("agent-reach", "read", SIGNED, "--backend", "opencli"),
                     {"via": "mcp", "tool": "search_feeds", "arguments": {"keyword": QUERY}},
                     {"via": "mcp", "tool": "get_feed_detail",
                      "arguments": {"feed_id": NOTE, "xsec_token": TOKEN}},
                     {"via": "host.browser", "open": SIGNED}):
            with self.subTest(call=call):
                self.assertTrue(xt.check_call(call))

    def test_writes_private_data_and_odd_options_are_refused(self):
        refused = [self.cli("opencli", cmd, SIGNED, "-f", "json") for cmd in (
            "comment", "comment-delete", "delete-note", "publish", "follow", "unfollow",
            "download", "user", "feed", "notifications", "saved", "liked", "creator-stats",
            "draft-delete")]
        refused += [
            self.cli("opencli", "search", QUERY, "--scope", "seen", "-f", "json"),
            self.cli("opencli", "search", QUERY, "--location", "nearby", "-f", "json"),
            self.cli("opencli", "search", QUERY, "-f", "table"),
            self.cli("opencli", "search", QUERY),
            self.cli("opencli", "search", QUERY, "--trace", "on", "-f", "json"),
            self.cli("opencli", "search", QUERY, "--limit", "99", "-f", "json"),
            self.cli("opencli", "search", QUERY, "--limit", "5", "--limit", "6", "-f", "json"),
            self.cli("opencli", "search", "大冲", "--", "--scope", "-f", "json"),
            self.cli("opencli", "note", "/explore/" + NOTE, "-f", "json"),
            self.cli("opencli", "note", SIGNED, "--with-replies", "true", "-f", "json"),
            {"via": "opencli", "argv": ["/usr/local/bin/opencli", "xiaohongshu", "search",
                                        QUERY, "-f", "json"]},
            {"via": "opencli", "argv": ["opencli", "twitter", "search", QUERY, "-f", "json"]},
            {"via": "opencli", "argv": "opencli xiaohongshu search 大冲"},
            self.cli("agent-reach", "login", SIGNED), self.cli("agent-reach", "configure", "x"),
            self.cli("agent-reach", "search", QUERY, "--backend", "public-web"),
            self.cli("agent-reach", "search", QUERY, "-f", "json"),
            {"via": "host.vision", "open": SIGNED}, {"via": "manual", "argv": []},
            {"via": "host.browser", "open": "https://example.com/explore/" + NOTE},
            {"via": "host.browser",
             "open": "https://www.xiaohongshu.com/search_result?keyword=a&scope=seen"},
            {"via": "host.browser", "open": "/explore/" + NOTE}]
        for tool in ("publish_content", "post_comment_to_feed", "reply_comment_in_feed",
                     "like_feed", "favorite_feed", "delete_cookies", "user_profile",
                     "get_my_profile", "list_notifications", "get_login_qrcode",
                     "check_login_status", "publish_with_video", ["search_feeds"]):
            refused.append({"via": "mcp", "tool": tool, "arguments": {"keyword": QUERY}})
        refused += [
            {"via": "mcp", "tool": "search_feeds",
             "arguments": {"keyword": QUERY, "filters": {"search_scope": "已看过"}}},
            {"via": "mcp", "tool": "search_feeds",
             "arguments": {"keyword": QUERY, "filters": {"location": "同城"}}},
            {"via": "mcp", "tool": "get_feed_detail",
             "arguments": {"feed_id": "A" * 24, "xsec_token": TOKEN}},
            {"via": "mcp", "tool": "get_feed_detail",
             "arguments": {"feed_id": NOTE, "xsec_token": TOKEN, "comment": "好"}},
            {"via": "mcp", "tool": "get_feed_detail",
             "arguments": {"feed_id": NOTE, "xsec_token": TOKEN, "limit": 500}}]
        for call in refused:
            with self.subTest(call=call), self.assertRaises(ValueError):
                xt.check_call(call)

    def test_tool_lists_are_filtered(self):
        names = ["publish_content", "search_feeds", "like_feed", "get_feed_detail",
                 "user_profile", "delete_cookies"]
        self.assertEqual(xt.filter_tools("mcp", names), ["search_feeds", "get_feed_detail"])
        self.assertEqual(xt.filter_tools("opencli", ["xiaohongshu publish",
                                                     "xiaohongshu note"]), ["xiaohongshu note"])


class OpenCliTest(unittest.TestCase):
    def run_cli(self, command, payload, code=0, **kwargs):
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        return xt.opencli_attempt(command, text, code, observed_at=SEEN, **kwargs)

    def test_search_rows_become_masked_cards(self):
        rows = [{"rank": 1, "title": "大冲两房出租 电话13800000000", "author": "房东小王",
                 "url": f"https://www.xiaohongshu.com/search_result/{NOTE}?xsec_token={TOKEN}",
                 "author_url": "https://www.xiaohongshu.com/user/profile/" + "a" * 24,
                 "published_at": "2026-12-17"},
                {"title": "同一篇的第二张卡片", "url": "/explore/" + NOTE, "published_at": ""},
                {"title": "转租可与房东重签", "url": "/explore/" + OTHER,
                 "published_at": "2027-01-01"}]
        attempt = self.run_cli("search", {"ok": True, "data": rows})
        self.assertEqual((attempt["result"], attempt["parts"]), ("ok", ["results"]))
        self.assertEqual([i["key"] for i in attempt["items"]],
                         [KEY, "xiaohongshu:note:" + OTHER])
        self.assertEqual([i["source_time"] for i in attempt["items"]], ["2026-12-17", None])
        text = json.dumps(attempt, ensure_ascii=False)
        for secret in ("13800000000", "房东小王", "xsec", "profile"):
            self.assertNotIn(secret, text)
        partial = self.run_cli("search", rows + [{"title": "主页", "url": "/user/profile/x"}])
        self.assertEqual((partial["result"], partial["parts"]), ("partial", []))
        out = build({"action": "search", "query": QUERY, "observed_at": SEEN,
                     "attempts": [attempt]})
        self.assertEqual((out["status"], out["via"]), ("ok", ["opencli"]))

    def test_errors_map_to_stop_or_retry_codes(self):
        def envelope(code, exit_code):
            return {"ok": False, "error": {"code": code, "message": "m", "exitCode": exit_code}}

        cases = [(envelope("AUTH_REQUIRED", 77), 77, "blocked", "NEED_LOGIN"),
                 (envelope("TIMEOUT", 77), 77, "blocked", "NEED_LOGIN"),
                 (envelope("CAPTCHA", 77), 77, "blocked", "CAPTCHA"),
                 (envelope("PLATFORM_BLOCKED", 1), 1, "blocked", "ACCESS_RESTRICTED"),
                 *[({"error": {"code": c}}, 75, "blocked", c) for c in xs.BLOCK],
                 (envelope("SECURITY_BLOCK", 1), 1, "blocked", "ACCESS_RESTRICTED"),
                 (envelope("EMPTY_RESULT", 66), 66, "failed", "NO_CONTENT"),
                 (envelope("COUNTS_NOT_LOADED", 1), 1, "failed", "TOOL_ERROR"),
                 (envelope("BROWSER_CONNECT", 69), 69, "failed", "TOOL_UNAVAILABLE"),
                 (envelope("SESSION_BUSY", 75), 75, "failed", "BUSY"),
                 (envelope("ARGUMENT", 2), 2, "failed", "BAD_INPUT"),
                 (envelope("LOGIN_WALL", 77), 0, "blocked", "NEED_LOGIN"),
                 ("", 75, "failed", "TIMEOUT"), ("", 77, "blocked", "NEED_LOGIN"),
                 ("not json", 0, "failed", "TOOL_ERROR"), ([], 0, "failed", "NO_CONTENT"),
                 ({"rows": 1}, 0, "failed", "TOOL_ERROR"), ("", 9, "failed", "TOOL_ERROR")]
        for payload, code, result, mapped in cases:
            with self.subTest(payload=payload, code=code):
                attempt = self.run_cli("search", payload, code)
                self.assertEqual((attempt["result"], attempt["code"], attempt["items"]),
                                 (result, mapped, []))
        out = build({"action": "search", "query": QUERY, "attempts": [self.run_cli(
            "search", envelope("EMPTY_RESULT", 66), 66)]})
        self.assertNotEqual(out["status"], "empty")

    def test_note_excerpts_must_be_quoted_from_the_output(self):
        rows = [{"field": "title", "value": "大冲新城花园 两房"},
                {"field": "author", "value": "房东小王"},
                {"field": "content", "value": "我是业主。\n更正月租为5400元，固定月费另收100元。"},
                {"field": "date", "value": "编辑于 3天前 广东"},
                {"field": "images", "value": ["https://sns-img.example/1.jpg"]}]
        attempt = self.run_cli("note", rows, excerpts=["更正月租为5400元，固定月费另收100元"])
        self.assertEqual((attempt["parts"], attempt["items"][0]["source_time"]),
                         (["body"], "2026-12-15"))
        self.assertNotIn("房东小王", json.dumps(attempt, ensure_ascii=False))
        no_images = self.run_cli("note", rows[:4], excerpts=["我是业主。"])
        self.assertEqual(no_images["parts"], ["body"])
        for excerpts in ((), ("月租5000元",), ("我是业主。 更正月租为5400元" + "，" * 130,)):
            with self.subTest(excerpts=excerpts), self.assertRaises(ValueError):
                self.run_cli("note", rows, excerpts=excerpts)
        out = build({"action": "read", "url": SIGNED, "observed_at": SEEN,
                     "attempts": [attempt]})
        self.assertEqual(out["missing"], ["author_replies", "images", "share_link"])

    def read(self, *attempts, need):
        return build({"action": "read", "url": SIGNED, "observed_at": SEEN, "need": need,
                      "attempts": list(attempts)})

    def test_comments_keep_only_the_authors_replies(self):
        rows = printed(comment("还在吗", time="昨天 20:00"),
                       comment("在的，原业主可以另签", AUTHOR, reply=True))
        attempt = self.run_cli("comments", rows, excerpts=["原业主可以另签"], author_id=AUTHOR)
        self.assertEqual(attempt["items"], [{"scope": "author_reply", "excerpt": "原业主可以另签",
                                             "source_time": "2026-12-17"}])
        text = json.dumps(attempt, ensure_ascii=False)
        for secret in ("房东小王", "profile", AUTHOR, VISITOR):
            self.assertNotIn(secret, text)
        # Same nickname, other account: a visitor's words never pass as the author's.
        with self.assertRaises(ValueError):
            self.run_cli("comments", rows, excerpts=["还在吗"], author_id=AUTHOR)
        with self.assertRaises(ValueError):
            self.run_cli("comments", rows, excerpts=[])
        # A row without a readable account cannot be attributed, even with the same text.
        unknown = printed(comment("还在吗"), comment("在的，原业主可以另签", "", reply=True))
        with self.assertRaises(ValueError):
            self.run_cli("comments", unknown, excerpts=["原业主可以另签"], author_id=AUTHOR)

    def test_comment_rows_never_prove_every_author_reply_was_read(self):
        # The JSON has rows only: no total, hasMore or stalled scroll. A list shorter than
        # --limit used to count as the whole thread.
        cases = {
            "author replied, shorter than limit": (
                printed(comment("还在吗"), comment("在的，原业主可以另签", AUTHOR, reply=True)),
                ["原业主可以另签"], 20),
            "no author rows, shorter than limit": (
                printed(comment("还在吗"), comment("同问", reply=True)), [], 50),
            "capped at limit": (printed(*[comment(f"第{i}条") for i in range(3)]), [], 3),
        }
        for name, (payload, excerpts, limit) in cases.items():
            with self.subTest(name):
                attempt = self.run_cli("comments", payload, excerpts=excerpts,
                                       author_id=AUTHOR, limit=limit)
                self.assertEqual((attempt["result"], attempt["parts"], len(attempt["items"])),
                                 ("partial", [], len(excerpts)))
                out = self.read(attempt, need=["author_replies"])
                self.assertEqual((out["status"], out["missing"], out["error"]),
                                 ("partial", ["author_replies"], None))

    def test_an_empty_comment_list_is_not_zero_replies(self):
        # Printed alike for no comments, an unreadable total and image-only threads.
        for payload in ([], {"ok": True, "data": []}):
            with self.subTest(payload=payload):
                attempt = self.run_cli("comments", payload, author_id=AUTHOR)
                self.assertEqual((attempt["result"], attempt["code"], attempt["parts"]),
                                 ("failed", "NO_CONTENT", []))
                out = self.read(attempt, need=["author_replies"])
                self.assertEqual((out["status"], out["missing"]), ("failed", ["author_replies"]))

    def test_only_a_full_read_elsewhere_completes_author_replies(self):
        note = self.run_cli("note", [{"field": "content", "value": "我是业主，两房出租"}],
                            excerpts=["我是业主"])
        replies = self.run_cli(
            "comments", printed(comment("还在吗"), comment("在的，原业主可以另签", AUTHOR,
                                                               reply=True)),
            excerpts=["原业主可以另签"], author_id=AUTHOR)
        need = ["body", "author_replies"]
        gap = self.read(note, replies, need=need)
        self.assertEqual((gap["status"], gap["missing"], gap["error"]),
                         ("partial", ["author_replies"], None))
        self.assertEqual([i["scope"] for i in gap["items"]], ["body", "author_reply"])
        # The user checked the whole thread by hand; the OpenCLI excerpt stays the evidence.
        manual = {"via": "manual", "result": "ok", "parts": ["author_replies"]}
        done = self.read(note, replies, manual, need=need)
        self.assertEqual((done["status"], done["missing"], done["via"]),
                         ("ok", [], ["opencli", "manual"]))
        self.assertEqual(done["items"], gap["items"])
        self.assertEqual(valid(done), done)
        # After an empty list, only a page that showed the whole section can confirm none.
        silent = self.run_cli("comments", [], author_id=AUTHOR)
        browser = {"via": "host.browser", "result": "ok", "parts": ["author_replies"]}
        none = self.read(silent, browser, need=["author_replies"])
        self.assertEqual((none["status"], none["missing"], none["error"]), ("empty", [], None))


class PageDateTest(unittest.TestCase):
    def test_shown_dates(self):
        cases = {"2026-12-17": "2026-12-17", "编辑于 2026-12-17 广东": "2026-12-17",
                 "12-17": "2026-12-17", "12-30": "2025-12-30", "3天前 广东": "2026-12-15",
                 "昨天 21:03": "2026-12-17", "前天": "2026-12-16", "刚刚": "2026-12-18",
                 "2026-12-17T20:00:00Z": "2026-12-18", "3周前": None, "2027-01-01": None,
                 "02-30": None, "99999999999天前": None, "": None}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(xs.page_date(text, SEEN), expected)
        self.assertEqual(xs.page_date("2小时前", "2026-12-18T01:00:00+08:00"), "2026-12-17")
        self.assertIsNone(xs.page_date(None, SEEN))


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.dir = root / "sources/xiaohongshu"
        self.dir.mkdir(parents=True)
        for name in ("xhs_source.py", "xhs_tools.py"):
            shutil.copy(SOURCE / name, self.dir / name)
        (root / "core").mkdir()
        shutil.copy(ROOT / "core/routing.py", root / "core")
        shutil.copy(ROOT / "core/coverage.py", root / "core")

    def call(self, *args, data=None, fails=False):
        stdin = data if isinstance(data, str) or data is None else json.dumps(data)
        env = {**os.environ, "PYTHONPATH": "", "PYTHONNOUSERSITE": "1"}
        p = subprocess.run([sys.executable, "-B", str(self.dir / "xhs_source.py"), *args],
                           input=stdin or "", capture_output=True, text=True, timeout=10,
                           env=env, cwd=self.dir)
        self.assertNotIn("Traceback", p.stderr, p.stderr)
        if fails:
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(p.stdout, "")
            self.assertTrue(p.stderr.strip())
            return p.stderr
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_commands_from_a_fresh_copy(self):
        self.assertEqual(self.call("id", SIGNED), {"id": NOTE, "key": KEY})
        self.assertEqual(self.call("validate", data=PLAN), valid(PLAN))
        material = {"action": "search", "query": QUERY, "observed_at": SEEN,
                    "attempts": [{"via": "host.browser", "result": "empty"}]}
        self.assertEqual(self.call("normalize", data=material)["status"], "empty")
        plan = self.call("route", "--action", "search", "--have", "opencli,host.browser",
                         "--query", QUERY, "--tried", "opencli:TIMEOUT")
        self.assertEqual(plan["steps"][0]["via"], "host.browser")
        argv = self.call("route", "--action", "read", "--have", "opencli", "--url", SIGNED)
        call = dict(argv["steps"][0]["calls"][0], via="opencli")
        self.assertEqual(self.call("check-call", data=call), {"allowed": True})
        self.assertIn("get_feed_detail", self.call("allowlist")["mcp"])
        attempt = self.call("opencli-attempt", "search", "--exit-code", "77",
                            "--observed-at", SEEN, data="")
        self.assertEqual(attempt["code"], "NEED_LOGIN")
        replies = self.call("opencli-attempt", "comments", "--exit-code", "0", "--observed-at",
                            SEEN, "--author-id", AUTHOR, "--excerpt", "原业主可以另签",
                            data=printed(comment("在的，原业主可以另签", AUTHOR, reply=True)))
        self.assertEqual((replies["result"], replies["parts"], len(replies["items"])),
                         ("partial", [], 1))

    def test_bad_input_fails_without_output_or_traceback(self):
        self.call("id", "https://example.com/explore/" + NOTE, fails=True)
        self.call("validate", data=dict(PLAN, author="x"), fails=True)
        self.call("validate", data='{"schema": "source-result/1", "schema": "x"}', fails=True)
        self.call("validate", data=json.dumps(PLAN).replace('"error": null', '"error": NaN'),
                  fails=True)
        self.call("validate", data="[" * 100000, fails=True)
        self.call("validate", data="", fails=True)
        self.call("route", "--action", "search", "--have", "opencli", fails=True)
        self.call("route", "--action", "read", "--have", "opencli", "--url", SIGNED,
                  "--query", QUERY, fails=True)
        self.call("check-call", data=self.cli_write(), fails=True)

    def cli_write(self):
        return {"via": "opencli", "argv": ["opencli", "xiaohongshu", "comment", SIGNED, "好"]}

    def test_receipt_tools_work_without_the_tool_module(self):
        (self.dir / "xhs_tools.py").unlink()
        self.assertEqual(self.call("validate", data=PLAN)["status"], "partial")
        self.assertEqual(self.call("id", "/explore/" + NOTE)["id"], NOTE)


class HostsDocTest(unittest.TestCase):
    def test_every_json_example_is_accepted(self):
        text = (SOURCE / "hosts.md").read_text(encoding="utf-8")
        blocks = re.findall(r"```json\n(.*?)```", text, re.S)
        kinds = []
        for block in blocks:
            data = xs.load_json(block)
            with self.subTest(block=block[:60]):
                if "schema" in data:
                    valid(data)
                    kinds.append("receipt")
                elif "attempts" in data:
                    build(data)
                    kinds.append("material")
                else:
                    self.assertTrue(xt.check_call(data))
                    kinds.append("call")
        self.assertGreaterEqual(kinds.count("receipt"), 4)
        self.assertGreaterEqual(kinds.count("material"), 3)
        self.assertIn("call", kinds)

    def test_documented_statuses_and_codes_exist(self):
        text = (SOURCE / "hosts.md").read_text(encoding="utf-8")
        for name in xs.STATUSES + tuple(sorted(xs.CODES)) + xs.VIAS:
            self.assertIn(f"`{name}`", text)


class OfflineTest(unittest.TestCase):
    def test_no_network_or_subprocess(self):
        def refuse(*args, **kwargs):
            raise AssertionError("source layer must not open connections or run tools")

        with mock.patch.object(socket.socket, "connect", refuse), \
                mock.patch.object(socket, "create_connection", refuse), \
                mock.patch.object(subprocess, "Popen", refuse):
            valid(PLAN)
            xt.route("read", list(xs.VIAS), url=SIGNED)
            xt.route("search", list(xs.VIAS), query=QUERY)
            xt.check_call({"via": "host.browser", "open": SIGNED})
            build({"action": "read", "url": SIGNED, "attempts": [
                xt.opencli_attempt("note", json.dumps([{"field": "content", "value": "我是业主"}]),
                                   0, observed_at=SEEN, excerpts=["我是业主"]),
                xt.opencli_attempt("comments", json.dumps(printed(comment("在的", AUTHOR))), 0,
                                   observed_at=SEEN, excerpts=["在的"], author_id=AUTHOR)]})


if __name__ == "__main__":
    unittest.main()
