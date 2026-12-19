"""No live traffic. The full library round trip also runs in the optional text-reader env."""

import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import platforms
from sources.bilibili import captions as bilibili
from sources.youtube.adapter import OPTIONAL_READERS as youtube_readers
from sources.youtube.captions import _TextClient, _Stopped, _check_player, available, fetch
sys.path.pop(0)

VIDEO = "Abcdefghi12"
WATCH = "https://www.youtube.com/watch?v=" + VIDEO
PLAYER = "https://www.youtube.com/youtubei/v1/player?key=sample"
SUB = "https://www.youtube.com/api/timedtext?v=" + VIDEO


class CaptionGuardTest(unittest.TestCase):
    def test_copy_single_track_in_one_read_without_clipping_repeated_cues(self):
        target = "https://www.bilibili.com/video/BV1234567890/?p=2"
        args = ["run", "--action", "read", "--target", target + "&vd_source=SECRET", "--via", "opencli-text"]
        rows = [{"start": 0.04, "end": 2.85, "text": "重复"}, {"start": 2.85, "end": 4.88, "text": "重复"},
                {"start": 90, "end": 92, "text": "结尾 https://example.com/SECRET"}]
        data = {"url": target, "subtitles": rows, "track": "auto", "lang": "ai-zh"}
        for flags, expected in [(["--copy"], "重复\n重复\n结尾 ＊"),
                                (["--copy", "timed"], "[00:00.04 - 00:02.85] 重复\n[00:02.85 - 00:04.88] 重复\n"
                                                     "[01:30.00 - 01:32.00] 结尾 ＊")]:
            output = io.StringIO()
            with self.subTest(flags=flags), patch.object(sys, "platform", "darwin"), \
                    patch("os.path.isfile", return_value=True), \
                    patch.object(bilibili, "fetch", return_value=data) as read, \
                    patch.object(subprocess, "run") as copy, patch.object(sys, "stdout", output):
                self.assertEqual(platforms.source_main("bilibili", args + flags), 0)
                read.assert_called_once_with(target)
                copy.assert_called_once()
                self.assertEqual(copy.call_args.args[0], ["/usr/bin/pbcopy"])
                self.assertEqual(copy.call_args.kwargs["input"].decode(), expected)
                self.assertEqual(json.loads(output.getvalue())["copied"], 3)
                self.assertNotIn("SECRET", output.getvalue())
                self.assertNotIn("重复", output.getvalue())

    def test_digest_runs_once_without_clipboard_or_fallback_on_both_platforms(self):
        for source, via, target in (("youtube", "youtube-transcript-api", WATCH),
                                    ("youtube", "opencli-text", WATCH),
                                    ("youtube", "opencli-panel", WATCH),
                                    ("bilibili", "opencli-text", "https://www.bilibili.com/video/BV1234567890/")):
            args = ["run", "--action", "read", "--target", target, "--via", via, "--for-digest"]
            reader = platforms.adapter(source).OPTIONAL_READERS[via]
            rows = [{"start": 1, "end": 2, "text": "报价 50 元"}, {"start": 99, "end": 100, "text": "更正为 60 元"}]
            payload = {"url": target, "subtitles": rows, "lang": "zh", "track": "uploaded"}
            for response in (payload, {"error": "NO_CONTENT"}, {"error": "ACCESS_RESTRICTED"}):
                output = io.StringIO()
                with self.subTest(source=source, error=response.get("error")), \
                        patch.object(reader, "fetch", return_value=response) as read, \
                        patch.object(subprocess, "run", side_effect=AssertionError("unexpected command")), \
                        patch.object(sys, "stdout", output):
                    self.assertEqual(platforms.source_main(source, args), 0)
                    read.assert_called_once_with(target)
                    result = json.loads(output.getvalue())
                    if "error" in response:
                        self.assertEqual(result["error"], {"code": response["error"]})
                        self.assertNotIn("blocks", result)
                    else:
                        self.assertEqual(result["blocks"], [{"number": 1, "text": "报价 50 元\n更正为 60 元"}])
                        self.assertEqual(result["via"], [via])

    def test_paged_digest_reads_once_and_reports_early_disconnect(self):
        args = ["run", "--action", "read", "--target", VIDEO, "--via", "youtube-transcript-api",
                "--for-digest", "paged"]
        rows = [{"start": i * 12, "end": i * 12 + 1, "text": "样本数据" * 60 + str(i)} for i in range(45)]
        data = {"url": WATCH, "track": "auto", "lang": "zh", "subtitles": rows}
        for stdin, exit_code in (("\n" * 10, 0), ("", 1)):
            output, errors = io.StringIO(), io.StringIO()
            with patch("sources.youtube.captions.fetch", return_value=data) as read, \
                    patch.object(sys, "stdin", io.StringIO(stdin)), patch.object(sys, "stdout", output), \
                    patch.object(sys, "stderr", errors):
                self.assertEqual(platforms.source_main("youtube", args), exit_code)
                read.assert_called_once_with(WATCH)
            pages = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertGreater(pages[0]["block_count"], 1)
            if exit_code:
                self.assertEqual(len(pages), 1)
                self.assertTrue(errors.getvalue())
            else:
                self.assertEqual(len(pages), pages[0]["block_count"])
                self.assertEqual([p["blocks"][0]["number"] for p in pages], list(range(1, len(pages) + 1)))
                self.assertEqual("\n".join(p["blocks"][0]["text"] for p in pages),
                                 "\n".join(row["text"] for row in rows))

    def test_youtube_can_explicitly_copy_and_rejects_copy_with_digest_before_reading(self):
        via = "youtube-transcript-api"
        args = ["run", "--action", "read", "--target", VIDEO, "--via", via, "--copy", "timed"]
        data = {"url": WATCH, "track": "uploaded", "lang": "en",
                "subtitles": [{"start": 0, "end": 1.5, "text": "one"}]}
        with patch.object(sys, "platform", "darwin"), patch("os.path.isfile", return_value=True), \
                patch("sources.youtube.captions.fetch", return_value=data) as read, \
                patch.object(subprocess, "run") as copy, patch.object(sys, "stdout", io.StringIO()):
            with self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()):
                platforms.source_main("youtube", args + ["--for-digest"])
            read.assert_not_called()
            self.assertEqual(platforms.source_main("youtube", args), 0)
            read.assert_called_once_with(WATCH)
            copy.assert_called_once()
            self.assertEqual(copy.call_args.kwargs["input"], b"[00:00.00 - 00:01.50] one")

    def test_copy_never_overwrites_clipboard_on_empty_or_blocked_reads(self):
        target = {"target": "BV1234567890"}
        with patch.object(sys, "platform", "darwin"), patch("os.path.isfile", return_value=True), \
                patch.object(subprocess, "run", side_effect=AssertionError("unexpected clipboard access")), \
                patch.object(bilibili, "fetch") as read:
            for action, params, via in [("read", target, "opencli"), ("search", {"query": "示例"}, "opencli-text")]:
                with self.assertRaises(ValueError):
                    platforms.execute("bilibili", action, params, via, copy_mode="plain")
            read.assert_not_called()
            for error in ("NO_CONTENT", "NEED_LOGIN", "CAPTCHA", "ACCESS_RESTRICTED"):
                read.return_value = {"error": error}
                result = platforms.execute("bilibili", "read", target, "opencli-text", copy_mode="plain")
                self.assertEqual(result["error"], {"code": error})
            read.return_value = {"url": "https://www.bilibili.com/video/BV1234567890/", "truncated": True,
                                 "subtitles": [{"start": 1, "end": 2, "text": "节选"}]}
            with self.assertRaises(ValueError):
                platforms.execute("bilibili", "read", target, "opencli-text", copy_mode="timed")

    @unittest.skipUnless(shutil.which("node"), "optional Node.js reader")
    def test_text_requests_in_mock_tab(self):
        version = subprocess.check_output(["node", "-v"], text=True, timeout=5)
        if int(version.lstrip("v").split(".")[0]) < 20:
            self.skipTest("OpenCLI requires Node.js 20 or later")
        for test in ("bilibili_captions.mjs", "youtube_panel.mjs"):
            with self.subTest(test=test):
                subprocess.run(["node", str(ROOT / "tests" / test)], check=True, timeout=15)

    def test_youtube_session_is_explicit_and_uses_only_the_canonical_id(self):
        params = {"target": "https://youtu.be/" + VIDEO + "?si=SECRET"}
        with patch("core.opencli_text.runtime", return_value=("node", ROOT)), \
                patch("sources.youtube.captions.fetch", side_effect=AssertionError("anonymous retry")), \
                patch.object(subprocess, "run") as run:
            plan = platforms.plan("youtube", "read", params, ["opencli-text"], local=True)
            self.assertEqual([step["via"] for step in plan["steps"]], ["opencli-text"])
            self.assertFalse(platforms.plan("youtube", "read", params, [])["steps"])
            run.assert_not_called()
            run.return_value = Mock(returncode=0, stdout=b'{"error":"CAPTCHA"}')
            result = platforms.execute("youtube", "read", params, "opencli-text")
            self.assertEqual((result["status"], result["error"]), ("blocked", {"code": "CAPTCHA"}))
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-1], VIDEO)
            self.assertNotIn("SECRET", str(run.call_args) + str(result))
            platforms.validate_result(result)

    def test_youtube_incomplete_cues_are_flagged_and_cannot_be_copied(self):
        payload = {"url": WATCH, "track": "uploaded", "lang": "en", "truncated": True,
                   "subtitles": [{"start": 1, "end": 2, "text": "partial"}]}
        with patch.object(youtube_readers["opencli-text"], "fetch", return_value=payload), \
                patch.object(sys, "platform", "darwin"), \
                patch("os.path.isfile", return_value=True), patch.object(subprocess, "run") as copy:
            args = ("youtube", "read", {"target": VIDEO}, "opencli-text")
            result = platforms.execute(*args)
            self.assertIn("full_text", result["missing"])
            self.assertEqual(result["status"], "partial")
            with self.assertRaises(ValueError):
                platforms.execute(*args, copy_mode="plain")
            copy.assert_not_called()
            payload["truncated"] = False
            self.assertEqual(platforms.execute(*args, copy_mode="plain")["copied"], 1)
            self.assertEqual(copy.call_args.kwargs["input"], b"partial")

    def test_visible_panel_without_end_times_allows_plain_copy_only(self):
        args = ("youtube", "read", {"target": VIDEO}, "opencli-panel")
        data = {"url": WATCH, "subtitles": [{"start": 4, "text": "caption"}], "track": "unknown"}
        with patch.object(youtube_readers["opencli-panel"], "fetch", return_value=data), \
                patch.object(sys, "platform", "darwin"), \
                patch("os.path.isfile", return_value=True), patch.object(subprocess, "run") as copy:
            with self.assertRaises(ValueError):
                platforms.execute(*args, copy_mode="timed")
            copy.assert_not_called()
            self.assertEqual(platforms.execute(*args, copy_mode="plain")["copied"], 1)
            self.assertEqual(copy.call_args.kwargs["input"], b"caption")

    def test_bilibili_text_reader_uses_canonical_part_and_no_fallback(self):
        url = "https://www.bilibili.com/video/BV1234567890/?p=2"
        params = {"target": url + "&vd_source=SECRET"}
        track = {"track": "auto", "lang": "ai-zh", "subtitles": [{"start": 1, "end": 3, "text": "字幕"}]}
        with patch("core.opencli_text.runtime", return_value=("node", ROOT)), \
                patch.object(subprocess, "run", return_value=Mock(returncode=0, stdout=json.dumps(track).encode())) as run:
            result = platforms.execute("bilibili", "read", params, "opencli-text")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][-2:], ["BV1234567890", "2"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["items"][0]["url"], url)
        self.assertEqual(result["items"][0]["excerpt"], "字幕")
        self.assertNotIn("SECRET", str(run.call_args) + str(result))
        platforms.validate_result(result)
        for code, status in (("NEED_LOGIN", "blocked"), ("NO_CONTENT", "failed"),
                             ("ACCESS_RESTRICTED", "blocked"), ("TOOL_UNAVAILABLE", "failed")):
            with self.subTest(code=code), patch.object(bilibili, "fetch", return_value={"error": code}) as read:
                result = platforms.execute("bilibili", "read", params, "opencli-text")
                read.assert_called_once_with(url)
                self.assertEqual((result["status"], result["error"]), (status, {"code": code}))
                platforms.validate_result(result)

    def test_bilibili_pre_navigation_requires_host_media_block(self):
        with patch.object(platforms.subprocess, "run", side_effect=AssertionError("unexpected tool")):
            for action, params in (("search", {"query": "示例讲解"}), ("read", {"target": "BV1234567890"})):
                result = platforms.execute("bilibili", action, params, "opencli")
                self.assertEqual(result["status"], "not_attempted")
                self.assertEqual(result["error"], {"code": "POLICY_DENIED"})
                platforms.validate_result(result)

    def test_explicit_opt_in_and_absent_dependency(self):
        params = {"target": "https://youtu.be/" + VIDEO + "?si=private"}
        with patch("sources.youtube.captions.fetch", side_effect=AssertionError("unexpected fetch")):
            self.assertEqual(platforms.plan("youtube", "read", params, ["opencli", "host.browser"])["steps"], [])
            with self.assertRaises(ValueError):
                platforms.execute("youtube", "read", params, "opencli")
        with patch("sources.youtube.captions.available", return_value=False):
            result = platforms.execute("youtube", "read", params, "youtube-transcript-api")
        self.assertEqual(result["input"]["target"], WATCH)
        self.assertEqual(result["error"], {"code": "TOOL_UNAVAILABLE"})
        platforms.validate_result(result)

    def test_never_follow_media_links_or_another_video(self):
        session = Mock()
        for url in ("http://www.youtube.com/watch?v=" + VIDEO, WATCH + "&v=another",
                    WATCH + "b", "https://www.youtube.com/videoplayback?v=" + VIDEO,
                    "https://evil.invalid/watch?v=" + VIDEO):
            with self.subTest(url=url), self.assertRaises(_Stopped):
                _TextClient(session, VIDEO).get(url)
        session.request.assert_not_called()

    def test_no_response_body_for_redirect_challenge_or_media(self):
        for status, mime in ((302, "text/html"), (429, "text/html"), (403, "application/json"),
                             (200, "video/mp4"), (200, "audio/webm"), (200, "application/octet-stream")):
            session, response = Mock(), Mock()
            response.status_code = status
            response.headers = {"Content-Type": mime}
            session.request.return_value = unittest.mock.MagicMock()
            session.request.return_value.__enter__.return_value = response
            with self.subTest(status=status, mime=mime), self.assertRaises(_Stopped):
                _TextClient(session, VIDEO).get(WATCH)
            self.assertFalse(session.request.call_args.kwargs["allow_redirects"])
            self.assertTrue(session.request.call_args.kwargs["stream"])
            response.iter_content.assert_not_called()

    def test_youtube_distinguishes_verification_login_and_unavailable(self):
        for status, reason, code in [
            ("LOGIN_REQUIRED", "Sign in to confirm you’re not a bot", "CAPTCHA"),
            ("LOGIN_REQUIRED", "Sign in to continue", "NEED_LOGIN"),
            ("UNPLAYABLE", "Restricted", "ACCESS_RESTRICTED"),
            ("ERROR", "Video unavailable", "NOT_FOUND"),
        ]:
            with self.subTest(reason=reason), self.assertRaises(_Stopped) as exc:
                _check_player({"playabilityStatus": {"status": status, "reason": reason}}, VIDEO)
            self.assertEqual(exc.exception.args, (code,))

    @unittest.skipUnless(available(), "optional caption reader")
    def test_pinned_reader_with_text_responses_and_no_network(self):
        import requests

        def reply(data, mime):
            r = requests.Response()
            r.raw = io.BytesIO(data.encode("utf-8"))
            r.headers["Content-Type"] = mime + "; charset=utf-8"
            r.status_code = 200
            return r

        def player(url):
            track = {"baseUrl": url, "languageCode": "en", "kind": "asr",
                     "name": {"runs": [{"text": "English"}]}}
            return reply(json.dumps({"playabilityStatus": {"status": "OK"},
                                     "captions": {"playerCaptionsTracklistRenderer": {
                                         "captionTracks": [track]}}}), "application/json")

        def page():
            return reply('{"INNERTUBE_API_KEY":"sample"}', "text/html")

        blocked = json.dumps({"playabilityStatus": {"status": "LOGIN_REQUIRED", "reason": "not a bot SECRET"}})
        for responses in ([reply('var ytInitialPlayerResponse = ' + blocked + ';</script>', "text/html")],
                          [page(), reply(blocked, "application/json")]):
            with patch.object(requests.Session, "request", side_effect=responses) as get:
                self.assertEqual(fetch(WATCH), {"error": "CAPTCHA"})
                self.assertEqual(get.call_count, len(responses))

        xml = '<transcript><text start="2.3" dur="1.2">test line</text></transcript>'
        with patch.object(requests.Session, "request", side_effect=[
                page(), player(SUB), reply(xml, "text/xml")]) as get:
            data = fetch(WATCH)
            self.assertEqual(data["subtitles"][0], {"start": 2.3, "end": 3.5, "text": "test line"})
            self.assertEqual(data["track"], "auto")
            self.assertEqual([args.args for args in get.call_args_list],
                             [("GET", WATCH), ("POST", PLAYER), ("GET", SUB)])
        with patch.object(requests.Session, "request", side_effect=[
                page(), player(SUB), reply(xml, "text/xml")]):
            result = platforms.execute("youtube", "read", {"target": VIDEO}, "youtube-transcript-api")
            platforms.validate_result(result)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["items"][0]["excerpt"], "test line")
            self.assertEqual(result["items"][0]["track"], "auto")
            self.assertEqual(result["items"][0]["url"], WATCH)
        with patch.object(requests.Session, "request", side_effect=[
                page(), player("https://www.youtube.com/videoplayback?v=" + VIDEO)]) as get:
            self.assertEqual(fetch(WATCH), {"error": "ACCESS_RESTRICTED"})
            self.assertEqual(get.call_count, 2)
        consent = reply('<form action="https://consent.youtube.com/s">', "text/html")
        with patch.object(requests.Session, "request", side_effect=[consent]) as get:
            self.assertEqual(fetch(WATCH), {"error": "ACCESS_RESTRICTED"})
            self.assertEqual(get.call_count, 1)
