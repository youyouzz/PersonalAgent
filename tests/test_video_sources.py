"""Offline behaviour of the Bilibili and YouTube video sources. All IDs, links and text are fabricated."""

import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import platforms, video
from core.catalog import load
from sources.bilibili import adapter as bl
from sources.youtube import adapter as yt
sys.path.pop(0)

BV = "BV1Te5tVide0"
BL = f"https://www.bilibili.com/video/{BV}/"
BL_P2 = BL + "?p=2"
YT_ID = "TestVideo01"
YT = "https://www.youtube.com/watch?v=" + YT_ID
SRT = "1\n00:00:01,000 --> 00:00:03,500\n今天对比三种轴体\n\n2\n00:00:04,000 --> 00:00:07,000\n先看触发压力"
VTT = ("WEBVTT\nKind: captions\nLanguage: en\n\nNOTE fabricated sample\n\n"
       "00:00:01.000 --> 00:00:03.000 align:start position:0%\n"
       "let's<00:00:01.500><c> compare</c><00:00:02.000><c> three</c>\n\n"
       "00:00:03.000 --> 00:00:03.010\nlet's compare three\n\n"
       "00:00:03.010 --> 00:00:05.000\nlet's compare three\n<v Host>switches today</v>\n\n"
       "00:20.000 --> 00:22.000\n&amp; more &lt;tags&gt;")
BL_SEARCH = [
    {"rank": 1, "title": "三种机械轴体对比", "author": "虚构UP主", "mid": "900000001", "score": 12345,
     "plays": 12345, "likes": 678, "danmaku": 90, "favorites": 12, "duration": "07:14", "duration_sec": 434,
     "pubdate_ts": 1797436800, "url": BL, "cover": "https://i0.hdslb.com/bfs/fake.jpg",
     "face": "https://i1.hdslb.com/bfs/face.jpg", "desc": "红轴茶轴青轴实测。合作微信: fake12345"},
    {"rank": 2, "title": "缺少视频编号", "url": "", "desc": "上游没有 bvid"},
    {"rank": 3, "title": "同一视频", "url": BL + "?spm_id_from=333.337", "desc": "重复"},
    {"rank": 4, "title": "分P", "url": "https://www.bilibili.com/video/BV1Te5tVide1/?p=3",
     "duration_sec": 0, "pubdate_ts": 0},
]
LEAKS = ("虚构UP主", "900000001", "hdslb", "fake12345", "SECRET", "vd_source", "spm_id_from", "si=")


def subtitle_rows(cues, track="ai", lang="ai-zh"):
    return [{"index": i + 1, "from": f"{a:.2f}s", "to": f"{b:.2f}s", "content": text,
             "language": lang, "track_type": track} for i, (a, b, text) in enumerate(cues)]


def segments(items):
    return [(i.get("start"), i.get("end"), i["excerpt"]) for i in items]


