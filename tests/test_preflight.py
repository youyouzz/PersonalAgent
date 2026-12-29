"""Local preflight for declared read paths: file checks only, no tool, network or login."""

import json
import os
from pathlib import Path
import socket
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import preflight, platforms
from sources.youtube import captions as youtube_captions
del sys.path[0]

ID = "900000000001"
SKU = {"target": ID}
SEARCH = {"query": "示例四件套", "limit": 5}
VIDEO = {"target": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}


def _no_tools(*_, **__):
    raise AssertionError("preflight must not start a tool or open a connection")


class PreflightTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.tool = self.tmp / "opencli/dist/src/main.js"
        self.tool.parent.mkdir(parents=True)
        self.tool.touch()
        self.manifest = self.tmp / "opencli/cli-manifest.json"
        self.which = {"opencli": str(self.tool)}
        for target, name in ((subprocess, "run"), (subprocess, "Popen"),
                             (socket, "socket"), (socket, "create_connection")):
            p = patch.object(target, name, side_effect=_no_tools)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(preflight.shutil, "which", side_effect=lambda name: self.which.get(name))
        p.start()
        self.addCleanup(p.stop)
        env = patch.dict(os.environ, {"HOME": str(self.tmp), "PERSONAL_AGENT_ZHIHU_CLI": ""})
        env.start()
        self.addCleanup(env.stop)

    def reads(self, rows):
        self.manifest.write_text(json.dumps([{"site": s, "name": n, "access": a} for s, n, a in rows]))

    def test_default_plan_is_unchanged_and_never_probes(self):
        with patch.object(preflight, "local_check", side_effect=_no_tools), \
                patch.object(preflight.shutil, "which", side_effect=_no_tools):
            out = platforms.plan("taobao", "sku", SKU, ["opencli,host.browser"])
        self.assertEqual(set(out), {"source", "action", "steps", "unavailable"})
        self.assertEqual(out["steps"], platforms.routes("taobao", "sku", SKU))
        self.assertEqual(platforms.plan("taobao", "sku", SKU, [])["unavailable"], "NO_ROUTE")

    def test_manifest_without_sku_keeps_only_the_browser(self):
        self.reads([("taobao", "detail", "read"), ("taobao", "sku", "write")])
        out = platforms.plan("taobao", "sku", SKU, ["opencli", "host.browser"], local=True)
        routes = platforms.routes("taobao", "sku", SKU)
        self.assertEqual([s["via"] for s in out["steps"]], ["host.browser"])
        self.assertEqual(out["steps"], [routes[1]])  # exact steps, so check-call still matches
        self.assertIsNone(out["unavailable"])
        self.assertIs(out["access_checked"], False)
        self.assertEqual([(c["via"], c["local"]) for c in out["preflight"]],
                         [("opencli", False), ("host.browser", None)])
        self.assertIn("taobao sku", out["preflight"][0]["reason"])
        for step in out["steps"]:
            self.assertEqual(set(step), set(routes[1]))
        self.assertIs(platforms.local_availability("taobao", "sku", "opencli"), False)
        self.assertIs(platforms.local_availability("taobao", "sku", "opencli", SKU), False)
        self.assertIs(platforms.local_availability("taobao", "detail", "opencli", SKU), True)

    def test_unknown_is_kept_and_listed_read_command_is_true(self):
        out = platforms.plan("taobao", "sku", SKU, ["opencli"], local=True)  # no manifest yet
        self.assertEqual([s["via"] for s in out["steps"]], ["opencli"])
        self.assertIsNone(out["preflight"][0]["local"])
        self.manifest.write_text('[{"access": "read"}]')
        self.assertIsNone(platforms.local_availability("taobao", "sku", "opencli"))
        self.reads([("taobao", "sku", "read")])
        out = platforms.plan("taobao", "sku", SKU, ["opencli"], local=True)
        self.assertEqual(out["preflight"][0]["local"], True)
        self.assertEqual(out["steps"], platforms.routes("taobao", "sku", SKU)[:1])
        # Search has no declared optional command: the binary is there, the subcommand unchecked.
        self.assertIsNone(platforms.local_availability("taobao", "search", "opencli"))

    def test_missing_command_removes_path_without_adding_others(self):
        self.which.clear()
        out = platforms.plan("taobao", "sku", SKU, ["opencli"], local=True)
        self.assertEqual(out["steps"], [])
        self.assertEqual(out["unavailable"], "NO_ROUTE")
        self.assertEqual(out["preflight"][0]["local"], False)
        out = platforms.plan("taobao", "search", SEARCH, ["host.browser"], local=True)
        self.assertEqual([s["via"] for s in out["steps"]], ["host.browser"])
        self.assertEqual([c["via"] for c in out["preflight"]], ["host.browser"])
        self.assertEqual(platforms.plan("taobao", "search", SEARCH, [], local=True)["preflight"], [])

    def test_route_argv_decides_the_site_and_command(self):
        self.reads([("twitter", "search", "read")])
        self.assertIs(platforms.local_availability("x", "search", "opencli", SEARCH), True)
        out = platforms.plan("x", "read", {"target": "https://x.com/i/status/501"},
                             ["opencli", "host.browser"], local=True)
        self.assertEqual([s["via"] for s in out["steps"]], ["host.browser"])
        self.assertIn("twitter thread", out["preflight"][0]["reason"])

    def test_optional_reader_and_official_cli(self):
        with patch.object(youtube_captions, "available", return_value=False):
            out = platforms.plan("youtube", "read", VIDEO, ["youtube-transcript-api", "manual"], local=True)
        self.assertEqual([s["via"] for s in out["steps"]], ["manual"])
        self.assertEqual(sorted((c["via"], c["local"]) for c in out["preflight"]),
                         [("manual", None), ("youtube-transcript-api", False)])
        with patch.object(youtube_captions, "available", return_value=True):
            self.assertIs(platforms.local_availability("youtube", "read", "youtube-transcript-api"), True)
        out = platforms.plan("zhihu", "search", SEARCH, ["zhihu-cli", "zhihu-mcp"], local=True)
        self.assertEqual([s["via"] for s in out["steps"]], ["zhihu-mcp"])
        binary = self.tmp / "zhihu"
        binary.touch(mode=0o700)
        with patch.dict(os.environ, {"PERSONAL_AGENT_ZHIHU_CLI": str(binary)}):
            self.assertIs(platforms.local_availability("zhihu", "search", "zhihu-cli"), True)

    def test_xiaohongshu_search_checks_only_supported_paths(self):
        self.which.clear()
        out = platforms.plan("xiaohongshu", "search", SEARCH, ["opencli,host.browser,zhihu-cli"], local=True)
        self.assertEqual([s["via"] for s in out["steps"]], ["host.browser"])
        self.assertEqual({c["via"]: c["local"] for c in out["preflight"]}, {"opencli": False, "host.browser": None})
        self.assertFalse(out["access_checked"])
        self.assertFalse(platforms.plan("xiaohongshu", "search", SEARCH, ["zhihu-cli"])["steps"])
        with self.assertRaises(ValueError):
            platforms.plan("xiaohongshu", "search", dict(SEARCH, only="opencli"), ["opencli"])

    def test_self_routed_source_checks_each_call_separately(self):
        self.reads([("xiaohongshu", "search", "read"), ("xiaohongshu", "note", "read")])
        url = "https://www.xiaohongshu.com/explore/abc?xsec_token=t"
        check = lambda via, argv=None: platforms.local_availability("xiaohongshu", "read", via, argv=argv)
        self.assertIs(platforms.local_availability(
            "xiaohongshu", "search", "opencli", argv=["opencli", "xiaohongshu", "search", "租房"]), True)
        self.assertIs(check("opencli", ["opencli", "xiaohongshu", "note", url, "-f", "json"]), True)
        self.assertIs(check("opencli", ["opencli", "xiaohongshu", "comments", url]), False)
        self.assertIsNone(check("opencli"))
        for via in ("host.browser", "host.vision", "manual"):
            self.assertIsNone(check(via))
        self.manifest.unlink()
        self.assertIsNone(check("opencli", ["opencli", "xiaohongshu", "comments", url]))

    def test_rejects_unregistered_inputs(self):
        for args, kwargs in ((("nowhere", "search", "opencli"), {}),
                             (("taobao", "buy", "opencli"), {}),
                             (("taobao", "sku", "agent-reach", SKU), {}),
                             (("taobao", "sku", "opencli", SKU), {"argv": ["opencli"]}),
                             (("xiaohongshu", "read", "opencli", {"target": "x"}), {}),
                             (("xiaohongshu", "read", "opencli"), {"argv": []}),
                             (("xiaohongshu", "read", "opencli"), {"argv": ["opencli", 1]})):
            with self.subTest(args=args), self.assertRaises(ValueError):
                platforms.local_availability(*args, **kwargs)

    def test_doctor_reports_missing_opencli_as_unavailable(self):
        self.reads([("taobao", "sku", "read")])
        self.assertIs(platforms.doctor("taobao")["opencli_sku"], True)
        self.manifest.unlink()
        self.assertIsNone(platforms.doctor("taobao")["opencli_sku"])
        self.which.clear()
        out = platforms.doctor("taobao")
        self.assertIs(out["opencli_sku"], False)
        self.assertIs(out["access_checked"], False)


if __name__ == "__main__":
    unittest.main()
