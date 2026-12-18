"""Offline behaviour of the Zhihu content adapter. All IDs, links and text are fabricated."""

import copy
import json
from pathlib import Path
import re
import socket
import sys
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sources.zhihu import adapter as zh
sys.path.pop(0)


QUESTION = "https://www.zhihu.com/question/100000001"
ANSWER = QUESTION + "/answer/200000001"
ARTICLE = "https://zhuanlan.zhihu.com/p/300000001"
CLI_SEARCH = {
    "Code": 0, "Message": "success",
    "Data": {"HasMore": False, "SearchHashId": "fake", "Items": [
        {"Title": "深圳<em>租房</em>避坑", "ContentType": "Answer", "ContentID": "200000001",
         "ContentText": "签约前核对房产证。联系微信: fakeid123 或 13800000000",
         "Url": ANSWER + "?utm_medium=openapi_platform&utm_source=fake0001",
         "CommentCount": 3, "VoteUpCount": 9, "AuthorName": "虚构作者",
         "AuthorAvatar": "https://picx.zhimg.com/fake.jpg", "AuthorBadgeText": "虚构认证",
         "EditTime": 1797436800, "CommentInfoList": [{"Content": "虚构评论"}],
         "AuthorityLevel": "2", "RankingScore": 0.9},
        {"Title": "作者主页", "ContentType": "People", "ContentID": "fake",
         "ContentText": "不应收录", "Url": "https://www.zhihu.com/people/fake-user",
         "AuthorName": "虚构作者", "EditTime": 1797436800},
        {"Title": "专栏文章", "ContentType": "Article", "ContentID": "300000001",
         "ContentText": "押金条款", "Url": ARTICLE + "?utm_source=fake0001", "EditTime": 1797436800},
    ]},
}
MCP_TEXT = (
    '<zhihu_search query="深圳 租房">\n'
    '<search_item title="押金 &amp; 合同" content_type="Answer" url="' + ANSWER + '?utm_source=x" '
    'author_name="虚构作者" author_avatar="https://picx.zhimg.com/fake.jpg" '
    'edit_time="2026-12-16 20:00:00 +0000 UTC" authority_level="2" ranking_score="0.98">'
    '先看 &lt;em&gt;合同&lt;/em&gt; 再付款</search_item>\n</zhihu_search>')
CLI_ANSWERS = {
    "Code": 0, "Message": "success",
    "Data": {"Items": [
        {"ContentType": "Answer", "ContentToken": "200000001", "Url": ANSWER, "Summary": "先看房本"},
        {"ContentType": "Answer", "ContentToken": "200000009",
         "Url": "https://www.zhihu.com/question/100000009/answer/200000009", "Summary": "别的问题"},
        {"ContentType": "Answer", "ContentToken": "999", "Url": QUESTION + "/answer/200000003",
         "Summary": "编号不一致"},
    ], "Paging": {"IsEnd": False, "NextOffset": 20, "Totals": 40}},
}


def dump(value):
    return json.dumps(value, ensure_ascii=False)


