"""Offline replay of synthetic Wikidata MCP output, including historical statements."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from core import platforms
from sources.wikidata import adapter


def reply(text):
    return {"content": [{"type": "text", "text": text}]}


CANDIDATES = "Q1: 甲地 — 示例城市\nQ2: 甲地 — 同名著作\nQ1: 甲地 — 示例城市"
CLAIM = "甲地 (Q1): 位于 (P2): 乙地 (Q123456789)"
DETAIL = CLAIM + """
  Rank: preferred
  Qualifier:
    - 始于 (P3): 1999
  Reference 1:
    - 载于 (P4): 示例书 (Q6)
    - URL (P5): https://example.org/?token=PRIVATE
"""


class WikidataTest(unittest.TestCase):
    def receipt(self, data, action="search", via=adapter.VIA, **params):
        p = {"query": "甲地"} if action == "search" else {"target": "Q1"}
        result = platforms.normalize("wikidata", action, dict(p, **params), via, data)
        self.assertNotIn("PRIVATE", str(result))
        return platforms.validate_result(result)

    def test_only_generated_calls_and_local_limit(self):
        reader = adapter.OPTIONAL_READERS[adapter.VIA]
        with patch.object(reader, "fetch_call", return_value=reply(CANDIDATES)) as fetch:
            params = {"query": "甲地", "limit": 1, "lang": "en"}
            self.assertFalse(platforms.plan("wikidata", "search", params, [], local=True)["steps"])
            for invalid in ({"query": "https://example.org"}, {"query": "联系 user@example.org"},
                            {"query": "token=PRIVATE"}, {"lang": "zh\nfoo"}, {"property": "P1"}, {"tool": "execute_sparql"},
                            {"limit": False}, {"target": "Q1"}):
                with self.assertRaises(ValueError):
                    platforms.execute("wikidata", "search", {**params, **invalid}, adapter.VIA)
            fetch.assert_not_called()
            r = platforms.execute("wikidata", "search", params, adapter.VIA)
            fetch.assert_called_once_with("search_items", {"query": "甲地", "lang": "en"})
            self.assertEqual(r["coverage"], {"returned": 1, "stop_reason": "user_limit", "limit": 1})
            self.assertEqual(r["missing"], ["search"])
            platforms.validate_result(r)
        for params in ({"target": "Q0"}, {"target": "Q1#P2"}, {"target": "Q1", "property": "Q1"},
                       {"target": "Q1", "property": "P01"}, {"target": "Q1", "query": "abc"}):
            with self.assertRaises(ValueError):
                adapter.routes("statements", params)
        step, = adapter.routes("statements", {"target": "Q1"})
        self.assertEqual(step["arguments"], {"entity_id": "Q1", "include_external_ids": False, "lang": "zh"})
        step, = adapter.routes("statements", {"target": "Q1", "property": "P2"})
        self.assertEqual(step, {"tool": "get_statement_values", "via": "wikidata-mcp",
                                "arguments": {"entity_id": "Q1", "property_id": "P2", "lang": "zh"}})

    def test_homonyms_are_distinct_missing_description_is_explicit(self):
        r = self.receipt({"result": reply(CANDIDATES)}, via="manual")
        self.assertEqual([item["qid"] for item in r["items"]], ["Q1", "Q2"])
        self.assertEqual(r["coverage"]["stop_reason"], "unknown")
        self.assertEqual(r["status"], "ok")
        r["items"][1] = r["items"][0]
        with self.assertRaises(ValueError):
            platforms.validate_result(r)
        r = self.receipt(reply("Q1: 甲地 — token=PRIVATE\nPRIVATE"))
        self.assertEqual(r["missing"], ["description", "invalid_items"])
        self.assertEqual(r["items"][0]["url"], "https://www.wikidata.org/wiki/Q1")

    def test_property_overview_and_value_details(self):
        meta = "甲地 (Q1): description: 示例城市\n甲地 (Q1): aliases: 甲城, 示例城\n"
        r = self.receipt(reply(meta + CLAIM + "\n甲地 (Q1): 成立 (P3): 2021"), "statements")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["entity"], {"description": "示例城市", "aliases": "甲城, 示例城"})
        self.assertEqual([i["value"] for i in r["items"]], ["乙地", "2021"])
        self.assertNotIn("rank", r["items"][0])
        r = self.receipt(reply(DETAIL + "\n" + CLAIM + "\n  Rank: deprecated"), "statements", property="P2")
        first, old = r["items"]
        self.assertEqual((first["value_id"], old["rank"]), ("Q123456789", "deprecated"))
        self.assertEqual(first["qualifiers"], ["始于 (P3): 1999"])
        self.assertEqual(first["url"], "https://www.wikidata.org/wiki/Q1#P2")
        self.assertEqual(r["missing"], ["references"])
        for change in ({"qid": "Q2"}, {"url": "https://example.org"}, {"property": "P3"},
                       {"rank": "trusted"}, {"value_id": "bad"}, {"extra": "PRIVATE"}):
            copy = deepcopy(r)
            copy["items"][0].update(change)
            with self.assertRaises(ValueError):
                platforms.validate_result(copy)

    def test_details_are_bounded_and_do_not_leak_private_fields(self):
        extra = "".join(f"    - 文献编号 (P9): {i}\n" for i in range(8))
        r = self.receipt(reply(DETAIL + extra), "statements", property="P2")
        self.assertEqual(len(r["items"][0]["references"]), 5)
        self.assertEqual(r["missing"], ["details"])
        self.assertNotIn("example.org", str(r))
        r["items"][0]["references"].append("extra")
        with self.assertRaises(ValueError):
            platforms.validate_result(r)

    def test_malformed_foreign_claims_and_absence_are_not_interchangeable(self):
        bad = "甲地 (Q2): 位于 (P2): 乙地\n甲地 (Q1): 位于 (P3): 乙地"
        r = self.receipt(reply(bad), "statements", property="P2")
        self.assertEqual(r["status"], "failed")
        r = self.receipt(reply(bad + "\n" + DETAIL), "statements", property="P2")
        self.assertEqual(r["missing"], ["invalid_items"])
        for text, status in (("Entity Q1 not found. Try finding correct IDs with search.", "failed"),
                             ("No statement found for Q1 with property P2. Check Q1's statements.", "empty"),
                             ("No statement found for Q2 with property P2. Check Q2's statements.", "failed")):
            self.assertEqual(self.receipt(reply(text), "statements", property="P2")["status"], status)
        for data, status in ((reply("No matching items found. Try another query."), "empty"),
                             (reply("Wikidata is currently unavailable. Please retry shortly."), "failed"),
                             (reply(""), "failed"), ({"error": {"code": 429, "message": "PRIVATE"}}, "blocked"),
                             ({"result": dict(reply("PRIVATE captcha"), isError=True)}, "blocked"),
                             ({"error": "NO_ROUTE"}, "not_attempted")):
            self.assertEqual(self.receipt(data)["status"], status)
