"""Offline contracts for the registered source adapters and the public entry points."""

from contextlib import ExitStack
import json
import unittest
from unittest.mock import patch

from core import platforms
from core.adapters import ALL_SOURCES, SourceAdapter, citation_adapter, get_adapter
from core.catalog import citation_sources, read_catalog

SEEN = "2025-01-01T00:00:00+00:00"
NOTE = "https://www.xiaohongshu.com/explore/000000000000000000000001"
QUERY = {"query": "城市公园"}


class AdapterContractTest(unittest.TestCase):
    def test_all_registered_actions_plan_and_round_trip_without_reading(self):
        self.assertEqual(set(ALL_SOURCES), set(read_catalog()["sources"]))
        with ExitStack() as guard:
            for target in ("subprocess.Popen", "socket.socket.connect"):
                guard.enter_context(patch(target, side_effect=AssertionError("unexpected external read")))
            for name in ALL_SOURCES:
                adapter = get_adapter(name)
                self.assertIsInstance(adapter, SourceAdapter)
                self.assertEqual(adapter.name, name)
                for reader in getattr(adapter.module, "OPTIONAL_READERS", {}).values():
                    for method in ("available", "fetch", "fetch_call", "fetch_request"):
                        if hasattr(reader, method):
                            guard.enter_context(patch.object(reader, method, side_effect=AssertionError(method)))
                for action in adapter.actions:
                    with self.subTest(source=name, action=action):
                        info = adapter.describe(action)
                        self.assertEqual((info["source"], info["action"], info["static"]), (name, action, True))
                        params = info["example"]["params"]
                        self.assertFalse(adapter.plan(action, params, ["untrusted"])["steps"])
                        plan = adapter.plan(action, params, list(info["paths"]))
                        self.assertTrue(plan["steps"])
                        via = plan["steps"][0]["via"]
                        single = adapter.plan(action, params, [via])
                        self.assertEqual({s["via"] for s in single["steps"]}, {via})
                        self.assertFalse(any(s.get("fallback") for s in single["steps"]))
                        data = ({"result": "blocked", "code": "NEED_LOGIN"} if name == "xiaohongshu"
                                else {"error": "NEED_LOGIN"})
                        receipt = adapter.normalize(action, params, via, data, observed_at=SEEN)
                        self.assertEqual((receipt["source"], receipt["action"], receipt["status"]),
                                         (name, action, "blocked"))
                        self.assertIn(receipt["error"]["code"], adapter.blocked)
                        self.assertEqual(adapter.validate_result(json.loads(json.dumps(receipt))), receipt)
                        with self.assertRaises(ValueError):
                            adapter.normalize(action, params, "untrusted", data)

    def test_unregistered_names_do_not_load_code(self):
        with patch("core.adapters.import_module", side_effect=AssertionError):
            for name in ("unregistered", "../pansou", "wikidata.adapter"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    get_adapter(name)

    def test_citation_domains_are_registered_once_and_match_host_boundaries(self):
        data = read_catalog()
        for domain, name in citation_sources(data).items():
            with self.subTest(domain=domain):
                self.assertIs(citation_adapter("www." + domain), get_adapter(name).module)
                self.assertIsNone(citation_adapter(domain + ".example.org"))
                self.assertIsNone(citation_adapter("not" + domain))
        for invalid in ("example.org", ["example.org", "example.org"], ["*.example.org"], [""],
                        ["-bad.example"], ["bad-.example"], ["a" * 64 + ".example"], ["test.local"]):
            data["sources"]["demo"] = {"citation_domains": invalid}
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                citation_sources(data)
        data["sources"]["demo"] = {"citation_domains": ["taobao.com"]}
        with self.assertRaises(ValueError):
            citation_sources(data)

    def test_unrelated_domain_errors_do_not_break_other_citations(self):
        from core.web_search import canonical_url
        data = read_catalog()
        data["sources"]["demo"] = {"citation_domains": ["unused.example", "unused.example"]}
        with patch("core.adapters._CATALOG", data):
            link = "https://news.example/post?id=42"
            self.assertEqual(canonical_url(link, require_identity=True), link)
            self.assertEqual(canonical_url(link), link)
            with self.assertRaises(ValueError):
                canonical_url("https://unused.example/post?id=42")

    def test_local_preflight_only_checks_granted_readers_and_never_fetches(self):
        reader = get_adapter("wikidata").module.OPTIONAL_READERS["wikidata-mcp"]
        with patch.object(reader, "available", return_value=False) as available, \
                patch.object(reader, "fetch_call", side_effect=AssertionError):
            denied = platforms.plan("wikidata", "search", QUERY, ["other"], local=True)
            self.assertFalse(denied["steps"] or denied["preflight"])
            available.assert_not_called()
            allowed = platforms.plan("wikidata", "search", QUERY, ["wikidata-mcp"], local=True)
            available.assert_called_once()
            self.assertFalse(allowed["steps"] or allowed["access_checked"])
            self.assertIs(allowed["preflight"][0]["local"], False)

    def test_public_normalize_preserves_command_exit_code(self):
        out = platforms.normalize("taobao", "search", QUERY, "opencli", [], observed_at=SEEN, exit_code=77)
        self.assertEqual((out["status"], out["error"], out["observed_at"]), ("blocked", {"code": "NEED_LOGIN"}, SEEN))
        self.assertEqual(platforms.validate_result(out), out)

    def test_public_entry_points_delegate_and_validate_the_selected_source(self):
        for name, via, data in (
                ("wikidata", "wikidata-mcp", {"content": [{"type": "text", "text": "Q123: Example — Sample"}]}),
                ("xiaohongshu", "host.browser", {"result": "ok", "parts": ["results"],
                                                 "items": [{"url": NOTE, "excerpt": "公园示例"}]})):
            with self.subTest(source=name):
                adapter = get_adapter(name)
                expected = adapter.plan("search", QUERY, [via])
                with patch.object(adapter, "plan", wraps=adapter.plan) as plan:
                    self.assertEqual(platforms.plan(name, "search", QUERY, [via]), expected)
                    plan.assert_called_once()
                expected = adapter.normalize("search", QUERY, via, data, observed_at=SEEN)
                with patch.object(adapter, "normalize", wraps=adapter.normalize) as normalize:
                    receipt = platforms.normalize(name, "search", QUERY, via, data, observed_at=SEEN)
                    normalize.assert_called_once()
                self.assertEqual(receipt, expected)
                self.assertEqual((receipt["status"], len(receipt["items"])), ("ok", 1))
                with patch.object(adapter, "validate_result", wraps=adapter.validate_result) as validate:
                    self.assertEqual(platforms.validate_result(receipt), receipt)
                    validate.assert_called_once()
                for other in ("wikidata", "xiaohongshu", "pansou"):
                    if name != other:
                        with self.assertRaises(ValueError):
                            get_adapter(other).validate_result(receipt)

    def test_note_search_uses_planned_defaults_and_single_path(self):
        notes = get_adapter("xiaohongshu")
        plan = notes.plan("search", QUERY, ["host.browser,host.vision"])
        self.assertEqual(plan["steps"][0]["via"], "host.browser")
        self.assertEqual(plan["input"], dict(QUERY, sort="comprehensive", limit=20))
        self.assertEqual(notes.describe("search")["params"]["sort"]["default"], plan["input"]["sort"])
        card = {"url": NOTE + "?xsec_token=synthetic", "excerpt": "公园示例"}
        data = {"result": "ok", "parts": ["results"], "items": [card]}
        single = notes.normalize("search", QUERY, "host.browser", data, observed_at=SEEN)
        material = {"attempts": [dict(data, via="host.browser")]}
        self.assertEqual(single, notes.normalize("search", QUERY, None, material, observed_at=SEEN))
        self.assertEqual(single["input"], plan["input"])
        self.assertEqual(single["items"][0]["observed_at"], SEEN)
        self.assertNotIn("synthetic", str(single))
        with self.assertRaises(ValueError):
            notes.normalize("search", QUERY, "host.browser", dict(data, via="opencli"))

    def test_note_read_keeps_multiple_paths_and_parts(self):
        notes = get_adapter("xiaohongshu")
        params = {"url": NOTE, "need": ["body", "images"]}
        self.assertFalse(notes.plan("read", params, ["opencli"])["steps"])
        attempts = [
            {"via": "host.browser", "result": "ok", "parts": ["body"],
             "items": [{"scope": "body", "excerpt": "公园介绍"}]},
            {"via": "host.vision", "result": "ok", "parts": ["images"],
             "items": [{"scope": "image", "excerpt": "公园路线图"}]}]
        receipt = platforms.normalize("xiaohongshu", "read", params, None, {"attempts": attempts}, observed_at=SEEN)
        self.assertEqual(receipt["via"], ["host.browser", "host.vision"])
        self.assertEqual(receipt["covered_parts"], params["need"])
        self.assertEqual([i["scope"] for i in receipt["items"]], ["body", "image"])
        self.assertEqual(platforms.validate_result(receipt), receipt)
        with self.assertRaises(ValueError):
            notes.normalize("read", params, None, {"attempts": [dict(attempts[1], via="host.browser")]})
        with self.assertRaises(ValueError):
            notes.normalize("read", params, None, {"attempts": attempts, "action": "search"})

    def test_note_parameters_are_action_specific_in_both_directions(self):
        notes = get_adapter("xiaohongshu")
        skipped = {"attempts": [], "error": {"code": "NO_ROUTE"}}
        default = notes.normalize("read", {"url": NOTE}, None, skipped)
        self.assertEqual(default["requested_parts"], notes.describe("read")["params"]["need"]["default"])
        for need in ([], "", None, False, {}, "body"):
            with self.subTest(need=need), self.assertRaises(ValueError):
                notes.plan("read", {"url": NOTE, "need": need}, ["host.browser"])
            with self.assertRaises(ValueError):
                notes.normalize("read", {"url": NOTE, "need": need}, None, skipped)
        for action, params in (("search", None), ("search", dict(QUERY, comment_limit=1)),
                               ("read", {"url": NOTE, "sort": "latest"}), ("read", {"url": NOTE, "limit": 4})):
            with self.subTest(action=action, params=params):
                with self.assertRaises(ValueError):
                    notes.plan(action, params, ["host.browser"])
                with self.assertRaises(ValueError):
                    notes.normalize(action, params, "host.browser", {"result": "blocked", "code": "NEED_LOGIN"})