class ZhihuTest(unittest.TestCase):
    def check_items(self, items, scope):
        for item in items:
            self.assertEqual(item["scope"], scope)
            self.assertTrue(item["url"].startswith("https://"))
            self.assertNotIn("?utm", item["url"])
            self.assertLessEqual(set(item), {"url", "scope", "key", "title", "excerpt", "date"})
            if "date" in item:
                self.assertRegex(item["date"], r"^\d{4}-\d{2}-\d{2}$")
        text = dump(items)
        for leak in ("虚构作者", "avatar", "zhimg", "虚构认证", "虚构评论", "13800000000", "fakeid123"):
            self.assertNotIn(leak, text)

    def test_actions_and_routes_in_priority_order(self):
        self.assertEqual(zh.ACTIONS, ("search", "answers", "read"))
        self.assertEqual(zh.routes("search", {"query": "深圳 租房"}), [
            {"via": "zhihu-cli", "argv": ["zhihu-cli", "search", "zhihu", "--query", "深圳 租房",
                                          "--count", "10"]},
            {"via": "zhihu-mcp", "tool": "zhihu_search", "arguments": {"query": "深圳 租房", "count": 10}},
        ])
        answers = zh.routes("answers", {"target": ANSWER + "?utm_source=x", "limit": 30})
        self.assertEqual(answers[0]["argv"], ["zhihu-cli", "question", "answers", "--question-url",
                                              QUESTION, "--limit", "30"])
        self.assertEqual([r["via"] for r in answers], ["zhihu-cli", "host.browser"])
        self.assertEqual(answers[1]["open"], QUESTION)
        read = zh.routes("read", {"target": "https://zhihu.com/question/100000001/answer/200000001/"})
        self.assertEqual([(r["via"], r["open"]) for r in read], [("host.browser", ANSWER)])
        self.assertIn("instruction", read[0])

    def test_unsafe_or_inapplicable_params_raise(self):
        bad = [
            ("vote", {"query": "租房"}), ("search", {}), ("search", {"query": "租"}),
            ("search", {"query": "-h 租房"}), ("search", {"query": " 租房"}),
            ("search", {"query": "租房 13800000000"}), ("search", {"query": "租房\n押金"}),
            ("search", {"query": "租房", "limit": 11}), ("search", {"query": "租房", "limit": True}),
            ("search", {"query": "租房", "target": ANSWER}), ("search", {"query": "租房", "offset": 0}),
            ("answers", {"target": "https://www.zhihu.com/answer/200000001"}),
            ("answers", {"target": QUESTION, "limit": 51}), ("answers", {"query": "租房"}),
            ("read", {"target": QUESTION, "limit": 10}),
            ("read", {"target": "https://www.zhihu.com/people/fake-user"}),
            ("read", {"target": "https://www.zhihu.com/zvideo/400000001"}),
            ("read", {"target": "http://www.zhihu.com/question/100000001"}),
            ("read", {"target": "https://user:pw@www.zhihu.com/question/100000001"}),
            ("read", {"target": "https://www.zhihu.com.evil.example/question/100000001"}),
            ("read", {"target": "https://www.zhihu.com/search?q=1"}),
        ]
        for action, params in bad:
            with self.subTest(action=action, params=params), self.assertRaises(ValueError):
                zh.routes(action, params)

    def test_cli_search_keeps_summary_fields_only(self):
        items, missing = zh.parse("search", {"query": "深圳 租房"}, CLI_SEARCH, "zhihu-cli")
        self.assertEqual(missing, ["original_url"])
        self.assertEqual(items[0], {
            "url": ANSWER, "scope": "summary", "key": "zhihu:answer:200000001",
            "title": "深圳 租房 避坑", "excerpt": "签约前核对房产证。联系＊ 或 ＊", "date": "2026-12-17"})
        self.assertEqual(items[1]["key"], "zhihu:article:300000001")
        self.assertEqual(items[1]["url"], ARTICLE)
        self.check_items(items, "summary")

    def test_cli_rows_limit_and_duplicates(self):
        rows = copy.deepcopy(CLI_SEARCH["Data"]["Items"])
        rows.insert(1, dict(rows[0]))
        items, missing = zh.parse("search", {"query": "深圳 租房", "limit": 1}, rows, "zhihu-cli")
        self.assertEqual([i["key"] for i in items], ["zhihu:answer:200000001"])
        self.assertEqual(missing, [])
        items, _ = zh.parse("search", {"query": "深圳 租房"}, rows, "zhihu-cli")
        self.assertEqual(len(items), 2)

    def test_business_errors_never_read_as_empty(self):
        self.assertEqual(zh.parse("search", {"query": "深圳 租房"},
                                  {"Code": 0, "Data": {"Items": []}}, "zhihu-cli"), ([], []))
        for payload in ({"Code": 20001, "Message": "auth", "Data": None},
                        {"Code": 30001, "Data": {"Items": []}},
                        {"ok": False, "error": {"source": "cli", "code": "AUTH_REQUIRED"}},
                        {"Code": 0, "Data": {}}, "Items", [1]):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                zh.parse("search", {"query": "深圳 租房"}, payload, "zhihu-cli")

    def test_mcp_text_is_parsed_without_xml_entities(self):
        result = {"content": [{"type": "text", "text": MCP_TEXT}]}
        expected = ([{"url": ANSWER, "scope": "summary", "key": "zhihu:answer:200000001",
                      "title": "押金 & 合同", "excerpt": "先看 合同 再付款", "date": "2026-12-17"}], [])
        for payload in (result, {"jsonrpc": "2.0", "id": 3, "result": result}, MCP_TEXT,
                        result["content"]):
            with self.subTest(payload=type(payload).__name__):
                self.assertEqual(zh.parse("search", {"query": "深圳 租房"}, payload, "zhihu-mcp"),
                                 expected)
        empty = '<zhihu_search query="深圳 租房">\n</zhihu_search>'
        self.assertEqual(zh.parse("search", {"query": "深圳 租房"}, empty, "zhihu-mcp"), ([], []))
        for payload in ({"isError": True, "content": [{"type": "text", "text": "quota"}]},
                        "plain text", '<!DOCTYPE x [<!ENTITY a "b">]>' + MCP_TEXT,
                        '<zhihu_search><search_item title="unclosed">x</zhihu_search>'):
            with self.subTest(payload=str(payload)[:20]), self.assertRaises(ValueError):
                zh.parse("search", {"query": "深圳 租房"}, payload, "zhihu-mcp")

    def test_answers_check_question_and_paging(self):
        params = {"target": QUESTION}
        items, missing = zh.parse("answers", params, CLI_ANSWERS, "zhihu-cli")
        self.assertEqual(items, [{"url": ANSWER, "scope": "summary", "key": "zhihu:answer:200000001",
                                  "excerpt": "先看房本"}])
        self.assertEqual(missing, ["original_url", "answers"])
        ended = copy.deepcopy(CLI_ANSWERS)
        ended["Data"].update(Items=ended["Data"]["Items"][:1], Paging={"IsEnd": True})
        self.assertEqual(zh.parse("answers", params, ended, "zhihu-cli")[1], [])
        ended["Data"]["Paging"] = {"IsEnd": False}
        self.assertEqual(zh.parse("answers", params, ended, "zhihu-cli")[1], ["paging"])
        rows = ended["Data"]["Items"]
        self.assertEqual(zh.parse("answers", params, rows, "zhihu-cli")[1], ["paging"])
        self.assertEqual(zh.parse("answers", dict(params, limit=1), rows, "zhihu-cli")[1], [])
        loose = [{"Url": "https://www.zhihu.com/answer/200000005", "Summary": "服务给的链接"}]
        self.assertEqual(zh.parse("answers", dict(params, limit=1), loose, "zhihu-cli")[0][0]["key"],
                         "zhihu:answer:200000005")

    def test_answers_from_browser_material(self):
        material = {"items": [
            {"url": ANSWER, "excerpt": "签约前先核对房产证和业主身份证"},
            {"url": "https://www.zhihu.com/answer/200000005", "excerpt": "无法确认属于该问题"},
        ], "truncated": True}
        items, missing = zh.parse("answers", {"target": QUESTION}, material, "host.browser")
        self.assertEqual([i["key"] for i in items], ["zhihu:answer:200000001"])
        self.assertEqual(missing, ["original_url", "answers"])
        self.check_items(items, "summary")
        for bad in ({"items": [{"url": ANSWER, "author": "虚构作者"}]}, {"items": [], "extra": 1},
                    {"items": [], "truncated": "yes"}, "text"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                zh.parse("answers", {"target": QUESTION}, bad, "host.browser")

    def test_read_marks_only_opened_original_as_body(self):
        material = {"url": ANSWER + "?utm_source=x", "title": "在深圳租房要注意什么？",
                    "date": "发布于 2026-12-17 10:30", "excerpts": ["签约前先核对房产证", "联系 @某人 看房"],
                    "truncated": False}
        items, missing = zh.parse("read", {"target": "https://www.zhihu.com/answer/200000001"},
                                  material, "host.browser")
        self.assertEqual(missing, [])
        self.assertEqual([i["excerpt"] for i in items], ["签约前先核对房产证", "联系 ＊ 看房"])
        self.assertEqual(items[0], {"url": ANSWER, "scope": "body", "key": "zhihu:answer:200000001",
                                    "title": "在深圳租房要注意什么？", "date": "2026-12-17",
                                    "excerpt": "签约前先核对房产证"})
        self.check_items(items, "body")
        partial = {"url": ANSWER, "date": "昨天 10:30", "excerpts": [], "truncated": True}
        self.assertEqual(zh.parse("read", {"target": ANSWER}, partial, "host.browser"),
                         ([], ["body", "title", "date", "full_text"]))

    def test_read_rejects_wrong_page_and_bad_material(self):
        params = {"target": ANSWER}
        bad = [
            {"url": "https://www.zhihu.com/signin?next=%2Fquestion%2F100000001", "excerpts": ["x"]},
            {"url": QUESTION + "/answer/200000002", "excerpts": ["x"]},
            {"url": QUESTION, "excerpts": ["x"]},
            {"excerpts": ["x"]},
            {"url": ANSWER, "excerpts": ["长" * 141]},
            {"url": ANSWER, "excerpts": ["x"] * 11},
            {"url": ANSWER, "excerpts": [""]},
            {"url": ANSWER, "author": "虚构作者"},
            {"url": ANSWER, "title": 1},
            "正文",
        ]
        for material in bad:
            with self.subTest(material=material), self.assertRaises(ValueError):
                zh.parse("read", params, material, "host.browser")
        for action, p, via in (("read", params, "zhihu-cli"), ("search", {"query": "深圳 租房"}, "opencli"),
                               ("answers", {"target": QUESTION}, "zhihu-mcp")):
            with self.subTest(via=via), self.assertRaises(ValueError):
                zh.parse(action, p, {"url": ANSWER}, via)

    def test_pasted_search_results_parse_as_host_material(self):
        self.assertNotIn("host.browser", [r["via"] for r in zh.routes("search", {"query": "深圳 租房"})])
        pasted = {"items": [{"url": ARTICLE + "?utm_source=x", "title": "押金条款", "date": "2026-12-17"},
                            {"url": "https://www.zhihu.com/people/fake-user", "title": "主页"}],
                  "truncated": True}
        self.assertEqual(zh.parse("search", {"query": "深圳 租房"}, pasted, "host.browser"), ([
            {"url": ARTICLE, "scope": "summary", "key": "zhihu:article:300000001", "title": "押金条款",
             "date": "2026-12-17"}], ["original_url", "results"]))
        with self.assertRaises(ValueError):
            zh.parse("search", {"query": "深圳 租房"}, [{"Url": ARTICLE}], "host.browser")

    def test_dates_are_plausible_beijing_days(self):
        self.assertEqual(zh._day(1797436800), "2026-12-17")
        self.assertEqual(zh._day("1797436800000"), "2026-12-17")
        self.assertEqual(zh._day("2026-12-16 16:30:00 +0000 UTC"), "2026-12-17")
        self.assertEqual(zh._day("2026年12月7日"), "2026-12-07")
        for value in ("2999-01-01", "2026-02-30", "3天前", 0, True, None, "1999-01-01"):
            with self.subTest(value=value):
                self.assertIsNone(zh._day(value))

    def test_adapter_stays_offline_and_import_only(self):
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network")):
            zh.routes("search", {"query": "深圳 租房"})
            zh.parse("search", {"query": "深圳 租房"}, CLI_SEARCH, "zhihu-cli")
        source = Path(zh.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"sys\.path|argparse|subprocess|__main__|urlopen|socket")
        self.assertIsInstance(zh.ACTIONS, tuple)
        self.assertEqual(set(zh.VIAS), set(zh.ACTIONS))

    def test_guide_has_valid_examples(self):
        zhihu = (ROOT / "sources/zhihu/hosts.md").read_text(encoding="utf-8")
        read, answers = [json.loads(b) for b in re.findall(r"```json\n(.*?)```", zhihu, re.S)][::-1]
        self.assertEqual(zh.parse("read", {"target": read["url"]}, read, "host.browser")[1], [])
        self.assertEqual(zh.parse("answers", {"target": QUESTION}, answers, "host.browser"),
                         ([{"url": ANSWER, "scope": "summary", "key": "zhihu:answer:200000001",
                            "excerpt": "签约前先核对房产证和业主身份证"}], ["answers"]))


if __name__ == "__main__":
    unittest.main()
