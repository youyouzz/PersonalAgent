"""Only synthetic provider responses and local dry runs."""

import copy
import json
import unittest
from unittest.mock import patch

from core import mcp, platforms
from core.web_search import canonical_url
from sources.anysearch import adapter as anysearch
from sources.exa import adapter as exa

P = {"query": "city parks"}
EXA = ("Title: City parks\nURL: https://Example.org/paper?id=15&utm_source=ads#top\n"
       "Published: 2025-03-02T12:30:00+08:00\nAuthor: author\nHighlights:\nPublic study.")
ANY = ("## Search Results (2 results, 51ms)\n\n"
       "### 1. 公园\n- **URL**: https://example.org/park\n- **Published**: 2024-10-07\n- 公园介绍\n"
       "### 2. 公众号文章\n- **URL**: https://mp.weixin.qq.com/s/abc?scene=x\n- 文章摘要\n"
       "---\nrequest_id: private\n")


def message(*texts):
    return {"jsonrpc": "2.0", "result": {"content": [{"type": "text", "text": s} for s in texts]}}


def receipt(source, data, via=None, **options):
    result = platforms.normalize(source, "search", {**P, **options}, via or source + "-mcp", data)
    return platforms.validate_result(result)


class ReaderTest(unittest.TestCase):
    def test_read_only_routes(self):
        with patch.object(mcp.Reader, "fetch_call", side_effect=AssertionError):
            for name, expected in (("exa", "web_search_exa"), ("anysearch", "search")):
                via = name + "-mcp"
                plan = platforms.plan(name, "search", dict(P, limit=3), [via], local=True)
                step, = plan["steps"]
                self.assertEqual(step["tool"], expected)
                self.assertFalse(plan["access_checked"])
                self.assertEqual(platforms.plan(name, "search", P, [])["steps"], [])
                self.assertFalse(platforms.describe_action(name, "search")["paths"][via]["metered"])
                self.assertEqual(set(platforms.adapter(name).OPTIONAL_READERS[via].tools), {expected})
            self.assertEqual(step["arguments"], {"query": P["query"], "max_results": 3})
            exa_args = exa.routes("search", P)[0]["arguments"]
            self.assertTrue(exa_args["objective"])
            self.assertEqual(exa_args["numResults"], 10)
            for d, sub in (("wechat", "social_media.social_media"), ("weibo", "social_media.social_media"),
                           ("academic", "academic.paper"), ("film", "film.info")):
                step, = anysearch.routes("search", dict(P, domain=d))
                self.assertEqual(step["arguments"]["sub_domain"], sub)

    def test_external_inputs_cannot_set_endpoint_or_override_tool(self):
        for source in ("anysearch", "exa"):
            for extra in ({"query": "a@b.test"}, {"query": "api_key=fake"}, {"query": "Bearer REDACT"},
                          {"query": "https://secret.test"}, {"limit": False}, {"limit": 11}, {"limit": 0},
                          {"domain": "business"}, {"target": "https://elsewhere.example"},
                          {"tool": "score"}, {"sub_domain_params": {"keyword": "other"}}):
                with self.subTest(source=source, extra=extra), self.assertRaises(ValueError):
                    platforms.routes(source, "search", {**P, **extra})

    def test_exa_once_with_tracking_removed_and_duplicate_collapsed(self):
        with patch.object(mcp.Reader, "fetch_call", return_value=message(EXA, EXA)) as call:
            result = platforms.execute("exa", "search", P, "exa-mcp")
            call.assert_called_once_with("web_search_exa", exa.routes("search", P)[0]["arguments"])
        platforms.validate_result(result)
        self.assertEqual(result["coverage"], {"returned": 1, "limit": 10, "stop_reason": "unknown"})
        self.assertEqual(result["items"][0], {"scope": "summary", "key": "https://example.org/paper?id=15",
                         "url": "https://example.org/paper?id=15", "date": "2025-03-02",
                         "title": "City parks", "excerpt": "Public study."})

    def test_general_and_wechat_only(self):
        all_hits = receipt("anysearch", message(ANY))
        self.assertEqual(all_hits["status"], "ok")
        self.assertEqual(all_hits["items"][0]["date"], "2024-10-07")
        self.assertNotIn("private", json.dumps(all_hits))
        self.assertEqual(receipt("anysearch", message(ANY), limit=1)["coverage"]["stop_reason"], "user_limit")
        scoped = receipt("anysearch", message(ANY), domain="wechat")
        self.assertEqual(scoped["missing"], ["off_domain"])
        self.assertEqual([r["url"] for r in scoped["items"]], ["https://mp.weixin.qq.com/s/abc"])
        mismatch = receipt("anysearch", message(ANY), domain="weibo")
        self.assertEqual(mismatch["status"], "failed")
        self.assertIn("off_domain", mismatch["missing"])
        urls = ("/s/", "/s?id=1", "/miniprogram/landing_page/demo", "/s?__biz=example&mid=3&idx=2")
        rows = [{"title": "公园", "url": "https://mp.weixin.qq.com" + path} for path in urls]
        result = receipt("anysearch", {"items": rows}, "manual", domain="wechat")
        self.assertEqual([i["url"] for i in result["items"]], ["https://mp.weixin.qq.com/s?__biz=example&idx=2&mid=3"])

    def test_manual_and_forged_receipt(self):
        manual = {"items": [{"url": "https://weibo.com/123/abc?token=ignored", "title": "天空",
                             "excerpt": "mail person@example.org", "date": "未提供"}], "truncated": True}
        ok = receipt("anysearch", manual, "manual", domain="weibo")
        self.assertEqual(ok["coverage"]["stop_reason"], "host_cutoff")
        self.assertEqual(ok["items"][0]["excerpt"], "mail ＊")
        for extra in ({"url": "https://example.org/else"}, {"scope": "body"}, {"tracking": "id"},
                      {"excerpt": "token=private"}, {"key": "tampered"}):
            bad = copy.deepcopy(ok)
            bad["items"][0].update(extra)
            with self.assertRaises(ValueError):
                platforms.validate_result(bad)
        with self.assertRaises(ValueError):
            platforms.validate_result(dict(ok, coverage={"stop_reason": "end_of_list", "returned": 1}))

    def test_link_only_is_partial_and_mcp_replay_never_opens_a_page(self):
        data = message("Title: token=hidden\nURL: https://example.org/doc\nText: Bearer private")
        with patch.object(mcp.Reader, "fetch_call", side_effect=AssertionError):
            saved = receipt("exa", data, "manual")
        self.assertEqual(saved["status"], "partial")
        self.assertEqual(saved["missing"], ["summary"])
        self.assertNotIn("hidden", json.dumps(saved))
        self.assertEqual(saved["items"][0]["url"], "https://example.org/doc")
        with self.assertRaises(ValueError):
            platforms.validate_result(dict(saved, status="ok", missing=[]))

    def test_do_not_turn_errors_into_empty_results(self):
        for name, text in (("anysearch", "## Search Results (0 results, 12ms)"), ("exa", "No results found.")):
            self.assertEqual(receipt(name, message(text))["status"], "empty")
            for bad in ({}, message(""), message("format changed"), {"result": {"content": []}}):
                self.assertEqual(receipt(name, bad)["status"], "failed")
            blocked = receipt(name, {"result": {"isError": True, "content": [{"text": "rate limit private"}]}})
            self.assertEqual(blocked["status"], "blocked")
            self.assertNotIn("private", json.dumps(blocked))
        self.assertEqual(receipt("exa", message(EXA, "Title: broken\nURL: javascript:void(0)"))["missing"],
                         ["original_url"])

    def test_urls_retain_public_identity_only(self):
        self.assertEqual(canonical_url("https://example.org/page?utm_campaign=x&v=video&token=secret&session=foo"),
                         "https://example.org/page?v=video")
        for url in ("file:///tmp/x", "http://localhost/", "http://127.0.0.1/", "https://a@host.org/",
                    "https://example.org/%0d", "https://example.org/\\path", "https://www.google.com/goto?url=opaque"):
            with self.assertRaises(ValueError):
                canonical_url(url)