class TargetAndRouteTest(unittest.TestCase):
    def test_actions_and_search_routes_in_priority_order(self):
        for module in (bl, yt):
            self.assertEqual(module.ACTIONS, ("search", "read"))
            self.assertFalse(hasattr(module, "item_id"))  # Content receipts are checked by resolve().
        search = bl.routes("search", {"query": "机械键盘 轴体"})
        self.assertEqual([r["via"] for r in search], ["host.websearch", "opencli"])
        self.assertEqual((search[0]["query"], search[0]["domains"]), ("机械键盘 轴体", ["bilibili.com/video"]))
        self.assertEqual(search[1]["argv"], ["opencli", "bilibili", "search", "机械键盘 轴体", "--type", "video",
                                             "--limit", "10", "-f", "json"])
        found = yt.routes("search", {"query": "mechanical keyboard", "limit": 5})
        self.assertEqual([(r["via"], r["query"], r["domains"]) for r in found],
                         [("host.websearch", "mechanical keyboard", ["youtube.com"])])
        self.assertIn("前 5 条", found[0]["instruction"])

    def test_read_routes_never_lead_to_the_play_page(self):
        target = f"https://m.bilibili.com/video/{BV}?p=2&vd_source=SECRET&t=30"
        read = bl.routes("read", {"target": target})
        self.assertEqual([r["via"] for r in read], ["opencli-text", "opencli", "manual"])
        self.assertEqual(read[1]["argv"], ["opencli", "bilibili", "subtitle", BV, "--page", "2", "-f", "json"])
        self.assertEqual(bl.routes("read", {"target": BV})[1]["argv"],
                         ["opencli", "bilibili", "subtitle", BV, "-f", "json"])
        youtube = yt.routes("read", {"target": f"https://youtu.be/{YT_ID}?si=SECRET"})
        self.assertIn("manual", [r["via"] for r in youtube])
        for routes, canonical in ((read, BL_P2), (youtube, YT)):
            for route in routes:
                with self.subTest(via=route["via"]):
                    self.assertEqual(route["open"], canonical)
                    self.assertIn("不要在浏览器打开", route["instruction"])
                    self.assertNotEqual(route["via"], "host.browser")
                    self.assertNotIn("SECRET", json.dumps(route))
        commands = {r["argv"][2] for action, params in (("search", {"query": "键盘"}), ("read", {"target": BV}))
                    for r in bl.routes(action, params) if "argv" in r}
        self.assertEqual(commands, {"search", "subtitle"})
        self.assertFalse([r for r in youtube if "argv" in r])

    def test_targets_are_cleaned_to_canonical_links(self):
        cases = [
            (bl, BV, BL, "bilibili:" + BV),
            (bl, f"https://www.bilibili.com/video/{BV}", BL, "bilibili:" + BV),
            (bl, f"https://bilibili.com/video/{BV}/?spm_id_from=333.1007&vd_source=SECRET#reply1", BL, "bilibili:" + BV),
            (bl, f"https://m.bilibili.com/video/{BV}?p=1&share_source=copy", BL, "bilibili:" + BV),
            (bl, f"https://www.bilibili.com/video/{BV}/?p=2&t=30&share_session_id=SECRET", BL_P2, f"bilibili:{BV}:p2"),
            (bl, BL_P2, BL_P2, f"bilibili:{BV}:p2"),
            (yt, YT_ID, YT, "youtube:" + YT_ID),
            (yt, YT + "&list=PLfake&index=2&t=42s&pp=SECRET", YT, "youtube:" + YT_ID),
            (yt, f"https://m.youtube.com/watch?v={YT_ID}&feature=share", YT, "youtube:" + YT_ID),
            (yt, f"https://youtu.be/{YT_ID}?si=SECRET&t=10", YT, "youtube:" + YT_ID),
            (yt, f"https://www.youtube.com/shorts/{YT_ID}?feature=share", YT, "youtube:" + YT_ID),
            (yt, f"https://youtube.com/live/{YT_ID}", YT, "youtube:" + YT_ID),
            (yt, f"https://www.youtube.com/embed/{YT_ID}?start=5", YT, "youtube:" + YT_ID),
        ]
        for module, value, url, key in cases:
            with self.subTest(value=value):
                ref = module.resolve(value)
                self.assertEqual((ref["url"], ref["key"]), (url, key))
                self.assertEqual(module.resolve(ref["url"]), ref)

    def test_unsafe_or_ambiguous_targets_raise(self):
        bad = {bl: ["https://b23.tv/abcdefg", f"http://www.bilibili.com/video/{BV}",
                    f"https://user:pw@www.bilibili.com/video/{BV}", f"https://www.bilibili.com:8443/video/{BV}",
                    f"https://www.bilibili.com.evil.example/video/{BV}", "https://www.bilibili.com/video/av170001",
                    "https://www.bilibili.com/bangumi/play/ep123456", "https://space.bilibili.com/900000001",
                    "https://live.bilibili.com/900001", "https://search.bilibili.com/all?keyword=x",
                    BL + "?p=0", BL + "?p=abc", BL + "?p=1&p=2", "bv1Te5tVide0", "BV1Te5tVide", " " + BV,
                    BL + " extra", BL + "\\", 123, None],
               yt: ["https://www.youtube.com/@somechannel", "https://www.youtube.com/channel/UCfake",
                    "https://www.youtube.com/playlist?list=PLfake", "https://www.youtube.com/results?search_query=x",
                    "https://www.youtube.com/watch?v=short", YT + "&v=TestVideo02", "https://www.youtube.com/watch",
                    f"http://youtu.be/{YT_ID}", f"https://youtu.be/{YT_ID}/extra",
                    f"https://music.youtube.com/watch?v={YT_ID}", f"https://www.youtube.com.evil.example/watch?v={YT_ID}",
                    f"https://youtube.com:443/watch?v={YT_ID}", "TestVideo0", ["TestVideo01"]]}
        for module, values in bad.items():
            for value in values:
                with self.subTest(source=module.SOURCE, value=value), self.assertRaises(ValueError):
                    module.routes("read", {"target": value})

    def test_unsafe_or_inapplicable_params_raise(self):
        bad = [("play", {"query": "键盘"}), ("search", {}), ("search", {"query": "键"}),
               ("search", {"query": "-h 键盘"}), ("search", {"query": " 键盘"}),
               ("search", {"query": "键盘 13800000000"}), ("search", {"query": "键盘 https://x.example"}),
               ("search", {"query": "site:evil.example 键盘"}), ("search", {"query": "键盘\n轴体"}),
               ("search", {"query": "键盘", "limit": 21}), ("search", {"query": "键盘", "limit": 0}),
               ("search", {"query": "键盘", "limit": True}), ("search", {"query": "键盘", "limit": "5"}),
               ("search", {"query": "键盘", "target": BV}), ("search", {"query": "键盘", "city": "深圳"}),
               ("read", {}), ("read", {"target": BV, "limit": 5}), ("read", {"query": "键盘"}),
               ("search", "键盘")]
        for module in (bl, yt):
            for action, params in bad:
                with self.subTest(source=module.SOURCE, action=action, params=params), self.assertRaises(ValueError):
                    module.routes(action, params)
        for module, action, params, via in ((bl, "read", {"target": BV}, "host.websearch"),
                                            (bl, "search", {"query": "键盘"}, "host.browser"),
                                            (yt, "search", {"query": "键盘"}, "opencli"),
                                            (yt, "read", {"target": YT}, "opencli")):
            with self.subTest(via=via), self.assertRaises(ValueError):
                module.parse(action, params, {"url": YT}, via)


