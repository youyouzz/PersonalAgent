"""Offline replay of invented PanSou answers. No share link, channel or instance here is real."""

from copy import deepcopy
import io
import json
import os
import unittest
from unittest.mock import patch
import urllib.error

from core import errors, platforms
from core.receipts import checked_results
from sources.pansou import adapter, client

Q = "线性代数"


def answer(**groups):
    return {"code": 0, "message": "success",
            "data": {"total": sum(map(len, groups.values())), "merged_by_type": groups}}


def row(url, note="线性代数 教材", **extra):
    return {"url": url, "password": "", "note": note, "datetime": "2026-11-03T01:02:03Z",
            "source": "tg:example_channel", **extra}


QUARK = [row("https://pan.quark.cn/s/aaaa1111", "线性代数 第一册", images=["https://cdn.example.org/a.jpg"]),
         row("https://pan.quark.cn/s/bbbb2222?from=x#top", "线性代数 联系 @example_person", source="plugin:example"),
         row("https://pan.quark.cn/s/aaaa1111", "重复"), row("https://pan.quark.cn.example.org/s/cccc3333"),
         row("https://pan.quark.cn/s/dddd4444", ""), row("https://pan.quark.cn/s/eeee5555", datetime="0001-01-01T00:00:00Z",
                                                          source="tg:bad source")]
BAIDU = [row("https://pan.baidu.com/s/1example?pwd=ab12", "线性代数 百度")]
ALIYUN = [row("https://www.aliyundrive.com/s/Alias1", "线性代数 阿里", password="x9y8"),
          row("https://www.alipan.com/s/Alias1", "同一分享")]
GOOD = answer(quark=QUARK, baidu=BAIDU, aliyun=ALIYUN, magnet=[row("magnet:?xt=urn:btih:abcdef")])


