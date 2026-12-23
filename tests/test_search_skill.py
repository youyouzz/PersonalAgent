"""Exercise one-decision routing, host handoffs and cross-engine deduplication offline."""

from copy import deepcopy
import json
from unittest.mock import patch

from cli_case import CliTestCase, ROOT
from core import content, mcp, platforms
from skills.search.scripts import search

ALL = ["host.websearch,anysearch-mcp,exa-mcp,wikidata-mcp,host.browser"]
Q = "urban tree cooling"


def receipt(source, address):
    return platforms.normalize(source, "search", {"query": Q}, "manual",
                               {"items": [{"title": "Example", "url": address}]})


class SearchSkillTest(CliTestCase):
    def cli(self, *args, data=None, expected=0):
        return self.command_json(ROOT / "agent.py", "skill", "search", *args, expected=expected,
                                 stdin=json.dumps(data) if data is not None else None)

    def test_choose_one_by_evidence_not_by_language(self):
        cases = {
            "web": ("host.websearch", None), "entity": ("wikidata", "search_items"),
            "research": ("exa", "web_search_exa"), "academic": ("anysearch", "search"),
            "wechat": ("anysearch", "search"), "weibo": ("anysearch", "search"),
            "film": ("anysearch", "search"), "domestic": ("xiaohongshu", None),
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
                    if name == "anysearch":
                        self.assertEqual(plan["params"]["domain"], intent)

    def test_no_implicit_grants_host_plan_never_runs_or_uses_a_paid_path(self):
        self.assertEqual(search.run(query=Q, have=[])["stop"], "NO_ROUTE")
        with patch.object(platforms, "execute", side_effect=AssertionError):
            for source, via in (("reddit", "host.websearch"), ("bilibili", "host.websearch"),
                                ("zhihu", "zhihu-cli"), ("qqmusic", "qqmusic-api")):
                result = search.run(query=Q, only=source, have=[via])
                self.assertFalse(result["executed"])
                self.assertEqual(result["steps"][0]["via"], via)
        self.assertEqual(search.run(query=Q, only="exa", have=["host.websearch"])["steps"], [])
        self.assertEqual(search.plan(Q, have=["manual", "tool-from-a-page"])["stop"], "NO_ROUTE")
        self.assertEqual(search.plan(Q, intent="entity", have=["host.websearch"])["reason"], "unavailable")
        with patch.object(mcp.Reader, "available", return_value=False):
            result = search.run(query=Q, intent="entity", have=ALL, local=True)
            self.assertEqual(result["source"], "host.websearch")

    def test_offline_and_local_never_echo_private_queries(self):
        for intent, handoff in (("personal", "recall"), ("offline", "manual")):
            decision = self.cli("run", "--intent", intent, "--only", "exa", "--query", "private stuff",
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
        for flags in (("--only", ""), ("--only", "reddit", "--only", "exa"),
                      ("--intent", "personal", "--intent", "research")):
            self.cli("plan", "--query", Q, "--have", ALL[0], *flags, expected=None)
        for intent, hint in (("academic", "DOI"), ("film", "电影")):
            p = search.plan(Q, intent=intent, have=ALL, tried=["anysearch"] * 2, gap="failed")
            self.assertIn(hint, p["steps"][0]["query"])

    def test_rate_limit_once_and_deliberate_independent_followup(self):
        with patch.object(mcp.Reader, "fetch_call", return_value={"error": "RATE_LIMITED"}) as fetch:
            out = search.run(query=Q, intent="research", have=ALL)
            self.assertTrue(out["executed"])
            self.assertEqual(out["result"]["status"], "blocked")
            self.assertEqual(out["result"]["error"]["code"], "RATE_LIMITED")
            self.assertEqual(out["source"], "exa")
            again = dict(query=Q, intent="research", tried=["exa"], have=ALL)
            self.assertEqual(search.run(**again)["stop"], "no_gap")
            self.assertEqual(search.run(**again, only="exa", gap="blocked")["stop"], "source_fixed")
            second = search.run(**again, gap="blocked")
            self.assertFalse(second["executed"])
            self.assertEqual(second["source"], "host.websearch")
            self.assertEqual(search.run(**dict(again, tried=["exa", "host.websearch"]), gap="missing")["stop"],
                             "budget_exhausted")
            fetch.assert_called_once()
        for opts in ({"gap": "failed"}, {"tried": ["wikidata"], "gap": "failed"},
                     {"only": "unknown"}, {"intent": "wechat", "only": "exa"}):
            with self.assertRaises(ValueError):
                search.plan(Q, have=ALL, **opts)

    def test_social_fallback_stays_on_site_and_one_search_is_executed(self):
        answer = {"content": [{"type": "text", "text": "## Search Results (1 result)\n"
                               "### 1. 参观\n- **URL**: https://example.org/post"}]}
        with patch.object(mcp.Reader, "fetch_call", return_value=answer) as fetch:
            out = search.run(query="故宫展览", intent="wechat", have=ALL, local=True)
            fetch.assert_called_once_with("search", out["steps"][0]["arguments"])
        self.assertEqual(out["result"]["status"], "failed")
        self.assertIn("off_domain", out["result"]["missing"])
        for intent, domain in (("wechat", "mp.weixin.qq.com"), ("weibo", "weibo.com")):
            out = self.cli("plan", "--intent", intent, "--query", "故宫展览", "--have", ALL[0], "--local",
                           "--tried", "anysearch", "--gap", "failed")
            self.assertEqual(out["steps"][0]["query"], f"site:{domain} 故宫展览")
            self.assertEqual(out["source"], "host.websearch")

    def test_merge_keeps_provenance_and_does_not_merge_distinct_pages(self):
        first = "https://example.org/paper?id=1"
        second = "https://example.org/paper?id=2"
        data = [receipt("exa", first + "&utm_campaign=a"),
                {"source": "host.websearch", "urls": [second, first + "#section"]},
                receipt("anysearch", first + "&session=secret")]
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
        blocked = platforms.normalize("exa", "search", {"query": Q}, "exa-mcp", {"error": "RATE_LIMITED"})
        other = receipt("anysearch", "https://example.org/result")
        self.assertEqual(search.merge([blocked, other])["observations"][0]["status"], "blocked")
        with self.assertRaises(ValueError):
            search.merge([blocked, other, blocked])
