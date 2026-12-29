"""Static describe contract: every registered action, numbers that match validation, no IO."""

import builtins
import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import describe as d, market, platforms, social, video
from core.catalog import load, read_catalog
from sources.xiaohongshu import xhs_tools
from sources.xiaohongshu.xhs_source import PARTS as XHS_PARTS
if __name__ != "__main__":
    del sys.path[0]

ALL = [(s, a) for s in d.SOURCES for a in d.actions(s)]


def checked(module, action, params):
    """Validated parameters, the way routes() sees them."""
    if hasattr(module, "_params"):
        return module._params(action, params)
    return video.check(action, params, module.resolve)


class DescribeContractTest(unittest.TestCase):
    def test_every_catalog_action_is_described(self):
        catalog = load()["sources"]
        self.assertEqual(set(d.SOURCES), set(catalog))
        self.assertEqual(sorted(ALL), sorted((s, a) for s, spec in catalog.items() for a in spec["actions"]))
        self.assertTrue(ALL)
        self.assertFalse(any("actions" in spec for spec in read_catalog()["sources"].values()))
        for source, action in ALL:
            with self.subTest(source=source, action=action):
                out = d.describe(source, action)
                self.assertEqual(json.loads(json.dumps(out, allow_nan=False)), out)
                self.assertEqual((out["source"], out["action"], out["static"]), (source, action, True))
                self.assertTrue(out["params"] and out["paths"] and out["example"]["params"])
                self.assertIn("manual", out["paths"])
                orders = [p["order"] for p in out["paths"].values()]
                self.assertEqual(orders, list(range(1, len(orders) + 1)))
                for via, path in out["paths"].items():
                    self.assertIn(path["login"], d.LOGIN)
                    self.assertIn(path["account"], d.ACCOUNT)
                    self.assertIs(type(path["metered"]), bool)
                    self.assertEqual(path["metered"], "quota" in path)
                    self.assertIn(path["runner"], ("agent", "host", "user"))
                for spec in out["params"].values():
                    self.assertIs(type(spec["required"]), bool)

    def test_unknown_source_or_action(self):
        for source, action in (("weibo", "search"), ("taobao", "read"), ("x", "answers")):
            with self.assertRaises(ValueError):
                d.describe(source, action)

    def test_no_files_tools_or_network(self):
        def refuse(*args, **kwargs):
            raise AssertionError("describe must stay static")
        with patch.object(builtins, "open", refuse), patch.object(subprocess, "Popen", refuse), \
                patch.object(socket.socket, "connect", refuse):
            for source, action in ALL:
                d.describe(source, action)

    def test_login_is_a_requirement_not_a_state(self):
        out = d.describe("x", "read")
        self.assertIn("不是当前登录状态", out["note"])
        self.assertFalse({"logged_in", "available", "installed"} & set(out["paths"]["opencli"]))
        self.assertEqual(out["paths"]["opencli"]["login"], "required")
        self.assertEqual(d.describe("taobao", "search")["paths"]["opencli"]["login"], "unknown")
        cart = d.describe("taobao", "cart")
        self.assertEqual(list(cart["params"]), ["limit"])
        self.assertEqual(cart["paths"]["opencli"]["login"], "required")
        self.assertEqual(cart["paths"]["opencli"]["never"], ["item_id", "sku_id", "quantity"])


class ParamsMatchValidationTest(unittest.TestCase):
    """Numbers in describe come from the same constants that routes() enforces."""

    def test_limits_defaults_and_query_length(self):
        for source in platforms.SOURCES:
            module = platforms.adapter(source)
            for action in module.ACTIONS:
                out = d.describe(source, action)
                example = out["example"]["params"]
                routes = module.routes(action, dict(example))
                vias = [s["via"] for s in routes]
                self.assertEqual(list(out["paths"]), list(dict.fromkeys(vias + ["manual"])))
                limit = out["params"].get("limit")
                with self.subTest(source=source, action=action, limit=limit):
                    if limit is None:
                        with self.assertRaises(ValueError):
                            module.routes(action, {**example, "limit": 1})
                    elif limit.get("ignored"):
                        self.assertEqual(module.routes(action, {**example, "limit": limit["max"]}), routes)
                        with self.assertRaises(ValueError):
                            module.routes(action, {**example, "limit": limit["max"] + 1})
                    else:
                        self.assertEqual(checked(module, action, example)["limit"], limit["default"])
                        module.routes(action, {**example, "limit": limit["max"]})
                        with self.assertRaises(ValueError):
                            module.routes(action, {**example, "limit": limit["max"] + 1})
                    query = out["params"].get("query")
                    if query:
                        module.routes(action, {**example, "query": "a" * query["max_length"]})
                        with self.assertRaises(ValueError):
                            module.routes(action, {**example, "query": "a" * (query["max_length"] + 1)})
                        if query["min_length"] > 1:
                            with self.assertRaises(ValueError):
                                module.routes(action, {**example, "query": "a" * (query["min_length"] - 1)})

    def test_xiaohongshu_params_follow_route(self):
        search = d.describe("xiaohongshu", "search")["params"]
        xhs_tools.route("search", ["opencli"], query="a" * search["query"]["max_length"],
                        limit=search["limit"]["max"])
        with self.assertRaises(ValueError):
            xhs_tools.route("search", ["opencli"], query="a", limit=search["limit"]["max"] + 1)
        with self.assertRaises(ValueError):
            xhs_tools.route("search", ["opencli"], query="a" * (search["query"]["max_length"] + 1))
        read = d.describe("xiaohongshu", "read")["params"]
        url = d.describe("xiaohongshu", "read")["example"]["params"]["url"]
        xhs_tools.route("read", ["host.browser"], url=url, comment_limit=read["comment_limit"]["max"])
        with self.assertRaises(ValueError):
            xhs_tools.route("read", ["host.browser"], url=url, comment_limit=read["comment_limit"]["max"] + 1)