class PanSouTest(unittest.TestCase):
    def run_read(self, action, *answers, **params):
        """Each answer is an API payload or an error code, consumed one request at a time."""
        calls = []

        def fake(url, body=None):
            calls.append((url, body))
            reply = answers[min(len(calls), len(answers)) - 1]
            return (None, reply) if isinstance(reply, str) else (deepcopy(reply), None)
        with patch.object(client, "_call", side_effect=fake), patch.object(client, "RETRY_AFTER", 0), \
                patch.object(client, "PAUSE", 0), patch.dict(os.environ, {client.ENV: "https://pansou.example.org/"}):
            out = platforms.execute("pansou", action, params, adapter.VIA)
        return platforms.validate_result(out), calls

    def search(self, *answers, **params):
        return self.run_read("search", *answers, **{"query": Q, **params})

    def search_http(self, *replies):
        with patch.object(client.urllib.request, "urlopen", side_effect=replies) as read, \
                patch.object(client, "RETRY_AFTER", 0), patch.object(client, "PAUSE", 0), \
                patch.dict(os.environ, {client.ENV: "https://pansou.example.org"}):
            out = platforms.execute("pansou", "search", {"query": Q}, adapter.VIA)
        self.assertEqual(read.call_count, len(replies))
        self.assertEqual(len(out["attempts"]), len(replies))
        return platforms.validate_result(out)

    def test_links_are_cleaned_deduplicated_and_taken_in_turn(self):
        out, calls = self.search(GOOD)
        self.assertEqual(len(calls), 1)
        self.assertIn("cloud_types=quark%2Cbaidu%2Caliyun", calls[0][0])
        self.assertTrue(calls[0][0].startswith("https://pansou.example.org/api/search?kw="))
        self.assertEqual([(i["disk"], i["url"]) for i in out["items"]], [
            ("quark", "https://pan.quark.cn/s/aaaa1111"), ("baidu", "https://pan.baidu.com/s/1example"),
            ("aliyun", "https://www.alipan.com/s/Alias1"), ("quark", "https://pan.quark.cn/s/bbbb2222"),
            ("quark", "https://pan.quark.cn/s/eeee5555")])
        first, baidu, aliyun, masked, undated = out["items"]
        self.assertEqual(first, {"key": "quark:aaaa1111", "url": "https://pan.quark.cn/s/aaaa1111", "disk": "quark",
                                 "title": "线性代数 第一册", "scope": "summary", "date": "2026-11-03",
                                 "found_in": "tg:example_channel"})
        self.assertEqual((baidu["code"], aliyun["code"]), ("ab12", "x9y8"))
        self.assertEqual((masked["title"], masked["found_in"]), ("线性代数 联系 ＊", "plugin:example"))
        self.assertFalse({"date", "found_in"} & undated.keys())
        self.assertEqual(out["collected"], {"by_disk": {"quark": 3, "baidu": 1, "aliyun": 1}, "dropped": 2})
        self.assertEqual((out["status"], out["missing"], out["coverage"]["stop_reason"]), ("ok", [], "unknown"))
        self.assertNotIn("example.org/a.jpg", json.dumps(out))

    def test_limit_and_one_drive(self):
        out, _ = self.search(GOOD, limit=2)
        self.assertEqual((len(out["items"]), out["status"], out["missing"]), (2, "partial", ["search"]))
        self.assertEqual(out["coverage"]["stop_reason"], "user_limit")
        out, calls = self.search(GOOD, disk="quark")
        self.assertIn("cloud_types=quark&", calls[0][0] + "&")
        self.assertEqual({i["disk"] for i in out["items"]}, {"quark"})
        self.assertEqual(out["input"], {"query": Q, "disk": "quark", "limit": adapter.DEFAULT_LIMIT})

    def test_few_links_are_asked_once_more_and_kept_together(self):
        few = answer(quark=[QUARK[0]])
        more = answer(quark=[QUARK[0], QUARK[1]], baidu=BAIDU)
        out, calls = self.search(few, more)
        self.assertEqual((len(calls), len(out["items"])), (2, 3))
        self.assertEqual([a["result"] for a in out["attempts"]], ["ok", "ok"])
        out, _ = self.search(few, more, limit=2)
        self.assertEqual([r["disk"] for r in out["items"]], ["quark", "baidu"])
        self.assertEqual(out["coverage"]["stop_reason"], "user_limit")
        out, calls = self.search(answer(), answer())
        self.assertEqual((len(calls), out["status"], out["items"]), (2, "empty", []))
        self.assertEqual([a["result"] for a in out["attempts"]], ["empty", "empty"])

    def test_failed_followup_preserves_results_and_stops_on_a_refusal(self):
        few = answer(quark=[QUARK[0]])
        auth = {"error": "未授权", "code": "AUTH_TOKEN_INVALID"}
        for reply, code, status in (("TIMEOUT", "TIMEOUT", "failed"), (None, "TOOL_ERROR", "failed"),
                                    ([], "TOOL_ERROR", "failed"), ({"code": 0}, "TOOL_ERROR", "failed"),
                                    ("RATE_LIMITED", "RATE_LIMITED", "blocked"), (auth, "NEED_LOGIN", "blocked"),
                                    ({"code": 429, "error": "TIMEOUT"}, "RATE_LIMITED", "blocked"),
                                    ({"code": "AUTH_TOKEN_MISSING", "error": {"code": "BAD_INPUT"}},
                                     "NEED_LOGIN", "blocked")):
            with self.subTest(reply=reply):
                out, calls = self.search(few, reply, limit=1)
                self.assertEqual((len(calls), out["status"], len(out["items"])), (2, "partial", 1))
                self.assertEqual(out["attempts"], [{"via": adapter.VIA, "result": "ok"},
                                                   {"via": adapter.VIA, "result": status, "code": code}])
                self.assertEqual(out["missing"], ["search"])
                self.assertEqual(out["error"], {"code": code})
                self.assertEqual(out["coverage"], {"returned": 1, "limit": 1, "stop_reason": "unknown"})
                if status == "blocked":
                    adapters = {"pansou": (platforms.validate_result, platforms.BLOCK)}
                    with self.assertRaises(ValueError):
                        list(checked_results([out, out], adapters))
                out, _ = self.search(answer(), reply)
                self.assertEqual((out["status"], out["error"], out["coverage"]["stop_reason"]),
                                 (status, {"code": code}, status))

    def test_empty_followup_keeps_first_outcome(self):
        out, _ = self.search(answer(quark=[QUARK[0]]), answer())
        self.assertEqual(out["status"], "ok")
        with self.assertRaises(ValueError):
            platforms.validate_result(dict(out, status="partial", missing=["search"]))

    def test_search_counts_must_be_possible_for_each_read(self):
        one, two = answer(quark=QUARK[:1]), answer(quark=QUARK[:2])
        for first, second, limit, index, result in (
                (one, "RATE_LIMITED", 20, 0, "partial"),
                (two, "RATE_LIMITED", 1, 0, "ok"),
                (one, one, 1, 1, "partial"),
                (one, answer(quark=QUARK[:2] + QUARK[-1:]), 1, 1, "ok"),
                (answer(), two, 1, 1, "ok")):
            with self.subTest(first=first, second=second, limit=limit, index=index):
                out, _ = self.search(first, second, limit=limit)
                out["attempts"][index]["result"] = result
                with self.assertRaises(ValueError):
                    platforms.validate_result(out)
        out, _ = self.search(one, answer(quark=QUARK[1:2]), limit=1)
        self.assertEqual(out["status"], "partial")  # Two complete, distinct reads can exceed the limit.
        out["collected"]["by_disk"]["quark"] = 3
        with self.assertRaises(ValueError):
            platforms.validate_result(out)

    def test_search_counts_must_match_the_returned_drive_prefix(self):
        two, three = answer(quark=QUARK[:2]), answer(quark=QUARK[:2] + QUARK[-1:])
        for page, params, counts in ((two, {}, {"baidu": 2}),
                                     (three, {"limit": 2}, {"quark": 2, "baidu": 1}),
                                     (two, {"disk": "quark", "limit": 1}, {"quark": 1, "baidu": 1})):
            with self.subTest(params=params, counts=counts):
                out, _ = self.search(page, answer(), **params)
                out["collected"]["by_disk"] = counts
                with self.assertRaises(ValueError):
                    platforms.validate_result(out)
        out, _ = self.search(GOOD, limit=2)
        out["items"].reverse()
        with self.assertRaises(ValueError):
            platforms.validate_result(out)

    def test_followup_threshold_only_constrains_the_first_response(self):
        first = answer(quark=QUARK[:2])
        out, _ = self.search(first, "RATE_LIMITED", limit=1)
        out["collected"]["dropped"] = client.FEW - 2
        with self.assertRaises(ValueError):
            platforms.validate_result(out)
        # Duplicates and discarded links may all come from the second response.
        second = answer(quark=QUARK[:2] + [{}] * client.FEW)
        out, _ = self.search(first, second, limit=1)
        self.assertEqual(out["collected"], {"by_disk": {"quark": 2}, "dropped": client.FEW})

    def test_empty_and_failed_searches_have_different_missing_fields(self):
        for response, missing in ((answer(), ["search"]), ("RATE_LIMITED", [])):
            out, _ = self.search(response)
            with self.assertRaises(ValueError):
                platforms.validate_result(dict(out, missing=missing))

    def test_application_refusals_do_not_trigger_a_followup(self):
        for reply, code in (({"code": "AUTH_TOKEN_MISSING", "error": "请登录"}, "NEED_LOGIN"),
                            ({"code": "AUTH_TOKEN_INVALID"}, "NEED_LOGIN"),
                            ({"code": "RATE_LIMITED", "error": "slow down"}, "RATE_LIMITED"),
                            ({"code": 429, "message": "slow down"}, "RATE_LIMITED"),
                            (dict(answer(), error={"code": "ACCESS_RESTRICTED"}), "ACCESS_RESTRICTED")):
            with self.subTest(reply=reply):
                out, calls = self.search(reply, GOOD)
                self.assertEqual((len(calls), out["status"], out["error"]), (1, "blocked", {"code": code}))

    def test_success_messages_are_not_error_diagnostics(self):
        message = "测试验证通过，无需验证码"
        for field in ("code", "Code"):
            for value in (0, "0", 200, "200"):
                with self.subTest(field=field, value=value):
                    result = {field: value, "message": message, "hint": "限流与额度不足提示说明"}
                    self.assertIsNone(errors.error_code(adapter, result, 0, adapter.VIA))
        good = dict(GOOD, message=message)
        out, calls = self.search(good)
        self.assertEqual((len(calls), out["status"], out["error"]), (1, "ok", None))
        self.assertNotIn(message, str(out))
        # A real diagnostic takes precedence even when the outer status suggests success.
        self.assertEqual(errors.refusal(dict(good, error={"code": 429}), client.ERROR_CODES), "RATE_LIMITED")

    def test_malformed_groups_are_neither_success_nor_explicitly_empty(self):
        for payload in ({}, {"total": 3}, {"total": 3, "merged_by_type": {}},
                        {"total": 3, "merged_by_type": {"quark": []}}, {"total": False},
                        {"total": 0, "merged_by_type": []}, {"total": 0, "merged_by_type": {"quark": QUARK}}):
            with self.subTest(payload=payload):
                out, calls = self.search({"code": 0, "data": payload}, GOOD)
                self.assertEqual((len(calls), out["status"]), (1, "failed"))
        out, _ = self.search({"code": 0, "data": {"total": 0}}, answer())
        self.assertEqual(out["status"], "empty")
        out, _ = self.search(answer(quark=[QUARK[3]]), answer())
        self.assertEqual((out["status"], out["error"]), ("failed", {"code": "NO_CONTENT"}))

    def test_non_json_response_is_not_retried(self):
        with patch.object(client.urllib.request, "urlopen", return_value=io.BytesIO(b"<html>")) as read, \
                patch.dict(os.environ, {client.ENV: "https://pansou.example.org/"}):
            out = platforms.execute("pansou", "search", {"query": Q}, adapter.VIA)
        read.assert_called_once()
        self.assertEqual(out["status"], "failed")

    def test_transient_errors_are_asked_once_and_refusals_never(self):
        out, calls = self.search("TOOL_ERROR", GOOD)
        self.assertEqual((len(calls), out["status"]), (2, "ok"))
        self.assertEqual([a["result"] for a in out["attempts"]], ["failed", "ok"])
        out, calls = self.search("TOOL_UNAVAILABLE", "TOOL_ERROR")
        self.assertEqual((len(calls), out["error"]["code"]), (2, "TOOL_ERROR"))
        for code in ("RATE_LIMITED", "NEED_LOGIN", "ACCESS_RESTRICTED"):
            out, calls = self.search(code, GOOD)
            self.assertEqual((len(calls), out["status"], out["error"]["code"]), (1, "blocked", code))
        out, _ = self.search({"code": 400, "message": "bad"})
        self.assertEqual(out["error"]["code"], "TOOL_ERROR")
        out, _ = self.search(answer(quark=[QUARK[3], QUARK[4]] * 3))
        self.assertEqual((out["status"], out["error"]["code"]), ("failed", "NO_CONTENT"))

    def test_http_answers_map_to_error_codes(self):
        def refuse(status):
            def open_(request, timeout):
                raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(b"x"))
            return open_
        for status, code in ((401, "NEED_LOGIN"), (403, "ACCESS_RESTRICTED"), (429, "RATE_LIMITED"), (502, "TOOL_ERROR")):
            with patch.object(client.urllib.request, "urlopen", refuse(status)):
                self.assertEqual(client._call("https://pansou.example.org/api/health"), (None, code))
        for status in (400, 404, 407, 501):
            with patch.object(client.urllib.request, "urlopen", side_effect=refuse(status)) as read, \
                    patch.object(client, "PAUSE", 0), patch.dict(os.environ, {client.ENV: "https://pansou.example.org"}):
                out = platforms.execute("pansou", "search", {"query": Q}, adapter.VIA)
            read.assert_called_once()
            self.assertEqual(out["status"], "blocked" if status == 407 else "failed")
        auth = {"error": "未授权：缺少认证令牌", "code": "AUTH_TOKEN_MISSING"}
        out = platforms.normalize("pansou", "search", {"query": Q}, "manual", auth)
        self.assertEqual((out["status"], out["error"]["code"]), ("blocked", "NEED_LOGIN"))

    def test_proxy_tunnel_refusal_is_not_retried(self):
        for status, code in ((407, "ACCESS_RESTRICTED"), (403, "ACCESS_RESTRICTED"), (429, "RATE_LIMITED")):
            with self.subTest(status=status):
                reason = OSError(f"Tunnel connection failed: {status} Proxy Authentication Required")
                out = self.search_http(urllib.error.URLError(reason))
                self.assertEqual((out["status"], out["error"]), ("blocked", {"code": code}))
        out = self.search_http(urllib.error.URLError(OSError("connection dropped")),
                               io.BytesIO(json.dumps(GOOD).encode()))
        self.assertEqual([a["result"] for a in out["attempts"]], ["failed", "ok"])

    def test_http_error_bodies_can_only_prove_a_refusal(self):
        def failure(status, body):
            return urllib.error.HTTPError("https://pansou.example.org", status, "x", {},
                                          io.BytesIO(json.dumps(body).encode()))

        auth = {"code": "AUTH_TOKEN_MISSING", "error": {"code": "BAD_INPUT", "message": "private"}}
        for status, data, code in ((503, auth, "NEED_LOGIN"), (400, auth, "NEED_LOGIN"),
                                   (503, {"message": "请先登录"}, "NEED_LOGIN"),
                                   (503, {"message": "Login required"}, "NEED_LOGIN"),
                                   (503, {"message": "Access denied"}, "ACCESS_RESTRICTED"),
                                   (502, {"error": {"code": 429}}, "RATE_LIMITED"),
                                   (503, {"error": {"hint": "captcha"}}, "CAPTCHA"),
                                   (503, {"message": "请完成验证码验证"}, "CAPTCHA"),
                                   (503, {"code": 500, "message": "额度不足"}, "QUOTA_EXCEEDED"),
                                   (503, {"message": "请求过于频繁，请稍后再试"}, "RATE_LIMITED"),
                                   (503, {"hint": "quota exceeded"}, "QUOTA_EXCEEDED"),
                                   (503, {"message": "Too many requests"}, "RATE_LIMITED"),
                                   (503, {"code": 500, "message": "请完成验证码验证"}, "CAPTCHA"),
                                   (503, {"code": 500, "error": "请完成验证码验证"}, "CAPTCHA"),
                                   (429, GOOD, "RATE_LIMITED")):
            with self.subTest(status=status, code=code):
                error = failure(status, data)
                out = self.search_http(error)
                self.assertTrue(error.closed)
                self.assertEqual((out["status"], out["error"], out["items"]), ("blocked", {"code": code}, []))
                self.assertNotIn("private", str(out))
        out = self.search_http(failure(400, GOOD))
        self.assertEqual((out["status"], out["items"]), ("failed", []))
        out = self.search_http(failure(503, GOOD), failure(503, auth))
        self.assertEqual([a["result"] for a in out["attempts"]], ["failed", "blocked"])
        # A transient failure may carry page text or result snippets as well as diagnostics.
        page = {"message": "暂时不可用", "data": {"message": "请输入验证码"},
                "results": [{"note": "限流和额度不足"}], "html": "captcha"}
        out = self.search_http(failure(503, page), io.BytesIO(json.dumps(GOOD).encode()))
        self.assertEqual([a["result"] for a in out["attempts"]], ["failed", "ok"])

    def test_short_plain_text_http_refusals_stop_without_echoing_diagnostics(self):
        for message, code in (("请先登录", "NEED_LOGIN"), ("Login required", "NEED_LOGIN"),
                              ("Access denied", "ACCESS_RESTRICTED"), ("Too many requests", "RATE_LIMITED"),
                              ('{"code":"AUTH_TOKEN_MISSING"}', "NEED_LOGIN")):
            with self.subTest(message=message):
                headers = {"Content-Type": "Text/Plain; charset=utf-8"}
                error = urllib.error.HTTPError("https://pansou.example.org", 503, "x", headers,
                                               io.BytesIO((message + "\n").encode()))
                out = self.search_http(error)
                self.assertEqual((out["status"], out["error"]), ("blocked", {"code": code}))
                self.assertNotIn(message, str(out))

    def test_plain_text_detection_is_limited_to_short_http_error_diagnostics(self):
        for media, body in (("text/plain", "service unavailable"), ("text/html", "Login required"),
                            ("text/plain", "<p>Access denied</p>"), ("", "请先登录"),
                            ("text/plain", '文档摘录\nLogin required'),
                            ("text/plain", '{"results":[{"note":"Login required"}]}'),
                            ("text/plain", "Login required" + "x" * client.MAX_DIAGNOSTIC_BYTES)):
            with self.subTest(media=media, body=body[:20]):
                headers = {"Content-Type": media} if media else {}
                error = urllib.error.HTTPError("https://pansou.example.org", 503, "x", headers,
                                               io.BytesIO(body.encode()))
                success = io.BytesIO(json.dumps(dict(GOOD, message="Login required")).encode())
                success.headers = {"Content-Type": "text/plain"}
                out = self.search_http(error, success)
                self.assertEqual([a["result"] for a in out["attempts"]], ["failed", "ok"])
                self.assertNotIn("Login required", str(out))

    def test_followup_http_failures_preserve_the_first_response(self):
        error = urllib.error.HTTPError("https://pansou.example.org", 503, "x", {},
                                       io.BytesIO(b'{"code":"AUTH_TOKEN_INVALID"}'))
        for failure, code in ((error, "NEED_LOGIN"), (ValueError("invalid redirect"), "TOOL_ERROR")):
            with self.subTest(code=code):
                first = io.BytesIO(json.dumps(answer(quark=[QUARK[0]])).encode())
                out = self.search_http(first, failure)
                self.assertEqual((out["status"], out["error"], out["missing"]), ("partial", {"code": code}, ["search"]))
                self.assertEqual([item["key"] for item in out["items"]], ["quark:aaaa1111"])

    def test_instance_setting(self):
        for value, base in (("https://pansou.example.org/", "https://pansou.example.org"),
                            ("http://127.0.0.1:8888", "http://127.0.0.1:8888"), ("http://192.168.1.20:8888/", "http://192.168.1.20:8888"),
                            ("http://nas.local", "http://nas.local"), ("http://100.101.102.103", "http://100.101.102.103"),
                            ("http://pansou.example.org", None), ("ftp://127.0.0.1", None),
                            ("https://user:pass@pansou.example.org", None), ("https://pansou.example.org/?x=1", None),
                            ("https://pansou.example.org:99999", None), ("", None)):
            with patch.dict(os.environ, {client.ENV: value}):
                self.assertEqual(client.base_url(), base, value)
        with patch.dict(os.environ, {client.ENV: "http://pansou.example.org"}):
            self.assertFalse(client.Instance.available())
            out = platforms.execute("pansou", "search", {"query": Q}, adapter.VIA)
            self.assertEqual(out["error"]["code"], "TOOL_UNAVAILABLE")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(client.base_url(), client.PUBLIC)

    def test_check_one_link(self):
        reply = {"results": [{"disk_type": "baidu", "url": "https://pan.baidu.com/s/1example", "state": "ok",
                              "checked_at": 1798185081726, "summary": "链接有效"}]}
        out, calls = self.run_read("check", reply, target="https://pan.baidu.com/s/1example?pwd=ab12")
        self.assertEqual(json.loads(calls[0][1]), {"items": [
            {"disk_type": "baidu", "url": "https://pan.baidu.com/s/1example", "password": "ab12"}]})
        self.assertTrue(calls[0][0].endswith("/api/check/links"))
        self.assertEqual(out["input"], {"target": "https://pan.baidu.com/s/1example", "code": "ab12"})
        self.assertEqual(out["items"], [{"key": "baidu:1example", "url": "https://pan.baidu.com/s/1example", "disk": "baidu",
                                         "scope": "status", "state": "ok", "checked_at": "2026-12-25T07:51:21+00:00"}])
        self.assertEqual(out["status"], "ok")
        for state, status in (("bad", "ok"), ("locked", "ok"), ("uncertain", "partial"), ("unsupported", "partial")):
            changed = deepcopy(reply)
            changed["results"][0].update(state=state)
            out, _ = self.run_read("check", changed, target="https://pan.baidu.com/s/1example", code="zz99")
            self.assertEqual((out["status"], out["items"][0]["state"]), (status, state))
            self.assertEqual(out["missing"], ["check"] if status == "partial" else [])
        for broken in ({"results": []}, {"results": [dict(reply["results"][0], state="maybe")]},
                       {"results": [dict(reply["results"][0], url="https://pan.baidu.com/s/1other")]}):
            out, _ = self.run_read("check", broken, target="https://pan.baidu.com/s/1example")
            self.assertEqual(out["error"]["code"], "TOOL_ERROR")
        out, calls = self.run_read("check", "TOOL_ERROR", reply, target="https://pan.baidu.com/s/1example")
        self.assertEqual((len(calls), out["status"]), (2, "ok"))
        self.assertEqual([a["result"] for a in out["attempts"]], ["failed", "ok"])
        for params in ({"target": "https://mypikpak.com/s/abcd1234"}, {"target": "https://pan.baidu.com/s/1example", "code": "a b"},
                       {"target": "https://pan.baidu.com/s/1example", "limit": 1}, {"target": "https://example.org/s/abcd"}):
            with self.assertRaises(ValueError):
                adapter.routes("check", params)

    def test_share_links(self):
        cases = {
            "https://cloud.189.cn/t/AbCd1234（访问码：x1y2）": ("tianyi:AbCd1234", "https://cloud.189.cn/t/AbCd1234", "x1y2"),
            "https://cloud.189.cn/t/AbCd1234%EF%BC%88%E8%AE%BF%E9%97%AE%E7%A0%81%EF%BC%9Ax1y2%EF%BC%89":
                ("tianyi:AbCd1234", "https://cloud.189.cn/t/AbCd1234", "x1y2"),
            "https://cloud.189.cn/web/share?code=AbCd1234": ("tianyi:AbCd1234", "https://cloud.189.cn/t/AbCd1234", None),
            "https://yun.139.com/shareweb/#/w/i/2abcDEF": ("mobile:2abcDEF", "https://yun.139.com/shareweb/#/w/i/2abcDEF", None),
            "https://caiyun.139.com/m/i?2abcDEF": ("mobile:2abcDEF", "https://caiyun.139.com/m/i?2abcDEF", None),
            "https://www.123684.com/s/ab-cd_12": ("123:ab-cd_12", "https://www.123684.com/s/ab-cd_12", None),
            "https://115cdn.com/s/swabc12?password=p4ss#": ("115:swabc12", "https://115cdn.com/s/swabc12", "p4ss"),
            "http://PAN.XUNLEI.COM/s/VOabc123?pwd=7vd5#": ("xunlei:VOabc123", "https://pan.xunlei.com/s/VOabc123", "7vd5"),
        }
        for url, (key, canonical, code) in cases.items():
            ref = adapter.resolve(url)
            self.assertEqual((ref["key"], ref["url"], ref["code"]), (key, canonical, code), url)
            self.assertEqual(adapter.resolve(canonical)["key"], key)
        for url in ("https://pan.quark.cn.example.org/s/abcd1234", "https://user@pan.quark.cn/s/abcd1234",
                    "https://pan.quark.cn/s/ab", "https://pan.quark.cn/list/abcd1234", "magnet:?xt=urn:btih:abc",
                    "ed2k://|file|x|1|ABC|/", "https://example.org/s/abcd1234", None, "https://pan.quark.cn/s/abc d1234"):
            with self.assertRaises(ValueError, msg=url):
                adapter.resolve(url)

    def test_receipts_are_checked(self):
        good, _ = self.search(GOOD)
        for change in (lambda r: r["items"][0].update(url="https://pan.quark.cn/s/zzzz9999"),
                       lambda r: r["items"][0].update(title="联系 @example_person"),
                       lambda r: r["items"][0].update(images=["x"]), lambda r: r["items"].append(r["items"][0]),
                       lambda r: r["items"][0].update(disk="baidu"), lambda r: r["items"][0].update(code="a b"),
                       lambda r: r["items"][0].update(found_in="https://t.me/x"),
                       lambda r: r["input"].update(disk="baidu"),
                       lambda r: r["collected"].update(by_disk={"magnet": 1}),
                       lambda r: r["collected"].update(instance="x"), lambda r: r.update(missing=["read"])):
            bad = deepcopy(good)
            change(bad)
            with self.assertRaises(ValueError):
                platforms.validate_result(bad)
        reply = {"results": [{"url": "https://pan.quark.cn/s/aaaa1111", "state": "uncertain"}]}
        check, _ = self.run_read("check", reply, target="https://pan.quark.cn/s/aaaa1111")
        for change in (lambda r: r.update(missing=[], status="ok", attempts=[{"via": adapter.VIA, "result": "ok"}]),
                       lambda r: r["items"][0].update(url="https://pan.quark.cn/s/bbbb2222", key="quark:bbbb2222"),
                       lambda r: r["items"][0].update(summary="链接有效"), lambda r: r["items"].append(r["items"][0])):
            bad = deepcopy(check)
            change(bad)
            with self.assertRaises(ValueError):
                platforms.validate_result(bad)

    def test_pasted_api_answer(self):
        out = platforms.normalize("pansou", "search", {"query": Q, "limit": 1}, "manual", GOOD)
        self.assertEqual(len(platforms.validate_result(out)["items"]), 1)
        out = platforms.normalize("pansou", "search", {"query": Q}, "manual", {"empty": True})
        self.assertEqual(platforms.validate_result(out)["status"], "empty")


if __name__ == "__main__":
    unittest.main()
