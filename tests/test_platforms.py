"""Exercise the common source boundary with captured shapes and fake local executables."""

import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

if __package__:
    from .cli_case import ROOT, CliTestCase
else:
    from cli_case import ROOT, CliTestCase

sys.path[:0] = [str(ROOT), str(ROOT / "skills/shopping/scripts")]
from core import preflight, platforms, receipts
from core.catalog import load
from sources.zhihu.cli import binary as zhihu_binary
from evidence import prepare
from comparison import compare
del sys.path[:2]

ID = "900000000001"
PARAMS = {"target": ID}
SEARCH = {"query": "示例四件套", "limit": 5}
SKUS = [{"item_id": ID, "sku_id": "910000000001", "spec": "枕套", "price": "39.00", "stock": 8,
         "sub_price": None, "saleable": True},
        {"item_id": ID, "sku_id": "910000000002", "spec": "四件套", "price": "299.00", "stock": 3,
         "sub_price": None, "saleable": True}]


class SourceBoundaryTest(CliTestCase):
    def setUp(self):
        super().setUp()
        self.env["PATH"] = str(self.tmp)

    def cli(self, *args, data=None, fail=False):
        return self.command_json(ROOT / "agent.py", *args, stdin=json.dumps(data), expected=2 if fail else 0)

    def test_supplementary_attempts_must_explain_their_outcome(self):
        first = {"code": 0, "data": {"total": 1, "merged_by_type": {
            "quark": [{"url": "https://pan.quark.cn/s/fixture01", "note": "示例"}]}}}
        result = platforms.normalize("pansou", "search", SEARCH, "pansou-api",
                                     receipts.ReadAttempts((first, {"error": "RATE_LIMITED"})))
        platforms.validate_result(result)
        ok, blocked = result["attempts"]
        for attempts in ([ok], [blocked, ok], [ok, ok], [ok, blocked, blocked],
                         [ok, dict(blocked, via="manual")], [ok, dict(blocked, code="TIMEOUT")]):
            with self.subTest(attempts=attempts), self.assertRaises(ValueError):
                platforms.validate_result(dict(result, attempts=attempts))
        with self.assertRaises(ValueError):
            platforms.validate_result(dict(result, error=None))
        bad_row = {"code": 0, "data": {"total": 1, "merged_by_type": {"quark": [{}]}}}
        empty = {"code": 0, "data": {"total": 0}}
        invalid = platforms.normalize("pansou", "search", SEARCH, "pansou-api",
                                      receipts.ReadAttempts((bad_row, empty)))
        self.assertEqual(platforms.validate_result(invalid)["status"], "failed")
        other = platforms.normalize("taobao", "sku", PARAMS, "opencli", SKUS)
        with self.assertRaises(ValueError):
            platforms.validate_result(dict(other, attempts=other["attempts"] * 2))

    def test_pansou_checks_combined_counts_and_real_reads(self):
        def page(key):
            return {"code": 0, "data": {"total": 1, "merged_by_type": {
                "quark": [{"url": "https://pan.quark.cn/s/" + key, "note": "示例"}]}}}

        first = page("fixture01")
        for second, limit, expected in ((first, 20, "ok"), (page("fixture02"), 1, "partial")):
            batch = receipts.ReadAttempts((first, second))
            result = platforms.normalize("pansou", "search", dict(SEARCH, limit=limit), "pansou-api", batch)
            self.assertEqual(platforms.validate_result(result)["status"], expected)
            changed = dict(result, status="partial", missing=["search"]) if expected == "ok" else \
                dict(result, status="ok", missing=[])
            with self.assertRaises(ValueError):
                platforms.validate_result(changed)
            del changed["collected"]
            with self.assertRaises(ValueError):
                platforms.validate_result(changed)
        for code in ("SKIPPED", "SOURCE_STOPPED"):
            with patch("sources.pansou.client._call", return_value=({"error": {"code": code}}, None)):
                result = platforms.execute("pansou", "search", SEARCH, "pansou-api")
            self.assertEqual(platforms.validate_result(result)["status"], "failed")
            self.assertEqual(len(result["attempts"]), 1)

    def test_runtime_and_catalog_agree(self):
        catalog = load()
        for name in platforms.SOURCES:
            module = platforms.adapter(name)
            self.assertEqual(list(module.ACTIONS), catalog["sources"][name]["actions"])
            self.assertTrue(any(name in skill["sources"] for skill in catalog["skills"].values()), name)
            self.assertFalse(set(module.ACTIONS) & {"download", "login", "post", "buy", "message"})
        self.assertEqual(set(catalog["sources"]), set(platforms.SOURCES) | {"xiaohongshu"})
        self.assertTrue({"taobao", "pinduoduo", "xianyu", "zhihu", "xiaohongshu", "1688", "reddit", "x"} <=
                        set(catalog["skills"]["shopping"]["sources"]))
        self.assertEqual(set(catalog["skills"]["video-digest"]["sources"]), {"bilibili", "youtube"})

    def test_local_manifest_can_rule_out_an_unavailable_sku_command_without_execution(self):
        package = self.tmp / "opencli"
        tool = package / "dist/src/main.js"
        tool.parent.mkdir(parents=True)
        tool.touch()
        manifest = package / "cli-manifest.json"
        with patch.object(preflight.shutil, "which", return_value=str(tool)), \
                patch.object(subprocess, "run", side_effect=AssertionError("unexpected tool")):
            self.assertIsNone(preflight._opencli_reads("taobao"))
            manifest.write_text(json.dumps([{"site": "taobao", "name": "detail", "access": "read"},
                                            {"site": "taobao", "name": "sku", "access": "write"}]))
            self.assertEqual(preflight._opencli_reads("taobao"), ["detail"])
            result = platforms.execute("taobao", "sku", PARAMS, "opencli")
            self.assertEqual(result["error"]["code"], "TOOL_UNAVAILABLE")

    def test_only_declared_capabilities_and_no_implicit_calls(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("unexpected tool")):
            for name in platforms.SOURCES:
                for action, example in platforms.adapter(name).DESCRIBE["example"].items():
                    self.assertEqual(platforms.plan(name, action, example, [])["steps"], [])
                    with self.assertRaises(ValueError):
                        platforms.execute(name, action, example, "host.browser")
                with self.assertRaises(ValueError):
                    platforms.execute(name, "buy", SEARCH, "opencli")
            with self.assertRaises(ValueError):
                platforms.execute("zhihu", "search", SEARCH, "zhihu-cli")
        result = self.cli("skill", "shopping", "plan", "--query", "四件套", "--city", "深圳",
                          "--have", "host.browser", "--have", "opencli")
        self.assertFalse(result["executed"])
        short = self.cli("skill", "shopping", "plan", "--query", "茶", "--have", "opencli")
        self.assertEqual([r["source"] for r in short["products"]], ["taobao", "pinduoduo"])
        self.assertTrue(short["products"][0]["steps"])
        used = self.cli("skill", "shopping", "plan", "--query", "沙发", "--include-xianyu", "--have", "opencli")
        self.assertEqual([r["source"] for r in used["products"]], ["taobao", "pinduoduo", "xianyu"])
        self.assertNotIn("--city", used["products"][-1]["steps"][0]["argv"])
        self.assertEqual(short["experience"][0]["unavailable"], "BAD_INPUT")
        self.assertEqual([r["source"] for r in result["experience"]], ["zhihu", "xiaohongshu"])
        self.assertEqual([r["source"] for r in result["products"]], ["taobao", "pinduoduo", "xianyu"])
        for item in result["products"]:
            self.assertEqual("深圳" in str(item), item["source"] == "xianyu")

    def test_search_and_shopping_share_xiaohongshu_routes(self):
        args = ("plan", "--query", "四件套", "--limit", "3", "--have", "opencli,host.browser,zhihu-cli")
        search = self.cli("skill", "search", *args, "--only", "xiaohongshu")
        shopping = self.cli("skill", "shopping", *args)
        xhs = shopping["experience"][1]
        self.assertEqual(xhs["source"], "xiaohongshu")
        self.assertEqual(xhs["input"], {"query": "四件套", "limit": 3, "sort": "comprehensive"})
        self.assertEqual(search["steps"], xhs["steps"])
        step, = search["steps"]
        self.assertEqual((step["via"], step["fallback"]), ("opencli", "host.browser"))
        standalone = self.cli("source", "xiaohongshu", "route", "--action", "search",
                              "--query", "四件套", "--have", "opencli")
        self.assertEqual(standalone["input"]["sort"], "latest")

    def test_error_boundaries_do_not_disclose_tool_messages(self):
        for code, expected in (("AUTH_REQUIRED", "NEED_LOGIN"), ("CAPTCHA", "CAPTCHA"),
                               ("RATE_LIMITED", "RATE_LIMITED"), ("SECURITY_BLOCK", "ACCESS_RESTRICTED")):
            r = platforms.normalize("taobao", "detail", PARAMS, "opencli",
                                    {"ok": False, "error": {"code": code, "message": "SECRET"}})
            self.assertEqual(r["status"], "blocked")
            self.assertEqual(r["error"]["code"], expected)
            self.assertNotIn("SECRET", str(r))
        r = platforms.normalize("xianyu", "detail", PARAMS, "opencli", {
            "error": {"code": "EMPTY_RESULT", "hint": "Xianyu item detail is blocked by verification"}})
        self.assertEqual(r["status"], "blocked")
        for code in (20001, 30001, 30002, 30003):
            r = platforms.normalize("zhihu", "search", SEARCH, "zhihu-cli", {"Code": code})
            self.assertEqual(r["status"], "blocked")
        r = platforms.normalize("xianyu", "search", SEARCH, "opencli", [], exit_code=77)
        self.assertEqual(r["error"], {"code": "NEED_LOGIN"})

    def test_failed_is_not_empty_and_same_source_stops(self):
        for raw in ([], {}, {"ok": True, "data": []}, {"ok": False, "error": {"code": "EMPTY_RESULT"}}):
            r = platforms.normalize("taobao", "reviews", PARAMS, "opencli", raw)
            self.assertEqual(r["status"], "failed")
        reviews = platforms.normalize("taobao", "reviews", PARAMS, "host.browser", {"empty": True})
        self.assertEqual(prepare([reviews])["coverage"][0]["status"], "empty")
        blocked = platforms.normalize("xianyu", "search", SEARCH, "opencli", {"error": "NEED_LOGIN"})
        none = platforms.normalize("xianyu", "search", SEARCH, "host.browser", {"empty": True})
        skipped = platforms.normalize("xianyu", "search", SEARCH, "host.browser", {"error": "SOURCE_STOPPED"})
        self.assertEqual(none["status"], "empty")
        with self.assertRaises(ValueError):
            prepare([blocked, none])
        other = platforms.normalize("taobao", "sku", PARAMS, "opencli", SKUS)
        self.assertEqual(len(prepare([blocked, skipped, other])["offers"]), 2)

    def test_cart_is_explicit_and_read_only(self):
        args = ("--action", "cart", "--limit", "3")
        self.assertEqual(platforms.plan("taobao", "cart", {}, ["host.browser"])["steps"], [])
        planned = self.cli("source", "taobao", "route", *args, "--have", "opencli")
        step, = planned["steps"]
        self.assertEqual(step["argv"], ["opencli", "taobao", "cart", "--limit", "3", "-f", "json"])
        check = ("source", "taobao", "check-call", *args)
        self.assertTrue(self.cli(*check, data=step)["allowed"])
        for name in ("add-cart", "login", "whoami", "delete"):
            step["argv"][2] = name
            self.cli(*check, data=step, fail=True)
        with patch.object(preflight, "_opencli_reads", return_value=["search", "add-cart"]), \
                patch.object(subprocess, "run", side_effect=AssertionError("unexpected call")):
            self.assertEqual(platforms.execute("taobao", "cart", {}, "opencli")["error"]["code"],
                             "TOOL_UNAVAILABLE")

    def test_cart_has_no_product_identity_or_ranked_price(self):
        row = {"index": 1, "title": "示例商品", "spec": "颜色分类：蓝", "shop": "示例店",
               "price": "￥1,299.00", "buyer": "secret-user", "url": "https://example.org/", "item_id": ID}
        data = {"ok": True, "data": [row, dict(row, spec="颜色分类：白"), dict(row, title="第三条")]}
        r = platforms.normalize("taobao", "cart", {"limit": 2}, "opencli", data)
        self.assertEqual(r["input"], {"limit": 2})
        self.assertEqual(r["items"][0], {"scope": "cart", "title": "示例商品", "variant": "颜色分类：蓝",
                                         "price": "1299.00", "shop": "示例店"})
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["missing"], ["item_id", "sku_id", "quantity"])
        self.assertEqual(r["coverage"], {"limit": 2, "returned": 2, "window": "loaded_rows",
                                         "stop_reason": "user_limit"})
        report = compare(prepare([r]))
        self.assertEqual([i["variant"] for i in report["reading"]], ["颜色分类：蓝", "颜色分类：白"])
        self.assertFalse(report["groups"] or report["pending"])
        self.assertNotIn("secret-user", str(r))
        with self.assertRaises(ValueError):
            prepare([dict(r, missing=["quantity"])])
        with self.assertRaises(ValueError):
            prepare([{k: v for k, v in r.items() if k != "coverage"}])
        r["items"][0]["item_id"] = ID
        with self.assertRaises(ValueError):
            prepare([r])

    def test_cart_missing_fields_empty_and_login(self):
        def cart(data, via="opencli"):
            return platforms.validate_result(platforms.normalize("taobao", "cart", {}, via, data))
        r = cart([{"title": "示例商品", "price": "0"}, {"title": ""}])
        self.assertEqual(r["coverage"]["stop_reason"], "tool_limit")
        self.assertEqual(r["coverage"]["limit"], 10)
        self.assertIsNone(r["items"][0]["price"])
        self.assertTrue({"cart", "price", "variant", "shop"} <= set(r["missing"]))
        self.assertEqual(cart([])["status"], "failed")
        self.assertEqual(cart({"error": {"code": "AUTH_REQUIRED"}})["status"], "blocked")
        self.assertEqual(cart({"empty": True}, "manual")["status"], "empty")
        self.assertEqual(cart({"read": ["cart"], "items": [{"title": "示例商品"}]}, "manual")["status"], "partial")
        with self.assertRaises(ValueError):
            cart({"items": [{"title": "示例商品", "account": "bad"}]}, "manual")
        with self.assertRaises(ValueError):
            cart({"empty": True}, "host.browser")

    def test_fabricated_call_rejected(self):
        args = ["--action", "detail", "--target", ID]
        route = self.cli("source", "taobao", "route", *args, "--have", "opencli")["steps"][0]
        cmd = ("source", "taobao", "check-call", *args)
        self.assertEqual(self.cli(*cmd, data=route), {"allowed": True})
        self.assertEqual(route["argv"], ["opencli", "taobao", "detail", ID, "-f", "json"])
        route["argv"][2] = "purchase"
        self.cli(*cmd, data=route, fail=True)
        self.cli("source", "taobao", "run", "--action", "search", "--query=--help", "--via", "opencli", fail=True)
        self.cli("source", "taobao", "normalize", *args, "--via", "unknown", data=[], fail=True)
        self.cli("source", "taobao", "route", "--action", "reviews", "--target", ID, "--limit", "21", fail=True)

    def test_only_explicit_run_launches_cli_and_output_flows_into_decision(self):
        cmd = ("source", "taobao", "run", "--action", "sku", "--target", ID, "--via", "opencli")
        self.assertEqual(self.cli(*cmd)["error"]["code"], "TOOL_UNAVAILABLE")
        self.assertFalse(self.cli("source", "taobao", "doctor")["access_checked"])
        tool = self.tmp / "opencli"
        tool.write_text(f"#!{sys.executable}\nimport sys, json\n"
                        f"assert sys.argv[1:4] == ['taobao', 'sku', '{ID}']\n"
                        f"print(json.dumps({{'ok':True,'data':{SKUS!r}}}))\n", encoding="utf-8")
        tool.chmod(0o700)
        r = self.cli(*cmd)
        self.assertEqual(len(r["items"]), 2)
        review = self.cli("source", "taobao", "normalize", "--action", "reviews", "--target", ID,
                          "--via", "opencli", data=[{"user": "secret-buyer", "spec": "四件套",
                                                    "content": "洗一次后缩了两厘米", "date": "2025-01-01"}])
        draft = self.cli("skill", "shopping", "prepare", data=[r, review])
        self.assertNotIn("secret-buyer", str(draft))
        self.assertEqual(len(draft["samples"]), 1)
        self.assertEqual(len(compare(draft)["pending"]), 2)
        selected = draft["offers"][1]
        selected.update(match={"model": "示例 A", "size": "200×230cm", "units": 4, "version": "标准"},
                        price_verified=True, shipping=0, condition="new")
        report = self.cli("skill", "shopping", "compare", data=draft)
        self.assertEqual(report["groups"][0]["offers"][0]["total"], "299.00")
        self.assertEqual(len(report["pending"]), 1)

    def test_zhihu_official_install_layouts_and_explicit_override(self):
        with patch.dict(os.environ, {"HOME": str(self.tmp), "PATH": str(self.tmp)}, clear=True):
            decoy = self.tmp / "zhihu-cli"
            decoy.touch(mode=0o700)
            self.assertIsNone(zhihu_binary())
            for platform, variables, directory in (
                ("darwin", {}, "Library/Application Support/zhihu-cli"),
                ("linux", {}, ".local/share/zhihu-cli"),
                ("linux", {"XDG_DATA_HOME": str(self.tmp / "xdg")}, "xdg/zhihu-cli"),
                ("darwin", {"ZHIHU_CLI_HOME": str(self.tmp / "custom")}, "custom"),
            ):
                with self.subTest(platform=platform, directory=directory), \
                        patch.object(sys, "platform", platform), patch.dict(os.environ, variables):
                    binary = self.tmp / directory / "current/zhihu-cli"
                    binary.parent.mkdir(parents=True)
                    binary.touch(mode=0o600)
                    self.assertIsNone(zhihu_binary())
                    binary.chmod(0o700)
                    self.assertEqual(zhihu_binary(), str(binary))
                    os.environ["PERSONAL_AGENT_ZHIHU_CLI"] = ""
                    self.assertIsNone(zhihu_binary())
                    os.environ["PERSONAL_AGENT_ZHIHU_CLI"] = str(decoy)
                    self.assertEqual(zhihu_binary(), str(decoy))

    def test_official_cli_requires_trusted_path_and_metered_opt_in(self):
        self.env["PERSONAL_AGENT_ZHIHU_CLI"] = ""
        cmd = ("source", "zhihu", "run", "--action", "search", "--query", "棉被", "--via", "zhihu-cli")
        self.cli(*cmd, fail=True)
        self.assertEqual(self.cli(*cmd, "--allow-metered")["status"], "failed")
        tool = self.tmp / "official"
        data = {"Code": 0, "Data": {"Items": [{"Url": "https://www.zhihu.com/question/123456"}]}}
        tool.write_text(f"#!{sys.executable}\nimport sys\nassert sys.argv[1:3] == ['search','zhihu']\n"
                        f"print({json.dumps(data)!r})\n", encoding="utf-8")
        tool.chmod(0o700)
        self.env["PERSONAL_AGENT_ZHIHU_CLI"] = str(tool)
        result = self.cli(*cmd, "--allow-metered")
        self.assertEqual(result["items"][0]["scope"], "summary")

    def test_nested_results_cannot_hide_a_refusal(self):
        for wrapped in ({"code": "RATE_LIMITED", "result": {"content": []}},
                        {"ok": False, "result": {"error": {"code": "RATE_LIMITED"}}},
                        {"error": "BAD_INPUT", "result": {"error": "RATE_LIMITED"}},
                        {"result": {"error": {"code": "RATE_LIMITED"}}}):
            out = platforms.normalize("zhihu", "search", SEARCH, "zhihu-mcp", wrapped)
            self.assertEqual(platforms.validate_result(out)["status"], "blocked")
            self.assertEqual(out["error"], {"code": "RATE_LIMITED"})

    def test_metered_optional_reader_needs_authorization_before_fetching(self):
        module = platforms.adapter("wikidata")
        via = "wikidata-mcp"
        reader = module.OPTIONAL_READERS[via]
        with patch.dict(module.DESCRIBE["paths"][via], quota="test_quota"), \
                patch.object(reader, "fetch_call", return_value={"error": "TIMEOUT"}) as fetch:
            with self.assertRaisesRegex(ValueError, "allow-metered"):
                platforms.execute("wikidata", "search", SEARCH, via)
            fetch.assert_not_called()
            platforms.execute("wikidata", "search", SEARCH, via, allow_metered=True)
            fetch.assert_called_once()

    def test_zhihu_preserves_read_depth_and_strips_tracking(self):
        url = "https://www.zhihu.com/question/123456/answer/345678"
        target = url + "?utm_source=SECRET"
        raw = {"url": target, "title": "睡了一年", "excerpts": ["面料有轻微起球。"], "truncated": True}
        article = platforms.normalize("zhihu", "read", {"target": target}, "host.browser", raw)
        self.assertEqual(article["status"], "partial")
        self.assertNotIn("SECRET", str(article))
        self.assertIn("full_text", article["missing"])
        pasted = platforms.normalize("zhihu", "search", SEARCH, "manual", [{"url": url}])
        self.assertEqual(prepare([pasted])["coverage"][0]["via"], ["manual"])
        summary = platforms.normalize("zhihu", "search", SEARCH, "zhihu-cli",
                                      {"Code": 0, "Data": {"Items": [{"Url": "https://www.zhihu.com/question/123456"}]}})
        draft = prepare([summary, article])
        self.assertEqual([r["scope"] for r in draft["reading"]], ["summary", "body"])
        self.assertFalse(draft["offers"])
        for rc, code in ((3, "NEED_LOGIN"), (4, "QUOTA_EXCEEDED"), (5, "TIMEOUT")):
            self.assertEqual(platforms.normalize("zhihu", "search", SEARCH, "zhihu-cli", None,
                                                 exit_code=rc)["error"]["code"], code)

    def test_zhihu_rechecks_answer_membership_on_batch_import(self):
        question = "https://www.zhihu.com/question/123456"
        other = "https://www.zhihu.com/question/999999"
        answer = question + "/answer/345678"
        receipt = platforms.normalize("zhihu", "answers", {"target": question}, "host.browser", [{"url": answer}])
        self.assertEqual(prepare([receipt])["reading"][0]["url"], answer)
        item = receipt["items"][0]
        for changed in (dict(item, url=other + "/answer/345678"),
                        dict(item, url=question, key="zhihu:question:123456"),
                        dict(item, url="https://www.zhihu.com/answer/345678", question="123456"),
                        dict(item, scope="body"), dict(item, cites=other)):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                prepare([dict(receipt, items=[changed])])
        short = platforms.normalize("zhihu", "answers", {"target": answer}, "zhihu-cli",
                                    [{"Url": "https://www.zhihu.com/answer/345678"}])
        self.assertEqual(prepare([short])["reading"][0]["key"], item["key"])
        for result in (receipt, short):
            with self.assertRaises(ValueError):
                prepare([dict(result, input=dict(result["input"], target=other))])
        del short["items"][0]["question"]
        with self.assertRaises(ValueError):
            prepare([short])
        data = {"url": answer, "excerpts": ["正文"]}
        read = platforms.normalize("zhihu", "read", {"target": answer}, "manual", data)
        with self.assertRaises(ValueError):
            prepare([dict(read, input={"target": other + "/answer/345678"})])
        with self.assertRaises(ValueError):
            platforms.normalize("zhihu", "read", {"target": other + "/answer/345678"}, "manual", data)
        for via in ("manual", "host.browser"):
            short_url = "https://www.zhihu.com/answer/345678"
            with self.assertRaises(ValueError):
                platforms.normalize("zhihu", "read", {"target": answer}, via, dict(data, url=short_url))
            short_read = platforms.normalize("zhihu", "read", {"target": short_url}, via, dict(data, url=short_url))
            with self.assertRaises(ValueError):
                prepare([dict(short_read, input={"target": answer})])
            read = platforms.normalize("zhihu", "read", {"target": "https://www.zhihu.com/answer/345678"},
                                       via, dict(data, excerpts=["第一段", "第二段"]))
            self.assertEqual(len(prepare([read])["reading"]), 2)
            read["items"][1]["url"] = other + "/answer/345678"
            with self.assertRaises(ValueError):
                prepare([read])

    def test_receipt_identity(self):
        result = platforms.normalize("taobao", "sku", PARAMS, "opencli", SKUS)
        result["items"][0]["item_id"] = "910000000008"
        with self.assertRaises(ValueError):
            prepare([result])

    def test_thread_only_attributes_replies_reachable_from_target(self):
        rows = [{"id": "501", "author": "example", "text": "试用第一天"},
                {"id": "502", "author": "example", "text": "不是这个型号", "in_reply_to": "999"},
                {"id": "503", "text": "编号不符", "in_reply_to": "501", "url": "https://x.com/i/status/505"},
                {"id": "504", "text": "直接回复", "in_reply_to": "501"},
                {"id": "506", "author": "example", "text": "试用第七天", "in_reply_to": "504"}]
        result = platforms.normalize("x", "read", {"target": "https://x.com/i/status/501"}, "opencli", rows)
        self.assertEqual([i["excerpt"] for i in prepare([result])["reading"]], ["试用第一天", "直接回复", "试用第七天"])
        self.assertEqual(result["items"][-1]["part"], "author_reply")

    def test_overseas_thread_preserves_attribution_without_becoming_a_price_or_buyer_review(self):
        for source, url in (("reddit", "https://www.reddit.com/r/example/comments/az123/"),
                            ("x", "https://x.com/example/status/1234567890123456789")):
            with self.subTest(source=source):
                material = {"url": url, "date": "2025-01-02", "title": "测试反馈",
                            "excerpts": ["首购只有基础款", {"part": "quote", "text": "有人说加强款更好"},
                                         {"part": "author_reply", "depth": 0, "text": "追加说明，版本不同"}],
                            "read": ["full_text"]}
                thread = platforms.normalize(source, "read", {"target": url}, "manual", material)
                draft = prepare([thread])
                self.assertEqual([i["part"] for i in draft["reading"]], ["post", "quote", "author_reply"])
                self.assertIn("comments", draft["coverage"][0]["missing"])
                self.assertEqual((draft["offers"], draft["samples"]), ([], []))
                thread["items"][1]["origin"] = url + "?tracking=private"
                with self.assertRaises(ValueError):
                    prepare([thread])
                no_hits = platforms.normalize(source, "search", SEARCH, "host.websearch", {"items": []})
                self.assertEqual(no_hits["error"]["code"], "NO_CONTENT")
                explicit = platforms.normalize(source, "search", SEARCH, "host.websearch", {"empty": True})
                self.assertEqual((explicit["status"], explicit["via"]), ("empty", ["host.websearch"]))
                platforms.validate_result(explicit)
                error = {"error": {"code": "COMMAND_EXEC", "message": "HTTP 429 test message"}}
                blocked = platforms.normalize(source, "search", SEARCH, "opencli", error, exit_code=1)
                self.assertEqual((blocked["status"], blocked["error"]["code"]), ("blocked", "RATE_LIMITED"))
                self.assertNotIn("test message", str(blocked))

    def test_site_limits_are_a_separate_field_and_refusal_is_not_empty(self):
        checked = set()
        for source in platforms.SOURCES:
            module = platforms.adapter(source)
            if "search" not in module.ACTIONS:
                continue
            for step in module.routes("search", dict(module.DESCRIBE["example"]["search"])):
                if step["via"] != "host.websearch":
                    continue
                checked.add(source)
                self.assertTrue(step["domains"])
                self.assertNotIn("site:", step["query"])
                self.assertIn("domains", step["instruction"])
                refused = platforms.normalize(source, "search", SEARCH, "host.websearch", {"error": "TOOL_UNAVAILABLE"})
                self.assertEqual((refused["status"], refused["error"]["code"]), ("failed", "TOOL_UNAVAILABLE"))
                platforms.validate_result(refused)
        self.assertEqual(checked, {"reddit", "x", "bilibili", "youtube"})

    def test_external_tool_failure_is_structured(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired([], 1)):
            result = platforms.execute("taobao", "detail", PARAMS, "opencli")
            self.assertEqual(result["error"]["code"], "TIMEOUT")
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 77, b"not json")):
            result = platforms.execute("taobao", "detail", PARAMS, "opencli")
            self.assertEqual(result["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
