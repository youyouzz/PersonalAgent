"""No live traffic. The full library round trip also runs in the optional text-reader env."""

import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import platforms
from sources.youtube.captions import _TextClient, _Stopped, available, fetch
sys.path.pop(0)

VIDEO = "Abcdefghi12"
WATCH = "https://www.youtube.com/watch?v=" + VIDEO
PLAYER = "https://www.youtube.com/youtubei/v1/player?key=sample"
SUB = "https://www.youtube.com/api/timedtext?v=" + VIDEO


class CaptionGuardTest(unittest.TestCase):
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
