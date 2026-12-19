"""Integration of action discovery, offline routing and observed evidence windows."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "skills/shopping/scripts")]
from core import platforms, video
from core.catalog import load
from comparison import compare
from evidence import prepare
from sources.xiaohongshu import xhs_tools
del sys.path[:2]

ID = "900000000001"
QUESTION = "https://www.zhihu.com/question/100000001"
ANSWER = QUESTION + "/answer/200000001"
SIGNED = "https://www.xiaohongshu.com/explore/" + "0" * 24 + "?xsec_token=fakeToken1"


class LocalCliTest(unittest.TestCase):
    def cli(self, *args):
        proc = subprocess.run([sys.executable, "-B", str(ROOT / "agent.py"), *args],
                              env={**os.environ, "PATH": "", "PERSONAL_AGENT_ZHIHU_CLI": ""},
                              text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_every_description_has_offline_checks(self):
        with patch.object(platforms.shutil, "which", return_value=None), \
                patch.object(platforms.subprocess, "run", side_effect=AssertionError("tool ran")):
            for source, spec in load()["sources"].items():
                for action in spec["actions"]:
                    with self.subTest(source=source, action=action):
                        info = platforms.describe_action(source, action)
                        self.assertFalse(info["access_checked"])
                        for path in info["paths"].values():
                            self.assertIn(path["local"], (True, False, None))

    def test_cli_routes_only_to_declared_browser(self):
        info = self.cli("source", "taobao", "describe", "--action", "reviews")
        self.assertEqual(info["paths"]["opencli"]["window"], "first_page")
        self.assertFalse(info["paths"]["opencli"]["local"])
        args = ("source", "taobao", "route", "--local", "--action", "sku", "--target", ID)
        self.assertEqual(self.cli(*args, "--have", "opencli")["unavailable"], "NO_ROUTE")
        out = self.cli(*args, "--have", "opencli,host.browser")
        self.assertEqual([step["via"] for step in out["steps"]], ["host.browser"])
        self.assertEqual(out["steps"], platforms.routes("taobao", "sku", {"target": ID})[1:])
        self.assertFalse(out["access_checked"])

    def test_shopping_and_xhs_share_preflight(self):
        plan = self.cli("skill", "shopping", "plan", "--local", "--query", "示例水壶",
                        "--have", "host.browser,opencli,zhihu-cli")
        self.assertFalse(plan["executed"])
        for item in plan["products"] + plan["experience"]:
            self.assertFalse(item["access_checked"])
            self.assertTrue(all(s["via"] == "host.browser" for s in item["steps"]))
        self.assertEqual(plan["experience"][0]["unavailable"], "NO_ROUTE")
        info = self.cli("source", "xiaohongshu", "describe", "--action", "read")
        self.assertFalse(info["paths"]["opencli"]["local"])
        out = self.cli("source", "xiaohongshu", "route", "--local", "--action", "search",
                       "--have", "opencli,host.browser", "--query", "示例水壶")
        self.assertEqual(out["steps"][0]["via"], "host.browser")

    def test_xhs_note_and_comments_are_independent(self):
        options = dict(url=SIGNED, need=["body", "author_replies"], local=True)
        tools = ["opencli", "agent-reach", "host.browser"]
        with patch.object(platforms.shutil, "which", return_value="/fake"), \
                patch.object(platforms, "_opencli_reads", return_value=["note"]):
            result = xhs_tools.route("read", tools, **options)
            self.assertEqual([(s["via"], s["parts"]) for s in result["steps"]],
                             [("opencli", ["body"]), ("host.browser", ["author_replies"])])
            self.assertNotIn("fakeToken1", str(result["preflight"]))
            only = xhs_tools.route("read", tools, only="opencli", **options)
            self.assertEqual(only["unavailable"], ["author_replies"])
            self.assertEqual(len(only["steps"]), 1)
            self.assertIsNone(only["steps"][0]["fallback"])
            self.assertTrue(xhs_tools.check_call(dict(only["steps"][0]["calls"][0], via="opencli")))
            stopped = xhs_tools.route("read", tools, tried=[("opencli", "NEED_LOGIN")], **options)
            self.assertEqual(stopped["steps"], [])
            self.assertEqual(stopped["stop"]["code"], "NEED_LOGIN")


class CoverageTest(unittest.TestCase):
    def reviews(self, data, via="opencli"):
        return platforms.normalize("taobao", "reviews", {"target": ID, "limit": 20}, via, data)

    def test_first_page_survives_shopping_and_cannot_be_relabelled(self):
        result = self.reviews([{"content": "洗后尺寸未变", "spec": "白色", "date": "2026-12-01"}])
        self.assertEqual(result["coverage"], {"returned": 1, "limit": 20, "window": "first_page",
                                             "stop_reason": "tool_limit"})
        entry, = compare(prepare([result]))["coverage"]
        self.assertEqual(entry["missing"], ["negative_reviews", "followups"])
        for field, value in result["coverage"].items():
            self.assertEqual(entry[field], value)
        bad = deepcopy(result)
        bad.update(missing=[], status="ok", attempts=[{"via": "opencli", "result": "ok"}])
        with self.assertRaises(ValueError):
            prepare([bad])
        for changes in ({"returned": True}, {"returned": 0}, {"limit": 10}, {"window": "all"},
                        {"stop_reason": "end_of_list"}, {"raw": "upstream message"}):
            bad = deepcopy(result)
            bad["coverage"].update(changes)
            with self.assertRaises(ValueError):
                prepare([bad])
        del result["coverage"]
        self.assertNotIn("stop_reason", prepare([result])["coverage"][0])

    def test_successful_first_screen_does_not_mean_exhausted(self):
        row = {"goods_id": ID, "title": "示例四件套"}
        result = platforms.normalize("pinduoduo", "search", {"query": "四件套"}, "opencli", [row])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["coverage"]["window"], "first_screen")
        self.assertEqual(result["coverage"]["stop_reason"], "tool_limit")
        platforms.validate_result(result)
        smaller = platforms.normalize("pinduoduo", "search", {"query": "四件套", "limit": 1}, "opencli", [row])
        self.assertEqual(smaller["coverage"], {"window": "first_screen", "returned": 1,
                                              "limit": 1, "stop_reason": "user_limit"})
        platforms.validate_result(smaller)

    def test_terminal_reasons_are_distinct(self):
        for data, via, status in (([], "opencli", "failed"), ({"empty": True}, "host.browser", "empty"),
                                  ({"error": "NEED_LOGIN"}, "opencli", "blocked"),
                                  ({"error": "NO_ROUTE"}, "opencli", "not_attempted")):
            result = self.reviews(data, via)
            self.assertEqual(result["coverage"], {"returned": 0, "limit": 20, "stop_reason": status})
            platforms.validate_result(result)
            result["coverage"]["stop_reason"] = "end_of_list"
            with self.assertRaises(ValueError):
                platforms.validate_result(result)

    def test_only_explicit_paging_proves_end(self):
        row = {"Url": ANSWER, "ContentToken": "200000001", "Summary": "先核对规格"}
        for paging, rows, reason in (({"IsEnd": True}, [row], "end_of_list"),
                                     ({"IsEnd": True}, [row, row], "unknown"),
                                     ({"IsEnd": False, "NextOffset": 1}, [row], "tool_limit"),
                                     ({"IsEnd": False}, [row], "unknown"), ({}, [row], "unknown")):
            result = platforms.normalize("zhihu", "answers", {"target": QUESTION, "limit": 5},
                                         "zhihu-cli", {"Data": {"Items": rows, "Paging": paging}})
            self.assertEqual(result["coverage"]["stop_reason"], reason)
            platforms.validate_result(result)

    def test_host_cutoff_and_user_limit_do_not_prove_end(self):
        for limit, cut, reason in ((2, True, "host_cutoff"), (1, False, "user_limit"), (2, False, "unknown")):
            result = platforms.normalize("zhihu", "answers", {"target": QUESTION, "limit": limit},
                                         "host.browser", {"items": [{"url": ANSWER}], "truncated": cut})
            self.assertEqual(result["coverage"]["stop_reason"], reason)
            platforms.validate_result(result)
            result["coverage"]["stop_reason"] = "end_of_list"
            with self.assertRaises(ValueError):
                platforms.validate_result(result)

    def test_excerpt_count_is_not_a_comment_limit_or_a_complete_video(self):
        url = "https://x.com/i/status/1866000000000000001"
        post = platforms.normalize("x", "read", {"target": url, "limit": 1}, "manual",
                                   {"url": url, "excerpts": ["样例正文"]})
        self.assertEqual(post["coverage"], {"returned": 1, "stop_reason": "unknown"})
        url = "https://www.youtube.com/watch?v=TestVideo01"
        receipt = platforms.normalize("youtube", "read", {"target": url}, "manual",
                                      {"url": url, "subtitles": "仅有片段", "truncated": True})
        digest = video.digest_input(receipt)
        self.assertEqual(digest["coverage"], {"returned": 1, "stop_reason": "host_cutoff"})
        self.assertIn("full_text", digest["missing"])
