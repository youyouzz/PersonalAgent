"""Offline skill replay and transport-free tests for music-recommend."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from core import platforms
from sources.qqmusic import api

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/music-recommend/scripts"))
import music
from taste import unpack
from rank import rank
del sys.path[0]


def song(mid, title, artist):
    return {"songMid": mid, "songName": title, "singerName": artist}


def observed(action, raw, via="qqmusic-api", **params):
    return platforms.normalize("qqmusic", action, params, via, raw)


class MusicTest(unittest.TestCase):
    def setUp(self):
        self.demo = json.loads((ROOT / "tests/fixtures/qqmusic/demo.json").read_text())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def cli(self, *args, data=None, fail=False):
        env = {"HOME": str(self.home), "PYTHONPATH": "", "PYTHONNOUSERSITE": "1", "PATH": ""}
        p = subprocess.run([sys.executable, "-B", str(ROOT/"agent.py"), "skill", "music-recommend", *args],
                           text=True, input=json.dumps(data), capture_output=True, timeout=10, cwd=self.home, env=env)
        self.assertEqual(p.returncode, 2 if fail else 0, p.stderr)
        self.assertFalse(list(self.home.iterdir()))
        if fail:
            self.assertNotIn("Traceback", p.stderr)
            self.assertFalse(p.stdout)
        else:
            return json.loads(p.stdout)

    def test_profile_separates_listening_and_saved(self):
        self.demo["reports"].append(observed("report", {"weekData": {
            "singerListen": [{"singerName": "样例乙", "sum": 3}],
            "songListen": [dict(song("S01", "落雨之后", "样例甲"), sum=2)]}}, period="week"))
        out = self.cli("profile", data=self.demo)
        self.assertEqual(out["library"]["distinct_songs"], 1)
        self.assertTrue(out["library"]["provided_lists_complete"])
        self.assertEqual(out["listening"]["month"]["songs"][0]["plays"], 7)
        self.assertEqual(out["listening"]["week"]["songs"][0]["plays"], 2)
        self.assertEqual(out["artist_overlap"]["recent_and_baseline"], ["样例甲"])
        self.assertEqual(out["artist_overlap"]["recent_outside_sample"], ["样例乙"])

    def test_rank_uses_auditable_report_evidence_and_deduplicates_conflicting_candidates(self):
        rows = [song("A", "冬雨", "甲"), song("B", "夏天", "乙"), song("C", "秋风", "丙")]
        batch = {"reports": [observed("report", {"weekData": {
            "songListen": [dict(song("O", "春日", "甲"), sum=7)]}}, period="week")],
                 "candidates": [observed("daily", {"songlist": rows}),
                                observed("radio", {"songlist": [song("C", "冲突", "丁")]})]}
        r = rank(unpack(batch))
        self.assertEqual([s["song"]["mid"] for s in r["songs"]], ["A", "B"])
        self.assertIn("春日", str(r["songs"][0]["reasons"]))
        self.assertEqual(r["filtered"]["conflicting_id"], 1)
        self.assertFalse(r["profile"]["library"]["provided_lists_complete"])

    def test_scene_dedup_and_shortfall(self):
        r = self.cli("rank", "--count", "3", "--scene", "深夜", "--strict-scene", data=self.demo)
        self.assertEqual([i["song"]["mid"] for i in r["songs"]], ["S02", "S06"])
        self.assertEqual(r["filtered"], {"saved": 2, "duplicate": 1, "scene_missing": 2})
        self.assertEqual(len(r["songs"][0]["sources"]), 2)
        self.assertTrue(r["warnings"])
        self.assertEqual(self.cli("rank", "--count", "1", data=self.demo)["returned"], 1)

    def test_no_library_and_no_made_up_ids(self):
        batch = {"candidates": [observed("search", [song("A", "甲", "乙")], "manual", query="甲")]}
        r = rank(unpack(batch))
        self.assertEqual(r["pending"], [{"artist": "乙", "title": "甲"}])
        self.assertFalse(r["songs"])
        self.assertFalse(r["profile"]["library"]["provided_lists_complete"])
        batch["library"] = [observed("playlist", [{"songName": "甲", "singerName": "乙"}],
                                     "manual", target="manual")]
        batch["candidates"] = [observed("daily", {"songlist": [song("A", "甲 (Live)", "乙")]})]
        r = rank(unpack(batch))
        self.assertEqual(r["filtered"]["saved"], 1)
        self.assertFalse(r["profile"]["library"]["provided_lists_complete"])

    def test_diversity_blocks_collaborations_versions_and_feedback(self):
        rows = [song("A", "甲", "甲/乙"), song("B", "乙", "乙"), song("C", "丙", "丙"),
                song("D", "丁 (Remix)", "丁"), song("E", "戊", "戊"), song("F", "己", "己/庚")]
        data = unpack({"candidates": [observed("daily", {"songlist": rows})], "blocked_mids": ["E"]})
        r = rank(data, max_per_artist=1, exclude_version=["remix"], exclude_artist=["庚"])
        self.assertEqual([i["song"]["mid"] for i in r["songs"]], ["A", "C"])
        self.assertEqual(r["filtered"], {"version": 1, "excluded": 2, "artist_cap": 1})
        r = rank(unpack(self.demo), new_artists=True)
        self.assertEqual(r["filtered"]["known_artist"], 1)

    def test_receipt_validation_and_no_escalation(self):
        for field, value in [("mid", "other"), ("url", "https://evil.invalid"), ("city", "PRIVATE")]:
            bad = json.loads(json.dumps(self.demo))
            bad["candidates"][0]["items"][0][field] = value
            with self.assertRaises(ValueError):
                unpack(bad)
        bad = self.demo["reports"][0]
        bad["items"][0]["songs"][0]["plays"] = -5
        self.cli("profile", data=bad, fail=True)
        self.cli("rank", "--count", "0", data=self.demo, fail=True)
        self.cli("rank", "--strict-scene", data=self.demo, fail=True)
        self.cli("rank", data={"library": self.demo["candidates"]}, fail=True)
        self.cli("recommend", "--via", "qqmusic-api", "--period", "month", fail=True)

    def test_plan_and_missing_credentials_are_offline(self):
        plan = self.cli("plan", "--local", "--have", "qqmusic-api", "--period", "month", "--daily")
        self.assertFalse(plan["executed"])
        self.assertTrue(all(not r["steps"] for r in plan["reads"]))
        out = self.cli("recommend", "--via", "qqmusic-api", "--period", "month", "--daily")
        self.assertEqual(out["returned"], 0)
        self.assertTrue(all(r["status"] == "not_attempted" for r in out["profile"]["reads"]))

    def run_session(self, replies):
        options = type("Args", (), dict(playlist=["123"], period=["month"], daily=True, radio=True, query=[],
                       candidate_playlist=[], library_limit=100, scene_playlist="234", scene="阅读",
                       command="recommend", via="qqmusic-api"))
        with patch.dict(os.environ, {"QQMUSIC_API_KEY": "qmk-TEST"}), patch.object(api, "DELAY", 0), \
                patch.object(api, "_request", side_effect=replies) as request:
            result = music.session(options)
        return result, request

    def test_live_path_simulated_from_read_through_ranking(self):
        a, b, c = song("A", "甲", "歌手甲"), song("B", "乙", "歌手乙"), song("C", "丙", "歌手丙")
        result, calls = self.run_session([
            {"dissId": 123, "totalNum": 1, "trackList": [a], "hasMore": False},
            {"monthData": {"topSong": [dict(a, sum=2)]}},
            {"songlist": [a, b]}, {"songlist": [b, c]},
            {"dissId": 234, "trackList": [c], "totalNum": 1, "hasMore": False}])
        self.assertEqual(calls.call_count, 5)
        self.assertNotIn("阅读", str(calls.call_args_list))
        r = rank(unpack(result), scene="阅读", strict_scene=True)
        self.assertEqual([row["song"]["mid"] for row in r["songs"]], ["C"])

    def test_rate_limited_during_pagination_stops_remaining_actions(self):
        result, calls = self.run_session([
            {"dissId": 123, "totalNum": 2, "trackList": [song("A", "甲", "歌手甲")], "hasMore": True},
            {"error": "RATE_LIMITED"}])
        self.assertEqual(calls.call_count, 2)
        r = rank(unpack(result))
        self.assertFalse(r["profile"]["library"]["provided_lists_complete"])
        self.assertEqual([i["status"] for i in r["profile"]["reads"]], ["partial"] + ["not_attempted"] * 4)
        self.assertEqual(r["returned"], 0)