class SearchParseTest(unittest.TestCase):
    def test_opencli_search_keeps_summary_fields_only(self):
        items, missing = bl.parse("search", {"query": "机械键盘"}, BL_SEARCH, "opencli")
        self.assertEqual(items, [
            {"url": BL, "scope": "summary", "key": "bilibili:" + BV, "title": "三种机械轴体对比",
             "excerpt": "红轴茶轴青轴实测。合作＊", "date": "2026-12-17", "duration": "07:14"},
            {"url": "https://www.bilibili.com/video/BV1Te5tVide1/?p=3", "scope": "summary",
             "key": "bilibili:BV1Te5tVide1:p3", "title": "分P"}])
        self.assertEqual(missing, ["original_url"])
        self.assertEqual(bl.parse("search", {"query": "机械键盘", "limit": 1}, BL_SEARCH, "opencli"),
                         (items[:1], []))
        text = json.dumps(items, ensure_ascii=False)
        for leak in LEAKS:
            self.assertNotIn(leak, text)
        for payload in ({"ok": True, "data": []}, [1], "rows"):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                bl.parse("search", {"query": "机械键盘"}, payload, "opencli")

    def test_web_search_and_pasted_results(self):
        pasted = {"items": [
            {"url": BL + "?spm_id_from=333.337&vd_source=SECRET", "title": "三种机械轴体对比_哔哩哔哩_bilibili",
             "excerpt": "红轴、茶轴和青轴", "date": "2026-12-01"},
            {"url": "https://space.bilibili.com/900000001", "title": "UP主空间"},
            {"url": "BV1Te5tVide1", "title": "只有编号，没有链接"},
            {"url": "http://www.bilibili.com/video/BV1Te5tVide1/", "title": "非 https"},
        ], "truncated": True}
        expected = ([{"url": BL, "scope": "summary", "key": "bilibili:" + BV, "title": "三种机械轴体对比",
                      "excerpt": "红轴、茶轴和青轴", "date": "2026-12-01"}], ["original_url", "results"])
        for via in ("host.websearch", "manual"):
            with self.subTest(via=via):
                self.assertEqual(bl.parse("search", {"query": "机械键盘"}, pasted, via), expected)
        found = yt.parse("search", {"query": "keyboard switches"}, [
            {"url": YT + "&pp=SECRET", "title": "Switches compared - YouTube", "date": "Mar 5, 2024",
             "excerpt": "iPhone camera at the hotel, tel: 13800000000"},
            {"url": "https://www.youtube.com/@somechannel", "title": "channel"}], "host.websearch")
        self.assertEqual(found, ([{"url": YT, "scope": "summary", "key": "youtube:" + YT_ID,
                                   "title": "Switches compared", "excerpt": "iPhone camera at the hotel, ＊",
                                   "date": "2024-03-05"}], ["original_url"]))
        for bad in ({"items": [{"url": YT, "channel": "虚构频道"}]}, {"items": [], "extra": 1},
                    {"items": [], "truncated": "yes"}, "text"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                yt.parse("search", {"query": "keyboard switches"}, bad, "host.websearch")


class SubtitleParseTest(unittest.TestCase):
    def test_pasted_ranges_keep_end_times_gaps_and_continuations(self):
        text = ("[00:00.04 - 00:02.85] 第一句\r\n[00:02.85 - 00:04.88] 第二句\r\n"
                "换行\r\n[00:24.20 - 00:25.31] 甲 --> 乙")
        cues, skipped = video.subtitle_text(text)
        self.assertFalse(skipped)
        self.assertEqual(cues, [(0.04, 2.85, "第一句"), (2.85, 4.88, "第二句\n换行"), (24.2, 25.31, "甲 --> 乙")])
        items, missing = bl.parse("read", {"target": BV},
                                  {"url": BL, "subtitles": text, "track": "auto", "lang": "ai-zh"}, "manual")
        self.assertEqual(missing, [])
        self.assertEqual(segments(items), [("00:00", "00:05", "第一句 第二句 换行"),
                                           ("00:24", "00:26", "甲 --> 乙")])
        mixed = "0:01 开头\n[00:02.20 - 00:03.30] 一句\n0:30 结尾"
        self.assertEqual(video.subtitle_text(mixed)[0], [(1, 2.2, "开头"), (2.2, 3.3, "一句"), (30, 30, "结尾")])
        with self.assertRaises(ValueError):
            video.subtitle_text("[01:30.00 - 01:29.00] 时间倒置")

    def test_formatted_cues_round_trip_past_an_hour(self):
        rows = [{"start": 3700.25, "end": 3702.14, "text": "长视频"}]
        timed = video.caption_lines(rows, timed=True)
        self.assertEqual(timed, ["[61:40.25 - 61:42.14] 长视频"])
        self.assertEqual(video.subtitle_text(timed[0])[0], [(3700.25, 3702.14, "长视频")])

    def test_opencli_subtitles_merge_by_time_and_keep_the_track(self):
        rows = subtitle_rows([(0, 2, "大家好"), (2, 4, "今天对比三种轴体"), (4, 6, "今天对比三种轴体"),
                              (30.5, 32, "先看红轴")])
        items, missing = bl.parse("read", {"target": BL}, rows, "opencli")
        self.assertEqual(missing, [])
        self.assertEqual(segments(items), [("00:00", "00:04", "大家好 今天对比三种轴体"),
                                           ("00:30", "00:32", "先看红轴")])
        self.assertEqual(items[0], {"url": BL, "scope": "body", "key": "bilibili:" + BV, "start": "00:00",
                                    "end": "00:04", "excerpt": "大家好 今天对比三种轴体", "track": "auto",
                                    "lang": "ai-zh"})
        long = subtitle_rows([(t, t + 8, f"第{t}秒") for t in range(0, 140, 10)], track="cc", lang="zh-CN")
        items, _ = bl.parse("read", {"target": BV}, long, "opencli")
        self.assertEqual([(i["start"], i["end"]) for i in items],
                         [("00:00", "00:58"), ("01:00", "01:58"), ("02:00", "02:18")])
        self.assertEqual({i["track"] for i in items}, {"uploaded"})
        unknown = subtitle_rows([(0, 1, "无法判断来源")], track="unknown", lang="")
        self.assertEqual(bl.parse("read", {"target": BV}, unknown, "opencli")[1], ["track"])
        for bad in (subtitle_rows([(0, 1, "a")]) + subtitle_rows([(1, 2, "b")], track="cc"),
                    [dict(subtitle_rows([(0, 1, "a")])[0], **{"from": "later"})],
                    [dict(subtitle_rows([(0, 1, "a")])[0], content=3)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                bl.parse("read", {"target": BV}, bad, "opencli")

    def test_supplied_srt_vtt_transcript_and_cues(self):
        srt = {"url": BL, "track": "uploaded", "lang": "zh-CN", "subtitles": SRT}
        self.assertEqual(bl.parse("read", {"target": BV}, srt, "manual"), ([
            {"url": BL, "scope": "body", "key": "bilibili:" + BV, "start": "00:01", "end": "00:07",
             "excerpt": "今天对比三种轴体 先看触发压力", "track": "uploaded", "lang": "zh-CN"}], []))
        items, missing = yt.parse("read", {"target": YT_ID}, {"url": YT, "track": "auto", "lang": "en",
                                                              "subtitles": VTT}, "manual")
        self.assertEqual(missing, [])
        self.assertEqual(segments(items), [("00:01", "00:05", "let's compare three switches today"),
                                           ("00:20", "00:22", "& more")])
        transcript = "0:00\nhey everyone\n0:04\ntoday we compare switches\n[1:10] linear switches feel smooth"
        items, missing = yt.parse("read", {"target": YT}, {"url": YT, "track": "uploaded", "subtitles": transcript},
                                  "manual")
        self.assertEqual(segments(items), [("00:00", "01:10", "hey everyone today we compare switches"),
                                           ("01:10", "01:10", "linear switches feel smooth")])
        cues = [{"start": 1, "end": 2.5, "text": "第一句"}, {"start": "00:00:03,000", "end": "4s", "text": "第二句"}]
        self.assertEqual(segments(yt.parse("read", {"target": YT}, {"url": YT, "track": "translated",
                                                                    "subtitles": cues}, "manual")[0]),
                         [("00:01", "00:04", "第一句 第二句")])
        plain = yt.parse("read", {"target": YT}, {"url": YT, "subtitles": "第一段。\n第二段。"}, "manual")
        self.assertEqual(plain, ([{"url": YT, "scope": "body", "key": "youtube:" + YT_ID,
                                   "excerpt": "第一段。 第二段。", "track": "unknown"}], ["timestamps", "track"]))
        partial = SRT + "\n\n3\n00:00:09,000 --> later\n看不懂的时间"
        self.assertEqual(bl.parse("read", {"target": BV}, dict(srt, subtitles=partial), "manual")[1], ["full_text"])
        self.assertEqual(bl.parse("read", {"target": BV}, dict(srt, truncated=True), "manual")[1], ["full_text"])

    def test_supplied_material_must_match_the_target_and_schema(self):
        srt = {"url": BL, "track": "uploaded", "subtitles": SRT}
        bad = [dict(srt, url=BL_P2), dict(srt, url="https://www.bilibili.com/video/BV1Te5tVide1/"),
               {k: v for k, v in srt.items() if k != "url"}, dict(srt, author="虚构UP主"),
               dict(srt, track="human"), dict(srt, truncated="yes"), dict(srt, subtitles=3),
               dict(srt, subtitles="1\nlater --> never\n没有时间"),
               dict(srt, subtitles=[{"start": 1, "text": "a", "speaker": "虚构"}]),
               dict(srt, subtitles=[{"end": 1, "text": "a"}]), dict(srt, subtitles=[{"start": -1, "text": "a"}]),
               dict(srt, subtitles=[{"start": 1}]), "字幕全文"]
        for material in bad:
            with self.subTest(material=str(material)[:60]), self.assertRaises(ValueError):
                bl.parse("read", {"target": BV}, material, "manual")
        self.assertEqual(bl.parse("read", {"target": BV}, dict(srt, subtitles=[]), "manual"), ([], []))

    def test_long_text_and_legacy_opencli_keep_the_tail(self):
        cue = "句子。" * 300
        items, missing = bl.parse("read", {"target": BV}, subtitle_rows([(5, 9, cue)], track="cc"), "opencli")
        self.assertEqual(missing, [])
        self.assertTrue(all(len(i["excerpt"]) <= video.SEGMENT_CHARS for i in items))
        self.assertEqual("".join(i["excerpt"] for i in items), cue)
        self.assertEqual({(i["start"], i["end"]) for i in items}, {("00:05", "00:09")})
        many = subtitle_rows([(t * 20.0, t * 20.0 + 1, f"第{t}句") for t in range(401)], track="cc")
        items, missing = bl.parse("read", {"target": BV}, many, "opencli")
        self.assertEqual((len(items), missing, items[-1]["excerpt"]), (401, [], "第400句"))

    def test_rolling_dedup_preserves_returns_and_non_overlapping_repetitions(self):
        rows = [(0, 2, "原报价\n含税"), (2, 4, "含税\n更正\n原报价"), (20, 21, "原报价")]
        items, _ = bl.parse("read", {"target": BV}, subtitle_rows(rows), "opencli")
        self.assertEqual(segments(items), [("00:00", "00:04", "原报价 含税 更正 原报价"),
                                           ("00:20", "00:21", "原报价")])

    def test_digest_includes_every_segment_and_the_last_correction_on_both_sources(self):
        lines = [f"第{i}项的样本为{i + 1}台，限室内" for i in range(400)]
        lines.append("更正，第3项费用不含税，低温场景未测试。")
        rows = [{"start": i * 12, "end": i * 12 + 1, "text": line} for i, line in enumerate(lines)]
        for module, target in ((bl, BL_P2), (yt, YT)):
            with self.subTest(source=module.SOURCE):
                data = {"url": target, "subtitles": rows, "track": "auto", "lang": "zh"}
                receipt = platforms.normalize(module.SOURCE, "read", {"target": target}, "manual", data)
                platforms.validate_result(receipt)
                result = video.digest_input(receipt)
                self.assertEqual((result["status"], result["missing"], result["segment_count"]), ("ok", [], 401))
                self.assertEqual(result["gap_count"], 400)
                self.assertGreater(result["block_count"], 1)
                self.assertEqual([b["number"] for b in result["blocks"]], list(range(1, result["block_count"] + 1)))
                self.assertTrue(all(len(b["text"]) <= video.DIGEST_CHARS for b in result["blocks"]))
                self.assertEqual("\n".join(b["text"] for b in result["blocks"]), "\n".join(lines))

    def test_digest_keeps_missing_evidence_and_rejects_search_or_mixed_sources(self):
        data = {"url": BL, "subtitles": "仅有片段\n联系 a@example.com", "truncated": True}
        result = platforms.normalize("bilibili", "read", {"target": BV}, "manual", data)
        digest = video.digest_input(result)
        self.assertEqual((digest["status"], digest["missing"]), ("partial", ["timestamps", "track", "full_text"]))
        self.assertEqual(digest["blocks"][0]["text"], "仅有片段 联系 ＊")
        result["items"].append(dict(result["items"][0], url=BL_P2))
        with self.assertRaises(ValueError):
            video.digest_input(result)
        with self.assertRaises(ValueError):
            video.digest_input(platforms.normalize("bilibili", "search", {"query": "键盘"}, "opencli", BL_SEARCH))
        with self.assertRaises(ValueError):
            video.digest_input(platforms.normalize("bilibili", "read", {"target": BV}, "manual", {"error": "NO_CONTENT"}))
        partial = SRT + "\n\n3\n时间轴已损坏\n未定位的内容"
        self.assertTrue(video.subtitle_text(partial)[1])

    def test_privacy_masking_keeps_ordinary_words(self):
        text = ("Visit https://x.example/a or mail a.b@example.com, call 138 0000 0000, WeChat: abc12345, "
                "@someone; my iPhone camera at the hotel, Telegram 手机 iPhone 加微信 wx_abc123")
        self.assertEqual(video.clean(text), "Visit ＊ or mail ＊, call ＊, ＊, ＊; my iPhone camera at the hotel, "
                                            "Telegram 手机 iPhone 加＊")
        self.assertEqual(video.clean("{\\an8}<i>画面上方</i>\u200b 文字"), "画面上方 文字")
        self.assertIsNone(video.clean("  <br/> "))

    def test_times_dates_and_durations(self):
        for value, expected in (("00:00:01,500", 1.5), ("01:02.5", 62.5), ("12.50s", 12.5), (3, 3.0),
                                ("1:02:03", 3723.0), ("75:30", 4530.0)):
            with self.subTest(value=value):
                self.assertEqual(video.seconds(value), expected)
        for value in ("1:75", "abc", -1, True, 10 ** 30, float("nan"), "25:00:00", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                video.seconds(value)
        self.assertEqual([video.clock(59.9), video.clock(59.1, up=True), video.clock(3725)],
                         ["00:59", "01:00", "1:02:05"])
        self.assertEqual(video.day(1797436800, video.CHINA), "2026-12-17")
        self.assertEqual(video.day(1797436800, video.UTC), "2026-12-16")
        self.assertEqual(video.day("2026-12-16T20:00:00Z", video.CHINA), "2026-12-17")
        for value, zone, expected in (("Mar 5, 2024", video.UTC, "2024-03-05"),
                                      ("5 March 2024", video.UTC, "2024-03-05"),
                                      ("2024年3月5日", video.CHINA, "2024-03-05")):
            self.assertEqual(video.day(value, zone), expected)
        for value in ("3 years ago", "2999-01-01", "2026-02-30", 0, True, None, "2004-12-31", "Foo 5, 2024"):
            with self.subTest(value=value):
                self.assertIsNone(video.day(value, video.CHINA))
        self.assertEqual([video.duration(434), video.duration("1:02:03"), video.duration("07:14")],
                         ["07:14", "1:02:03", "07:14"])
        for value in (0, True, 10 ** 30, "abc", None, float("inf")):
            self.assertIsNone(video.duration(value))


class PlatformBoundaryTest(unittest.TestCase):
    def setUp(self):
        sources = tuple(dict.fromkeys(platforms.SOURCES + ("bilibili", "youtube")))
        patcher = mock.patch.object(platforms, "SOURCES", sources)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_receipts_validate_and_drop_tracking_and_uploader_details(self):
        search = platforms.normalize("bilibili", "search", {"query": "机械键盘", "limit": 10}, "opencli",
                                     {"ok": True, "data": BL_SEARCH})
        self.assertEqual((search["status"], search["missing"]), ("partial", ["original_url"]))
        target = f"https://www.bilibili.com/video/{BV}/?p=2&vd_source=SECRET"
        rows = subtitle_rows([(0, 2, "第二集开头")], track="cc", lang="zh-CN")
        read = platforms.normalize("bilibili", "read", {"target": target}, "opencli", {"ok": True, "data": rows})
        self.assertEqual(read["input"], {"target": BL_P2})
        self.assertEqual(read["items"][0]["key"], f"bilibili:{BV}:p2")
        supplied = platforms.normalize("youtube", "read", {"target": f"https://youtu.be/{YT_ID}?si=SECRET"},
                                       "manual", {"url": YT, "track": "auto", "lang": "en", "subtitles": VTT})
        for result in (search, read, supplied):
            platforms.validate_result(result)
            text = json.dumps(result, ensure_ascii=False)
            for leak in LEAKS:
                self.assertNotIn(leak, text)
        for change in (lambda r: r["items"][0].update(key=f"bilibili:{BV}"),
                       lambda r: r["items"][0].update(url=BL),
                       lambda r: r["items"][0].update(scope="summary"),
                       lambda r: r["input"].update(target=target)):
            tampered = json.loads(json.dumps(read))
            change(tampered)
            with self.assertRaises(ValueError):
                platforms.validate_result(tampered)

    def test_tool_errors_are_structured_without_messages(self):
        target = {"target": BV}
        for payload, rc, status, code in (
                ({"ok": False, "error": {"code": "AUTH_REQUIRED", "message": "SECRET"}}, 77, "blocked", "NEED_LOGIN"),
                ({"ok": False, "error": {"code": "EMPTY_RESULT", "message": "SECRET 无字幕"}}, 66, "failed", "NO_CONTENT"),
                ({"ok": False, "error": {"code": "COMMAND_EXEC", "message": "SECRET (-412)"}}, 1, "failed", "TOOL_ERROR"),
                (None, 69, "failed", "TOOL_UNAVAILABLE"), ({"ok": True, "data": []}, 0, "failed", "NO_CONTENT")):
            with self.subTest(code=code):
                result = platforms.normalize("bilibili", "read", target, "opencli", payload, exit_code=rc)
                self.assertEqual((result["status"], result["error"]), (status, {"code": code}))
                self.assertEqual(result["items"], [])
                self.assertNotIn("SECRET", json.dumps(result, ensure_ascii=False))
                platforms.validate_result(result)
        params = {"query": "keyboard switches", "limit": 10}
        self.assertEqual(platforms.normalize("youtube", "search", params, "host.websearch", {"empty": True})["status"],
                         "empty")
        self.assertEqual(platforms.normalize("youtube", "search", params, "host.websearch", {"items": []})["error"],
                         {"code": "NO_CONTENT"})

    def test_only_routed_opencli_commands_run(self):
        rows = subtitle_rows([(0, 2, "字幕")], track="cc", lang="zh-CN")
        done = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "data": rows}).encode())
        argv = next(r["argv"] for r in bl.routes("read", {"target": BL_P2}) if r["via"] == "opencli")
        with mock.patch.object(platforms, "_opencli_reads", return_value=["search", "subtitle"]), \
                mock.patch.object(platforms.subprocess, "run", return_value=done) as run:
            result = platforms.execute("bilibili", "read", {"target": BL_P2}, "opencli", media_blocked=True)
        self.assertEqual(run.call_args.args[0], argv)
        self.assertEqual((result["status"], result["items"][0]["track"]), ("ok", "uploaded"))
        with mock.patch.object(platforms.subprocess, "run", side_effect=AssertionError("unexpected tool")):
            for source, action, params, via in (("youtube", "read", {"target": YT}, "manual"),
                                                ("bilibili", "read", {"target": BV}, "manual"),
                                                ("bilibili", "search", {"query": "键盘"}, "host.websearch"),
                                                ("youtube", "search", {"query": "keyboard"}, "opencli")):
                with self.subTest(source=source, via=via), self.assertRaises(ValueError):
                    platforms.execute(source, action, params, via, media_blocked=True)
        plan = platforms.plan("youtube", "read", {"target": YT}, ["opencli", "host.browser"])
        self.assertEqual((plan["steps"], plan["unavailable"]), ([], "NO_ROUTE"))
        self.assertEqual([s["via"] for s in platforms.plan("youtube", "read", {"target": YT}, ["manual"])["steps"]],
                         ["manual"])


class GuideTest(unittest.TestCase):
    def test_guides_have_valid_examples(self):
        for module in (bl, yt):
            guide = (ROOT / f"sources/{module.SOURCE}/hosts.md").read_text(encoding="utf-8")
            blocks = [json.loads(b) for b in re.findall(r"```json\n(.*?)```", guide, re.S)]
            self.assertEqual(len(blocks), 2)
            for block in blocks:
                with self.subTest(source=module.SOURCE, keys=sorted(block)):
                    if "items" in block:
                        items, missing = module.parse("search", {"query": "机械键盘"}, block, "host.websearch")
                    else:
                        items, missing = module.parse("read", {"target": block["url"]}, block, "manual")
                    self.assertTrue(items)
                    self.assertEqual(missing, [])

    def test_adapters_stay_offline_and_import_only(self):
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network")):
            bl.routes("read", {"target": BL})
            bl.parse("read", {"target": BV}, subtitle_rows([(0, 1, "字幕")]), "opencli")
            yt.parse("read", {"target": YT}, {"url": YT, "subtitles": SRT}, "manual")
        for path in ("core/video.py", "sources/bilibili/adapter.py", "sources/youtube/adapter.py"):
            source = (ROOT / path).read_text(encoding="utf-8")
            with self.subTest(path=path):
                self.assertNotRegex(source, r"sys\.path|argparse|subprocess|__main__|urlopen|socket|requests|open\(")

    def test_skill_guide_links_resolve(self):
        guide = ROOT / "skills/video-digest/SKILL.md"
        text = guide.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: video-digest\ndescription: "))
        links = re.findall(r"\]\(([^)#]+)\)", text)
        self.assertIn("../../sources/bilibili/hosts.md", links)
        self.assertIn("../../sources/youtube/hosts.md", links)
        for link in links:
            self.assertTrue((guide.parent / link).resolve().is_file(), link)

    def test_registered_sources_work_from_the_command_line(self):
        catalog = load()["sources"]
        names = [n for n in ("bilibili", "youtube") if n in platforms.SOURCES and n in catalog]
        if not names:
            self.skipTest("video sources are not registered yet")
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "HOME": tmp, "PYTHONPATH": "", "PATH": tmp}

            def cli(*args, data=None, fail=False):
                p = subprocess.run([sys.executable, "-B", str(ROOT / "agent.py"), "source", *args],
                                   input=json.dumps(data), env=env, cwd=tmp, capture_output=True, text=True,
                                   timeout=10)
                self.assertEqual(p.returncode, 2 if fail else 0, p.stderr)
                return None if fail else json.loads(p.stdout)

            for name in names:
                with self.subTest(source=name):
                    self.assertEqual(list(platforms.adapter(name).ACTIONS), catalog[name]["actions"])
                    target = f"{BL}?p=2&vd_source=SECRET" if name == "bilibili" else f"https://youtu.be/{YT_ID}?si=SECRET"
                    route = cli(name, "route", "--action", "read", "--target", target, "--have", "manual")
                    self.assertEqual([s["via"] for s in route["steps"]], ["manual"])
                    self.assertNotIn("SECRET", json.dumps(route))
                    material = {"url": route["steps"][0]["open"], "track": "uploaded", "subtitles": SRT}
                    result = cli(name, "normalize", "--action", "read", "--target", target, "--via", "manual",
                                 data=material)
                    self.assertEqual(result["status"], "ok")
                    digest = cli(name, "normalize", "--action", "read", "--target", target, "--via", "manual",
                                 "--for-digest", data=material)
                    self.assertEqual(digest["blocks"], [{"number": 1, "text": "今天对比三种轴体 先看触发压力"}])
                    self.assertEqual(digest["url"], route["steps"][0]["open"])
                    self.assertNotIn("SECRET", json.dumps(digest))
                    cli(name, "normalize", "--action", "search", "--query", "键盘", "--via", "manual",
                        "--for-digest", data={"empty": True}, fail=True)
                    empty = cli(name, "normalize", "--action", "search", "--query", "机械键盘", "--via",
                                "host.websearch", data={"empty": True})
                    self.assertEqual(empty["status"], "empty")
                    cli(name, "run", "--action", "search", "--query", "机械键盘", "--via", "host.websearch", fail=True)
            if "bilibili" in names:
                args = ("--action", "read", "--target", BL_P2)
                step = cli("bilibili", "route", *args, "--have", "opencli")["steps"][0]
                self.assertEqual(cli("bilibili", "check-call", *args, data=step), {"allowed": True})
                cli("bilibili", "check-call", *args, data=dict(step, argv=["opencli", "bilibili", "video", BV]),
                    fail=True)


if __name__ == "__main__":
    unittest.main()
