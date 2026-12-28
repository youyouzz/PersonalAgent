"""Exercise one-decision routing, host handoffs and cross-engine deduplication offline."""

from copy import deepcopy
import json
from unittest.mock import patch

from cli_case import CliTestCase, ROOT
from core import content, mcp, platforms
from skills.search.scripts import search
from sources.pansou import client as pansou_client

ALL = ["host.websearch,wikidata-mcp,host.browser"]
Q = "urban tree cooling"


def entity_receipt():
    data = {"content": [{"type": "text", "text": "Q123: Example — Sample entity"}]}
    return platforms.normalize("wikidata", "search", {"query": Q}, "manual", data)


class SearchSkillTest(CliTestCase):
    def cli(self, *args, data=None, expected=0):
        return self.command_json(ROOT / "agent.py", "skill", "search", *args, expected=expected,
                                 stdin=json.dumps(data) if data is not None else None)

    def test_choose_one_by_evidence_not_by_language(self):
        cases = {
            **{intent: ("host.websearch", None)
               for intent in ("web", "research", "academic", "wechat", "weibo", "telegram", "film", "skill")},
            "entity": ("wikidata", "search_items"), "domestic": ("xiaohongshu", None),
            "overseas": ("reddit", None),
        }
        with patch.object(platforms, "execute", side_effect=AssertionError):
            for intent, (name, tool) in cases.items():
                with self.subTest(intent=intent):
                    plan = search.plan("城市绿地", intent=intent, have=ALL, local=True)
                    self.assertFalse(plan["executed"])
                    self.assertEqual(plan["source"], name)
                    step, = plan["steps"]
                    self.assertEqual(step.get("tool"), tool)

    def test_web_intents_never_execute_mcp_or_switch_after_a_gap(self):
        with patch.object(platforms, "execute", side_effect=AssertionError):
            for intent, query, scope in (
                    ("web", Q, {}), ("research", Q, {}), ("academic", Q + " paper DOI", {}),
                    ("skill", Q, {"domains": ["skillhub.cn"]}),
                    ("film", Q + " 电影 电视剧", {}), ("wechat", Q, {"domains": ["mp.weixin.qq.com"]}),
                    ("weibo", Q, {"domains": ["weibo.com"]}), ("telegram", Q, {"domains": ["t.me"]})):
                with self.subTest(intent=intent):
                    out = search.run(query=Q, intent=intent, have=ALL)
                    self.assertFalse(out["executed"])
                    self.assertEqual(out["steps"], [{"via": "host.websearch", "query": query, "limit": 5, **scope}])
                    self.assertEqual(search.plan(Q, intent=intent, have=["wikidata-mcp"])["stop"], "NO_ROUTE")
                    retry = search.plan(Q, intent=intent, have=ALL, tried=["host.websearch"], gap="blocked")
                    self.assertEqual(retry["stop"], "NO_ROUTE")

    def test_skill_discovery_only_hands_off_one_approved_site(self):
        for site in ("skillhub.cn", "skills.sh"):
            with self.subTest(site=site):
                out = self.cli("run", "--local", "--intent", "skill", "--skill-site", site,
                               "--query", "飞书 多维表格", "--limit", "3", "--have", ALL[0])
                self.assertEqual((out["source"], out["executed"]), ("host.websearch", False))
                self.assertEqual(out["steps"], [{"via": "host.websearch", "query": "飞书 多维表格",
                                                 "domains": [site], "limit": 3}])
        self.assertFalse(self.home.exists())

    def test_skill_discovery_cannot_override_scope_or_retry_the_same_engine(self):
        opts = dict(intent="skill", have=ALL)
        with patch.object(platforms, "execute", side_effect=AssertionError):
            for extra in ({"only": "wikidata"}, {"only": "pansou"}, {"skill_site": "example.org"}):
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    search.run(query=Q, **opts, **extra)
            with self.assertRaises(ValueError):
                search.plan(Q, intent="wechat", skill_site="skills.sh", have=ALL)
            with self.assertRaises(ValueError):
                search.run(query="OCR token=private", **opts)
            retry = search.plan(Q, **opts, skill_site="skills.sh", tried=["host.websearch"], gap="empty")
            self.assertEqual(retry["stop"], "NO_ROUTE")

    def test_telegram_prefers_the_users_search_group_and_never_runs_it(self):
        have = ["telegram-bot", *ALL]
        with patch.object(platforms, "execute", side_effect=AssertionError):
            out = search.run(query=Q, intent="telegram", have=have)
            self.assertEqual((out["source"], out["reason"], out["executed"]), ("telegram", "primary", False))
            self.assertIn(Q, out["steps"][0]["ask_user"])
            second = search.plan(Q, intent="telegram", have=have, tried=["telegram"], gap="failed")
            self.assertEqual((second["source"], second["steps"][0]["domains"]), ("host.websearch", ["t.me"]))
            self.assertEqual(search.plan(Q, intent="telegram", only="telegram", have=ALL)["stop"], "NO_ROUTE")

    def test_netdisk_runs_pansou_and_falls_back_to_the_search_group(self):
        have = ["pansou-api", "telegram-bot", *ALL]
        found = {"code": 0, "data": {"total": 5, "merged_by_type": {"quark": [
            {"url": f"https://pan.quark.cn/s/abcd000{n}", "note": "城市绿地 规划"} for n in range(5)]}}}
        with patch.object(pansou_client, "_call", return_value=(found, None)) as call:
            out = search.run(query="城市绿地", intent="netdisk", have=have)
        call.assert_called_once()
        self.assertEqual((out["source"], out["executed"], out["result"]["status"]), ("pansou", True, "ok"))
        self.assertEqual(len(out["result"]["items"]), 5)
        with patch.object(platforms, "execute", side_effect=AssertionError):
            second = search.run(query=Q, intent="netdisk", have=have, tried=["pansou"], gap="empty")
            self.assertEqual((second["source"], second["executed"]), ("telegram", False))
            self.assertEqual(search.plan(Q, intent="netdisk", have=ALL)["stop"], "NO_ROUTE")

    def test_no_implicit_grants_host_plan_never_runs_or_uses_a_paid_path(self):
        self.assertEqual(search.run(query=Q, have=[])["stop"], "NO_ROUTE")
        with patch.object(platforms, "execute", side_effect=AssertionError):
            for source, via in (("reddit", "host.websearch"), ("bilibili", "host.websearch"),
                                ("zhihu", "zhihu-cli")):
                result = search.run(query=Q, only=source, have=[via])
                self.assertFalse(result["executed"])
                self.assertEqual(result["steps"][0]["via"], via)
        self.assertEqual(search.run(query=Q, only="wikidata", have=["host.websearch"])["steps"], [])
        self.assertEqual(search.plan(Q, have=["manual", "tool-from-a-page"])["stop"], "NO_ROUTE")
        self.assertEqual(search.plan(Q, intent="entity", have=["host.websearch"])["reason"], "unavailable")
        with patch.object(mcp.Reader, "available", return_value=False):
            result = search.run(query=Q, intent="entity", have=ALL, local=True)
            self.assertEqual(result["source"], "host.websearch")

    def test_offline_and_local_never_echo_private_queries(self):
        for intent, handoff in (("personal", "recall"), ("offline", "manual")):
            decision = self.cli("run", "--intent", intent, "--only", "wikidata", "--query", "private stuff",
                                "--have", ALL[0], "--local")
            self.assertEqual(decision["handoff"], handoff)
            self.assertFalse(decision["steps"] or decision["executed"])
            self.assertNotIn("private", str(decision))
        with patch.object(platforms, "execute", side_effect=AssertionError):
            for q in ("a@example.org", "private token=abc", "13800000000", "tel:123456",
                      "phone: 123456", "https://example.org/personal", "我的api_key=DEMO_ONLY",
                      "token：DEMO_ONLY", "client_secret=DEMO_ONLY", "telephone:123456"):
                with self.assertRaises(ValueError):
                    search.run(query=q, intent="entity", have=ALL)
        for query in ("headphone durability", "iPhone camera", "television production"):
            self.assertEqual(content.clean(query, 100), query)
            self.assertEqual(search.plan(query, have=ALL)["source"], "host.websearch")

    def test_invalid_scope_is_not_silently_broadened(self):
        for flags in (("--only", ""), ("--only", "reddit", "--only", "wikidata"),
                      ("--intent", "skill", "--skill-site", "skills.sh", "--skill-site", "skillhub.cn"),
                      ("--intent", "personal", "--intent", "research")):
            self.cli("plan", "--query", Q, "--have", ALL[0], *flags, expected=None)

    def test_rate_limit_once_and_deliberate_independent_followup(self):
        with patch.object(mcp.Reader, "fetch_call", return_value={"error": "RATE_LIMITED"}) as fetch:
            out = search.run(query=Q, intent="entity", have=ALL)
            self.assertTrue(out["executed"])
            self.assertEqual(out["result"]["status"], "blocked")
            self.assertEqual(out["result"]["error"]["code"], "RATE_LIMITED")
            self.assertEqual(out["source"], "wikidata")
            again = dict(query=Q, intent="entity", tried=["wikidata"], have=ALL)
            self.assertEqual(search.run(**again)["stop"], "no_gap")
            self.assertEqual(search.run(**again, only="wikidata", gap="blocked")["stop"], "source_fixed")
            second = search.run(**again, gap="blocked")
            self.assertFalse(second["executed"])
            self.assertEqual(second["source"], "host.websearch")
            self.assertEqual(search.run(**dict(again, tried=["wikidata", "host.websearch"]), gap="missing")["stop"],
                             "budget_exhausted")
            fetch.assert_called_once()
        for opts in ({"gap": "failed"}, {"tried": ["wikidata"], "gap": "failed"},
                     {"only": "unknown"}, {"intent": "wechat", "only": "wikidata"},
                     {"intent": "telegram", "only": "reddit"}):
            with self.assertRaises(ValueError):
                search.plan(Q, have=ALL, **opts)

    def test_merge_keeps_provenance_and_does_not_merge_distinct_pages(self):
        first = "https://www.wikidata.org/wiki/Q123"
        second = "https://www.wikidata.org/wiki/Q124"
        data = [entity_receipt(),
                {"source": "host.websearch", "urls": [second, first + "#section", first + "?utm_campaign=a"]},
                {"source": "host.websearch", "urls": [first + "?session=secret"]}]
        result = self.cli("merge", data=data)
        self.assertEqual(result["links"], [{"url": first, "observations": [0, 1, 2]},
                                           {"url": second, "observations": [1]}])
        self.assertNotIn("secret", str(result))
        self.assertEqual(result["observations"][1]["coverage"]["stop_reason"], "unknown")
        tampered = deepcopy(data)
        tampered[0]["items"][0]["url"] = second
        for bad in (tampered, [{"source": "host.websearch", "urls": ["file:///private"]}],
                    [{"source": "wikidata", "action": "statements"}], [{"source": "untrusted"}]):
            self.cli("merge", data=bad, expected=None)

    def test_merge_rejects_retry_after_block(self):
        blocked = platforms.normalize("wikidata", "search", {"query": Q}, "wikidata-mcp", {"error": "RATE_LIMITED"})
        other = {"source": "host.websearch", "urls": ["https://example.org/result"]}
        self.assertEqual(search.merge([blocked, other])["observations"][0]["status"], "blocked")
        with self.assertRaises(ValueError):
            search.merge([blocked, other, blocked])
