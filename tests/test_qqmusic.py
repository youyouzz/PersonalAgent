"""QQ Music integration tests use fabricated data with no network or browser access."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from core import platforms as p
from core.receipts import checked_results
from sources.qqmusic import adapter as qq, api
from sources.qqmusic.links import playlist_id

TARGET = {"target": "100000001"}
SONG = {"songMid": "S01", "songName": "雨后", "singerName": "甲", "playUrl": "PRIVATE"}
NEXT = dict(SONG, songMid="S02", songName="云端")


def page(rows, more=False, total=2):
    return {"dissId": 100000001, "totalNum": total, "hasMore": more, "trackList": rows}


def pages(*parts):
    return {"pages": [{"page": n, "data": part} for n, part in enumerate(parts)]}


def observe(action, data, via=qq.API, **params):
    receipt = p.normalize("qqmusic", action, params, via, data)
    return p.validate_result(receipt)


class QQMusicTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"QQMUSIC_API_KEY": "qmk-FAKE-test"})
        env.start()
        self.addCleanup(env.stop)
        self.http = patch.object(api.http.client, "HTTPSConnection").start()
        self.addCleanup(patch.stopall)
        patch.object(api, "DELAY", 0).start()

    def test_opted_in_keychain_only_read_for_an_explicit_action(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp}), \
                patch.object(api.sys, "platform", "darwin"), patch.object(api.subprocess, "run") as lookup:
            del os.environ["QQMUSIC_API_KEY"]
            self.assertFalse(api.available())
            self.assertFalse(api._credential())
            marker = Path(tmp) / ".config/personal-agent/qqmusic-keychain"
            marker.parent.mkdir(parents=True)
            marker.touch()
            self.assertTrue(p.doctor("qqmusic")["installed"][qq.API])
            self.assertTrue(p.plan("qqmusic", "playlist", TARGET, [qq.API], local=True)["steps"])
            lookup.assert_not_called()
            lookup.return_value = subprocess.CompletedProcess([], 0, b"qmk-keychain-test\n")
            with patch.object(api, "_request", side_effect=[page([SONG], True), page([NEXT])]) as call:
                result = p.execute("qqmusic", "playlist", TARGET, qq.API)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(lookup.call_args.args[0][0], "/usr/bin/security")
            self.assertEqual(call.call_count, 2)
            self.assertEqual(call.call_args.args[-1], "qmk-keychain-test")
            self.assertNotIn("qmk-", str(result))
            self.assertNotIn("qmk-", str(lookup.call_args))
            os.environ["QQMUSIC_API_KEY"] = "qmk-override"
            self.assertEqual(api._credential(), "qmk-override")
            os.environ["QQMUSIC_API_KEY"] = ""
            self.assertFalse(api.available())
            self.assertFalse(api._credential())
            lookup.assert_called_once()

    def test_keychain_locked_or_missing_never_sends_a_request(self):
        with patch.dict(os.environ), patch.object(api, "available", return_value=True), \
                patch.object(api.subprocess, "run") as lookup:
            del os.environ["QQMUSIC_API_KEY"]
            lookup.side_effect = [subprocess.CompletedProcess([], 44, b"PRIVATE"),
                                  subprocess.TimeoutExpired("security", 10), OSError("PRIVATE")]
            for _ in range(3):
                result = p.execute("qqmusic", "daily", {}, qq.API)
                self.assertEqual(result["error"]["code"], "TOOL_UNAVAILABLE")
                self.assertNotIn("PRIVATE", str(result))
            self.http.assert_not_called()

    def test_read_whitelist_and_preflight(self):
        for action in ("create", "like", "write", "login", "download", "play"):
            with self.assertRaises(ValueError):
                p.execute("qqmusic", action, {}, qq.API)
        with patch.dict(os.environ, {"QQMUSIC_API_KEY": ""}):
            plan = p.plan("qqmusic", "playlist", TARGET, [qq.API, "manual"], local=True)
            self.assertEqual([s["via"] for s in plan["steps"]], ["manual"])
            self.assertFalse(plan["access_checked"])
            self.assertEqual(p.execute("qqmusic", "daily", {}, qq.API)["error"]["code"], "TOOL_UNAVAILABLE")
        for action, params in (("report", {"period": "year"}), ("playlist", {"target": "0"}),
                               ("search", {"query": "qmk-test"}), ("daily", {"period": "day"}),
                               ("daily", {"limit": True}), ("search", {"query": "歌", "kind": "unknown"})):
            with self.assertRaises(ValueError):
                p.execute("qqmusic", action, params, qq.API)
        with self.assertRaises(ValueError):
            p.execute("qqmusic", "playlist", {"target": "manual"}, qq.API)
        self.http.assert_not_called()

    def test_canonical_urls_and_rejected_targets(self):
        for value in ("100000001", "https://i2.y.qq.com/a/playlist/100000001?x=PRIVATE",
                      "https://y.qq.com/n/ryqq_v2/playlist/100000001",
                      "https://y.qq.com/n/yqq/playlist/100000001.html",
                      "https://y.qq.com/n/m/detail/taoge/index.html?id=100000001&token=PRIVATE"):
            self.assertEqual(playlist_id(value), "100000001")
            self.assertNotIn("PRIVATE", str(qq.routes("playlist", {"target": value})))
        for value in ("-1", "9"*25, "https://y.qq.com.evil.com/a/playlist/1",
                      "https://user@y.qq.com/a/playlist/1", "https://y.qq.com:123/a/playlist/1",
                      "https://y.qq.com/a/song/1", "https://y.qq.com/w/taoge.html?id=1&id=2",
                      "http://y.qq.com/a/playlist/1", "https://y.qq.com/#/playlist/1"):
            with self.assertRaises(ValueError):
                playlist_id(value)
        with self.assertRaises(ValueError):
            observe("playlist", pages(page([SONG], total=1)), target="222")
        self.http.assert_not_called()

    def test_protocol_no_redirects_secrets_or_raw_responses(self):
        conn = self.http.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"songlist": [dict(SONG, songH5Url="https://evil.example/PRIVATE")],
                                                "traceId": "PRIVATE", "account": "PRIVATE"}).encode()
        result = p.execute("qqmusic", "daily", {}, qq.API)
        p.validate_result(result)
        self.http.assert_called_once_with("a.y.qq.com", timeout=12)
        args, kw = conn.request.call_args
        self.assertEqual(args, ("POST", "/discover/daily-mix"))
        self.assertEqual(kw["headers"]["Authorization"], "Bearer qmk-FAKE-test")
        self.assertEqual(json.loads(kw["body"]), {"params": {}, "comm": {"skill_version": api.VERSION}})
        self.assertEqual(result["items"][0]["url"], "https://i2.y.qq.com/a/song/S01")
        self.assertNotIn("PRIVATE", str(result))
        self.assertNotIn("qmk-", str(result))
        for status, expected in [(301, "TOOL_ERROR"), (401, "NEED_LOGIN"), (403, "ACCESS_RESTRICTED"),
                                 (429, "RATE_LIMITED"), (504, "TIMEOUT")]:
            response.status = status
            conn.request.reset_mock()
            result = p.execute("qqmusic", "daily", {}, qq.API)
            self.assertEqual(result["error"]["code"], expected)
            conn.request.assert_called_once()
        conn.request.side_effect = TimeoutError("PRIVATE")
        result = p.execute("qqmusic", "daily", {}, qq.API)
        self.assertEqual(result["error"], {"code": "TIMEOUT"})
        self.assertNotIn("PRIVATE", str(result))

    def test_collect_pages_start_at_zero_and_verify_total(self):
        with patch.object(api, "_request", side_effect=[page([SONG], True), page([NEXT])]) as request:
            r = p.execute("qqmusic", "playlist", TARGET, qq.API)
            self.assertEqual([call.args[1] for call in request.call_args_list],
                             [{"dissId": 100000001, "page": 0}, {"dissId": 100000001, "page": 1}])
        self.assertEqual(p.validate_result(r)["coverage"]["stop_reason"], "end_of_list")
        for bad in ({"total": 9}, {"returned_raw": 0}, {"has_more": True}, {"interruption": "FAKE"},
                    {"playlist_id": "222"}):
            copy = deepcopy(r)
            copy["page_info"].update(bad)
            with self.assertRaises(ValueError):
                p.validate_result(copy)
        inconsistent = pages(page([SONG], True, 3), page([NEXT], False, 3))
        partial = observe("playlist", inconsistent, **TARGET)
        self.assertIn("total_mismatch", partial["missing"])
        self.assertEqual(partial["coverage"]["stop_reason"], "unknown")
        self.assertEqual(partial["page_info"]["total"], 3)

    def test_first_page_gap_truncation_and_duplicate(self):
        raw = page([SONG, NEXT])
        wrong = pages(raw)
        wrong["pages"][0]["page"] = 1
        for data in [wrong, raw, pages(page([SONG, SONG])), pages(page([SONG, {}])),
                     pages(page([SONG], True), page([NEXT], False, 3))]:
            result = observe("playlist", data, **TARGET)
            self.assertEqual(result["status"], "partial")
            self.assertNotEqual(result["coverage"]["stop_reason"], "end_of_list")
        limited = observe("playlist", pages(raw), limit=1, **TARGET)
        self.assertEqual(limited["coverage"], {"returned": 1, "limit": 1, "stop_reason": "user_limit"})
        with patch.object(api, "_request", return_value=page([SONG], True)) as request:
            result = p.execute("qqmusic", "playlist", TARGET, qq.API)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(p.validate_result(result)["page_info"]["interruption"], "TOOL_ERROR")

    def test_block_after_successful_page_stops_later_queries(self):
        with patch.object(api, "_request", side_effect=[page([SONG], True), {"ret": 2, "msg": "限流 PRIVATE"}]):
            r = p.execute("qqmusic", "playlist", TARGET, qq.API)
        self.assertEqual(len(r["items"]), 1)
        self.assertEqual(r["page_info"]["interruption"], "RATE_LIMITED")
        self.assertNotIn("PRIVATE", str(r))
        later = observe("daily", {"songlist": [NEXT]})
        with self.assertRaises(ValueError):
            list(checked_results([r, later], {"qqmusic": (p.validate_result, p.BLOCK)}))

    def test_explicit_empty_and_errors(self):
        result = observe("playlist", pages(page([], False, 0)), **TARGET)
        self.assertEqual(result["status"], "empty")
        self.assertEqual(observe("playlist", pages(page([], True, 10)), **TARGET)["status"], "failed")
        self.assertEqual(observe("playlist", [], "manual", target="manual")["status"], "failed")
        self.assertEqual(observe("search", pages({"songs": [], "hasMore": False}), query="雨")["status"], "empty")
        for error, code in [("API key invalid", "NEED_LOGIN"), ("验证码", "CAPTCHA"),
                            ("权限", "ACCESS_RESTRICTED"), ("unknown", "TOOL_ERROR")]:
            r = observe("daily", {"ret": 0, "sub_ret": 9, "msg": error + " PRIVATE", "songlist": [SONG]})
            self.assertEqual(r["error"], {"code": code})
            self.assertNotIn("PRIVATE", str(r))
            self.assertFalse(r["items"])

    def test_search_kinds_and_ai_playlists(self):
        for kind, row in [("song", SONG), ("singer", {"singerName": "甲", "singerMid": "A"}),
                          ("album", {"albumName": "乙", "singerName": "甲", "albumMid": "B"}),
                          ("playlist", {"dissName": "丙", "dissId": 321, "creatorName": "PRIVATE"})]:
            with patch.object(api, "_request", return_value={kind+"s": [row], "hasMore": False}) as request:
                result = p.execute("qqmusic", "search", {"query": "雨", "kind": kind}, qq.API)
                self.assertEqual(request.call_args.args[1], {"page": 0, "keyword": "雨", "type": api.TYPES[kind]})
            self.assertEqual(p.validate_result(result)["items"][0]["scope"], kind)
            self.assertNotIn("PRIVATE", str(result))
        self.assertEqual(observe("ai-playlists", {"playlists": [row]})["items"][0]["mid"], "321")

    def test_reports_units_and_privacy(self):
        for period in ("day", "week", "month"):
            month = period == "month"
            data = {period+"Data": {"topSinger" if month else "singerListen": [{"singerName": "甲", "sum": 129}],
                                    "topSong" if month else "songListen": [dict(SONG, sum=9)],
                                    "listenTime": 444, "listenCityInfo": [{"cityName": "PRIVATE"}],
                                    "topGenre": {"genre2Count": [{"name": "爵士", "sum": 13}]}}}
            with patch.object(api, "_request", return_value=data) as request:
                r = p.execute("qqmusic", "report", {"period": period}, qq.API)
                self.assertEqual(request.call_args.args[1], {"timeKey": api.PERIODS[period]})
            self.assertNotIn("PRIVATE", str(r))
            item = p.validate_result(r)["items"][0]
            self.assertEqual((item["artists"][0]["seconds"], item["songs"][0]["plays"]), (129, 9))
            self.assertEqual(bool(item["genres"]), month)
            if period == "week":
                self.assertEqual(item["daily_average_seconds"], 444)
        zero = observe("report", {"weekData": {"listenTime": 0, "songListen": None}}, period="week")
        self.assertEqual(zero["missing"], ["top_artists", "top_songs"])
        self.assertEqual(observe("report", {"dayData": {}}, period="month")["status"], "failed")
