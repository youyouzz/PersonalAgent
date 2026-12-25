"""Offline replay of invented PanSou answers. No share link, channel or instance here is real."""

from copy import deepcopy
import io
import json
import os
import unittest
from unittest.mock import patch
import urllib.error

from core import platforms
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
        out, calls = self.search(answer(), answer())
        self.assertEqual((len(calls), out["status"], out["items"]), (2, "empty", []))
        out, calls = self.search(few, "TIMEOUT")
        self.assertEqual((len(calls), out["status"], len(out["items"])), (2, "ok", 1))

    def test_transient_errors_are_asked_once_and_refusals_never(self):
        out, calls = self.search("TOOL_ERROR", GOOD)
        self.assertEqual((len(calls), out["status"]), (2, "ok"))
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
        auth = {"error": "未授权：缺少认证令牌", "code": "AUTH_TOKEN_MISSING"}
        out = platforms.normalize("pansou", "search", {"query": Q}, "manual", auth)
        self.assertEqual((out["status"], out["error"]["code"]), ("blocked", "NEED_LOGIN"))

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