class PlatformFactsTest(unittest.TestCase):
    def test_taobao_reviews(self):
        out = d.describe("taobao", "reviews")
        self.assertEqual(out["params"]["limit"]["max"], platforms.adapter("taobao").LIMITS["reviews"])
        self.assertIn("第一页", out["params"]["limit"]["means"])
        tool, page = out["paths"]["opencli"], out["paths"]["host.browser"]
        self.assertEqual(tool["never"], ["negative_reviews", "followups"])
        self.assertIn("negative_reviews", page["evidence"]["parts"])
        self.assertEqual(out["evidence"]["fields"]["excerpt"]["max_length"], 150)
        self.assertTrue(d.describe("taobao", "detail")["params"]["limit"]["ignored"])

    def test_x_read_excerpt_caps(self):
        out = d.describe("x", "read")
        limit = out["params"]["limit"]
        self.assertEqual(limit["max"], platforms.adapter("x").MAX_LIMIT["read"])
        for number in (social.POST_EXCERPTS, social.MATERIAL_EXCERPTS, social.MAX_EXCERPT):
            self.assertIn(str(number), limit["means"])
        self.assertEqual(out["paths"]["opencli"]["never"], ["comments"])

    def test_zhihu_metering(self):
        search, answers, read = (d.describe("zhihu", a) for a in ("search", "answers", "read"))
        cli = search["paths"]["zhihu-cli"]
        self.assertEqual((cli["metered"], cli["quota"], cli["run_flags"]), (True, "zhihu_search", ["--allow-metered"]))
        self.assertTrue(search["paths"]["zhihu-mcp"]["metered"])
        self.assertNotIn("run_flags", search["paths"]["zhihu-mcp"])
        self.assertEqual(answers["paths"]["zhihu-cli"]["quota"], "question_discovery")
        self.assertFalse(answers["paths"]["host.browser"]["metered"])
        self.assertEqual(list(read["paths"]), ["host.browser", "manual"])

    def test_xiaohongshu_unsigned_links(self):
        out = d.describe("xiaohongshu", "read")
        self.assertIn("xsec_token", out["params"]["url"]["means"])
        self.assertIn("xsec_token", " ".join(out["paths"]["opencli"]["limits"]))
        self.assertEqual(out["paths"]["opencli"]["runner"], "host")
        self.assertEqual(out["paths"]["host.vision"]["evidence"]["scope"], ["body", "author_reply", "image"])
        self.assertEqual(out["paths"]["opencli"]["evidence"]["scope"], ["body", "author_reply"])
        self.assertEqual([v for v, p in out["paths"].items() if "images" in p["evidence"]["parts"]],
                         ["host.vision", "manual"])
        self.assertEqual(out["evidence"]["parts"], list(XHS_PARTS["read"]))

    def test_videos_read_existing_captions_only(self):
        for source in ("bilibili", "youtube"):
            out = d.describe(source, "read")
            self.assertIn("只读已有字幕", " ".join(out["about"]))
            self.assertNotIn("host.browser", out["paths"])
            self.assertEqual(out["evidence"]["tracks"], list(video.TRACKS))
            self.assertNotIn("limit", out["params"])
        bili = d.describe("bilibili", "read")["paths"]
        self.assertEqual(bili["opencli"]["run_flags"], ["--media-blocked"])
        self.assertNotIn("run_flags", bili["opencli-text"])
        self.assertEqual(d.describe("bilibili", "search")["paths"]["opencli"]["run_flags"], ["--media-blocked"])

    def test_market_single_item_limit_range(self):
        out = d.describe("1688", "detail")
        self.assertEqual(out["params"]["limit"]["max"], market.MAX_ITEMS)
        self.assertEqual(out["paths"]["opencli"]["never"], ["variant", "shipping", "spec_table"])
        self.assertIn("city", d.describe("xianyu", "search")["params"])


if __name__ == "__main__":
    unittest.main()
