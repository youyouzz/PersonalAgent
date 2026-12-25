"""Offline behaviour of the Reddit and X discussion sources. All IDs, names, links and text are fabricated."""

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
from core import platforms, social
from sources.reddit import adapter as rd
from sources.x import adapter as xa
sys.path.pop(0)

POST = "https://www.reddit.com/r/BuyItForLife/comments/1abc2d/"
OTHER_POST = "https://www.reddit.com/r/Kettles/comments/1abc2e/"
TWEET_ID = "1866000000000000001"
TWEET = "https://x.com/i/status/" + TWEET_ID
QUOTED = "https://x.com/i/status/1865000000000000009"
LEAKS = ("fake_user", "fake_op", "fake_handle", "Fake Brand", "fake bio", "twimg", "redd.it/fake",
         "555-123", "example.com", "utm_", "?s=20", "fake@")


def reddit_row(**fields):
    row = {"type": "POST", "author": "fake_op", "score": 120, "text": "", "post_hint": "",
           "url_overridden_by_dest": "", "preview_image_url": "", "gallery_urls": []}
    row.update(fields)
    return row


REDDIT_SEARCH = {"ok": True, "data": [
    {"id": "1abc2d", "title": "Kettle died after two years", "subreddit": "r/BuyItForLife",
     "author": "fake_user_one", "score": 321, "comments": 45, "created_utc": 1797436800.0,
     "url": "https://www.reddit.com/r/BuyItForLife/comments/1abc2d/kettle_died_after_two_years/",
     "selftext": "> quoting the advert\nMine stopped heating at month 25. Email fake@example.com",
     "post_hint": "", "url_overridden_by_dest": "", "preview_image_url": "https://preview.redd.it/fake.jpg",
     "gallery_urls": []},
    {"id": "1abc2e", "title": "Crossposted kettle thread", "subreddit": "r/Kettles", "author": "fake_user_two",
     "score": 2, "comments": 0, "created_utc": 1797436800, "selftext": "", "post_hint": "link",
     "url": "https://www.reddit.com/r/Kettles/comments/1abc2e/crossposted/",
     "url_overridden_by_dest": "/r/BuyItForLife/comments/1abc2d/kettle_died_after_two_years/",
     "preview_image_url": "", "gallery_urls": []},
    {"id": "zzzzzz", "title": "ID and link disagree", "url": "https://www.reddit.com/r/Kettles/comments/1abc2f/x/"},
    {"id": "1abc2g", "title": "Removed post", "selftext": "[removed]", "created_utc": 0,
     "url": "https://www.reddit.com/user/fake_user_three/comments/1abc2g/removed_post/"},
]}
LONG = "Descaling every month " + "and drying the base afterwards " * 6 + "kept mine going."
REDDIT_READ = [
    reddit_row(text="Kettle died after two years\n\n"
                    "It stopped heating at month 25, just after the warranty ended.\n\n"
                    "> Expected lifetime is five years\n> according to the box\n\n"
                    "**Update:** support offered a [discount code](https://example.com/code?ref=fake).\n\n"
                    "Contact me: (555) 123-4567 or u/fake_op\n\n" + LONG + "\n\n"
                    "Sixth paragraph is not excerpted.\n... [truncated]"),
    {"type": "L0", "author": "fake_user_a", "score": 50,
     "text": "> It stopped heating at month 25\n\nSame model, still fine after three years of daily use."},
    {"type": "L1", "author": "fake_op", "score": 12,
     "text": "  > Mine was the 1.7 L version.\n  > \n  > Bought it in 2024."},
    {"type": "L1", "author": "fake_user_b", "score": 3, "text": "  > > It stopped heating"},
    {"type": "L1", "author": "", "score": "", "text": "  [+3 more replies]"},
    {"type": "L0", "author": "fake_user_c", "score": 1, "text": "[deleted]"},
    {"type": "L0", "author": "[deleted]", "score": 1, "text": "[removed]"},
    {"type": "L0", "author": "fake_user_d", "score": 9, "text": "Descaling monthly fixed mine."},
    {"type": "", "author": "", "score": "", "text": "[+12 more top-level comments]"},
]
X_SEARCH = {"ok": True, "data": [
    {"id": TWEET_ID, "author": "fake_handle", "author_avatar": "https://pbs.twimg.com/profile_images/a_400x400.jpg",
     "author_verified": True, "bio": "fake bio, call 555-123-4567",
     "text": "@brand Mine broke after 3 months https://t.co/AbC123", "created_at": "Wed Dec 16 02:00:00 +0000 2026",
     "likes": 10, "retweets": 2, "replies": 3, "views": "1000", "url": TWEET, "has_media": True,
     "media_urls": ["https://pbs.twimg.com/media/fake.jpg"], "card": None,
     "quoted_tweet": {"id": "1865000000000000009", "author": "brand", "name": "Fake Brand",
                      "text": "Two-year warranty", "url": "https://x.com/brand/status/1865000000000000009"}},
    {"id": "1866000000000000005", "author": "fake_handle", "text": "RT @someone: reposted words",
     "url": "https://x.com/i/status/1866000000000000005"},
    {"id": "1866000000000000006", "text": "ID and link disagree", "url": "https://x.com/i/status/1866000000000000007"},
]}
X_THREAD = [
    {"id": "1866000000000000000", "author": "fake_root", "text": "Anyone tried the X100 kettle?",
     "created_at": "Tue Dec 15 09:00:00 +0000 2026", "url": "https://x.com/fake_root/status/1866000000000000000"},
    {"id": TWEET_ID, "author": "Fake_Handle", "bio": "fake bio", "author_avatar": "https://pbs.twimg.com/a.jpg",
     "text": "@fake_root Mine broke after 3 months.\nWarranty refused. https://t.co/abc123",
     "created_at": "Wed Dec 16 10:00:00 +0000 2026", "url": "https://x.com/Fake_Handle/status/" + TWEET_ID,
     "in_reply_to": "1866000000000000000", "has_media": True, "likes": 9, "views": "120",
     "card": {"name": "summary", "url": "https://example.com/review", "title": "Review"},
     "quoted_tweet": {"id": "1865000000000000009", "author": "brand", "name": "Fake Brand",
                      "text": "Our X100 has a two-year warranty", "created_at": "Mon Dec 14 08:00:00 +0000 2026",
                      "url": "https://x.com/brand/status/1865000000000000009", "has_media": False}},
    {"id": "1866000000000000002", "author": "fake_handle", "text": "@fake_root Update: replaced under consumer law.",
     "created_at": "Thu Dec 17 10:00:00 +0000 2026", "in_reply_to": TWEET_ID,
     "url": "https://x.com/fake_handle/status/1866000000000000002"},
    {"id": "1866000000000000003", "author": "fake_other", "text": "@fake_handle Same, call 555-123-4567",
     "created_at": "Thu Dec 17 11:00:00 +0000 2026", "in_reply_to": TWEET_ID,
     "url": "https://x.com/fake_other/status/1866000000000000003"},
    {"id": "1866000000000000004", "author": "fake_third", "text": "@fake_other @fake_handle Disagree, mine is fine.",
     "created_at": "Thu Dec 17 12:00:00 +0000 2026", "in_reply_to": "1866000000000000003",
     "url": "https://x.com/fake_third/status/1866000000000000004"},
    # Not traceable to the target: a reply to an unseen post, a link that disagrees with its ID,
    # and a recommended post without in_reply_to.
    {"id": "1866000000000000008", "author": "fake_fourth", "text": "Reply to a hidden reply",
     "in_reply_to": "1866000000000000099", "url": "https://x.com/fake_fourth/status/1866000000000000008"},
    {"id": "1866000000000000011", "author": "fake_fifth", "text": "Mismatched link", "in_reply_to": TWEET_ID,
     "url": "https://x.com/fake_fifth/status/1866000000000000012"},
    {"id": "1866000000000000013", "author": "fake_sixth", "text": "Recommended elsewhere",
     "url": "https://x.com/fake_sixth/status/1866000000000000013"},
]


def dump(value):
    return json.dumps(value, ensure_ascii=False)


class CheckedItems(unittest.TestCase):
    def check_items(self, items, scope, module):
        allowed = {"url", "scope", "key", "title", "date", "part", "depth", "excerpt", "origin", "cites",
                   "clipped", "quote_omitted"}
        for item in items:
            self.assertLessEqual(set(item), allowed)
            self.assertEqual(item["scope"], scope)
            ref = module.resolve(item["url"])
            self.assertEqual((ref["url"], ref["key"]), (item["url"], item["key"]))
            for name in ("origin", "cites"):
                if name in item:
                    self.assertEqual(module.resolve(item[name])["url"], item[name])
            if "date" in item:
                self.assertRegex(item["date"], r"^\d{4}-\d{2}-\d{2}$")
            if scope == "body":
                self.assertIn(item["part"], social.PARTS)
                self.assertLessEqual(len(item["excerpt"]), social.MAX_EXCERPT)
        text = dump(items)
        for leak in LEAKS:
            self.assertNotIn(leak, text)


class SharedRulesTest(unittest.TestCase):
    def test_dates_are_plausible_beijing_days(self):
        self.assertEqual(social.day(1797436800), "2026-12-17")
        self.assertEqual(social.day(1797436800.5), "2026-12-17")
        self.assertEqual(social.day("1797436800000"), "2026-12-17")
        self.assertEqual(social.day("Wed Dec 16 20:00:00 +0000 2026"), "2026-12-17")
        self.assertEqual(social.day("2026-12-16T17:30:00Z"), "2026-12-17")
        self.assertEqual(social.day("2026-12-16T17:30:00-05:00"), "2026-12-17")
        self.assertEqual(social.day("2026-12-16"), "2026-12-16")
        for value in ("2999-01-01", "2026-02-30", "3h", "Dec 16", 0, True, None, "2004-01-01", float("inf")):
            with self.subTest(value=value):
                self.assertIsNone(social.day(value))

    def test_excerpts_mask_personal_details_and_report_clipping(self):
        text, clipped = social.excerpt("Ask u/fake_user or /u/fake_two, call (555) 123-4567, "
                                       "+44 20 7946 0958 or 555.123.4567, mail fake@example.com @fake_handle")
        self.assertFalse(clipped)
        self.assertEqual(text, "Ask ＊ or ＊, call ＊, ＊ or ＊, mail ＊ ＊")
        for keep in ("menu/tab", "r/BuyItForLife", "2026-12-17", "1.7 L, 2200 W", "model 3000-1200"):
            self.assertEqual(social.excerpt(keep)[0], keep)
        words, clipped = social.excerpt("word " * 60)
        self.assertTrue(clipped)
        self.assertTrue(words.endswith("word…"))
        self.assertLessEqual(len(words), social.MAX_EXCERPT)
        self.assertEqual(social.excerpt("长" * 200)[0], "长" * 139 + "…")
        self.assertEqual(social.excerpt("   "), (None, False))

    def test_markdown_blocks_separate_quotes_from_own_words(self):
        self.assertEqual(social.blocks(
            "> quoted line\n> continues\nMy own reply\n\n>!spoiler!< text\n* * *\n"
            "- **bold** [label](https://example.com/a?utm=1) \\*star\\*\n# Heading", markdown=True),
            [("quote", "quoted line continues"), ("text", "My own reply"), ("text", "spoiler text"),
             ("text", "bold label *star*"), ("text", "Heading")])
        self.assertEqual(social.flatten("> only a quote", markdown=True), ("", True))
        self.assertEqual(social.blocks("> not markdown\nline"), [("text", "> not markdown"), ("text", "line")])

    def test_select_keeps_author_replies_and_shallow_comments_in_page_order(self):
        entries = [{"part": "comment", "depth": 0, "n": 1}, {"part": "comment", "depth": 1, "n": 2},
                   {"part": "author_reply", "depth": 2, "n": 3}, {"part": "comment", "depth": None, "n": 4},
                   {"part": "comment", "depth": 0, "n": 5}]
        kept, dropped = social.select(entries, 3)
        self.assertEqual([e["n"] for e in kept], [1, 3, 5])
        self.assertTrue(dropped)
        self.assertEqual(social.select(entries, 5), (entries, False))

    def test_error_metadata_maps_to_codes_without_messages(self):
        def envelope(code, message, hint=None):
            return {"ok": False, "error": {"code": code, "message": message, "hint": hint, "exitCode": 1}}
        cases = [
            (envelope("COMMAND_EXEC", "HTTP 429: SearchTimeline fetch failed — rate-limited"), "RATE_LIMITED"),
            (envelope("COMMAND_EXEC", "HTTP 401: TweetDetail fetch failed — auth failed"), "NEED_LOGIN"),
            (envelope("COMMAND_EXEC", "HTTP 403: TweetDetail fetch failed — forbidden"), "ACCESS_RESTRICTED"),
            (envelope("COMMAND_EXEC", "HTTP 404: TweetDetail fetch failed — not found"), "NOT_FOUND"),
            (envelope("COMMAND_EXEC", "Reddit search returned HTTP 429.", "Reddit rate limited this request."),
             "RATE_LIMITED"),
            (envelope("EMPTY_RESULT", "Reddit post 1abc2d is not accessible (HTTP 403). returned no data"),
             "ACCESS_RESTRICTED"),
            (envelope("EMPTY_RESULT", "/comments/1abc2d.json returned no data", "Reddit returned HTTP 404."),
             "NOT_FOUND"),
            (envelope("SECURITY_BLOCK", 'Reddit blocked /search/ with its "blocked by network security" page'),
             "ACCESS_RESTRICTED"),
            (envelope("COMMAND_EXEC", "HTTP 500: Twitter server error"), None),
            (envelope("AUTH_REQUIRED", "Not logged into x.com (no ct0 cookie)"), None),
            ({"error": "TIMEOUT"}, None), ([], None), ("HTTP 429", None),
        ]
        for data, expected in cases:
            with self.subTest(data=str(data)[:60]):
                self.assertEqual(social.error_code(data), expected)
        self.assertIs(rd.error_code, social.error_code)
        self.assertIs(xa.error_code, social.error_code)


class RedditTest(CheckedItems):
    def test_routes_in_priority_order(self):
        self.assertEqual(rd.ACTIONS, ("search", "read"))
        search = rd.routes("search", {"query": "kettle died"})
        self.assertEqual([s["via"] for s in search], ["opencli", "host.websearch", "host.browser"])
        self.assertEqual(search[0]["argv"], ["opencli", "reddit", "search", "kettle died", "--limit", "10",
                                             "-f", "json"])
        self.assertEqual((search[1]["query"], search[1]["domains"]), ("kettle died", ["reddit.com"]))
        self.assertEqual(search[2]["open"], "https://www.reddit.com/search/?q=kettle%20died")
        read = rd.routes("read", {"target": POST + "kettle/kx9z1/?utm_source=share&context=3", "limit": 5})
        self.assertEqual(read[0]["argv"], ["opencli", "reddit", "read", "1abc2d", "--limit", "5", "--depth", "2",
                                           "--replies", "2", "-f", "json"])
        self.assertEqual([(s["via"], s.get("open")) for s in read], [("opencli", None), ("host.browser", POST)])
        for step in search[1:] + read[1:]:
            self.assertIn("instruction", step)
            self.assertNotIn("{limit}", step["instruction"])

    def test_targets_resolve_to_canonical_posts(self):
        cases = {
            "https://old.reddit.com/r/BuyItForLife/comments/1ABC2D/kettle/?utm_source=share#c": POST,
            POST + "kettle/kx9z1/": POST,
            POST + "comment/kx9z1/?context=3": POST,
            "https://reddit.com/r/BuyItForLife/comments/1abc2d": POST,
            "https://redd.it/1abc2d": "https://www.reddit.com/comments/1abc2d/",
            "https://www.reddit.com/gallery/1abc2d": "https://www.reddit.com/comments/1abc2d/",
            "https://www.reddit.com/user/fake_user/comments/1abc2d/title/": "https://www.reddit.com/comments/1abc2d/",
            "https://www.reddit.com/r/u_fake_user/comments/1abc2d/title/": "https://www.reddit.com/comments/1abc2d/",
            "t3_1abc2d": "https://www.reddit.com/comments/1abc2d/",
        }
        for value, url in cases.items():
            with self.subTest(value=value):
                ref = rd.resolve(value)
                self.assertEqual((ref["url"], ref["key"]), (url, "reddit:post:1abc2d"))
                self.assertEqual(rd.resolve(ref["url"]), ref)
                self.assertNotIn("fake_user", dump(ref))

    def test_unsafe_or_inapplicable_params_raise(self):
        bad = [
            ("comment", {"query": "kettle"}), ("search", {}), ("search", {"query": "k"}),
            ("search", {"query": "-h kettle"}), ("search", {"query": " kettle"}), ("search", {"query": "a\nb"}),
            ("search", {"query": "kettle author:fake_user"}), ("search", {"query": "kettle u/fake_user"}),
            ("search", {"query": "kettle @fake_user"}), ("search", {"query": "call (555) 123-4567"}),
            ("search", {"query": "kettle https://example.com"}), ("search", {"query": "kettle", "limit": 26}),
            ("search", {"query": "kettle", "limit": True}), ("search", {"query": "kettle", "target": POST}),
            ("read", {"target": POST, "limit": 31}), ("read", {"target": POST, "query": "kettle"}),
            ("read", {"target": "1abc2d"}), ("read", {"target": "http://www.reddit.com/r/a/comments/1abc2d/"}),
            ("read", {"target": "https://user:pw@www.reddit.com/r/a/comments/1abc2d/"}),
            ("read", {"target": "https://www.reddit.com:8443/r/a/comments/1abc2d/"}),
            ("read", {"target": "https://www.reddit.com.evil.example/r/a/comments/1abc2d/"}),
            ("read", {"target": "https://evilreddit.com/r/a/comments/1abc2d/"}),
            ("read", {"target": "https://www.reddit.com/r/BuyItForLife/s/AbCdEf123"}),
            ("read", {"target": "https://www.reddit.com/r/BuyItForLife/"}),
            ("read", {"target": "https://www.reddit.com/user/fake_user/"}),
            ("read", {"target": "https://www.reddit.com/search/?q=kettle"}),
            ("read", {"target": POST + "slug/kx9z1/extra/"}), ("read", {"target": "https://redd.it/a/b"}),
            ("read", {"target": "https://www.reddit.com/r/a b/comments/1abc2d/"}),
        ]
        for action, params in bad:
            with self.subTest(action=action, params=params), self.assertRaises(ValueError):
                rd.routes(action, params)

    def test_opencli_search_keeps_summaries_only(self):
        items, missing = rd.parse("search", {"query": "kettle died"}, REDDIT_SEARCH, "opencli")
        self.assertEqual(missing, ["original_url"])
        self.assertEqual(items, [
            {"url": POST, "scope": "summary", "key": "reddit:post:1abc2d", "title": "Kettle died after two years",
             "date": "2026-12-17", "excerpt": "Mine stopped heating at month 25. Email ＊"},
            {"url": OTHER_POST, "scope": "summary", "key": "reddit:post:1abc2e", "title": "Crossposted kettle thread",
             "date": "2026-12-17", "cites": POST},
            {"url": "https://www.reddit.com/comments/1abc2g/", "scope": "summary", "key": "reddit:post:1abc2g",
             "title": "Removed post"}])
        self.check_items(items, "summary", rd)
        self.assertEqual(len(rd.parse("search", {"query": "kettle died", "limit": 1}, REDDIT_SEARCH,
                                      "opencli")[0]), 1)

    def test_opencli_read_separates_post_quotes_and_comments(self):
        items, missing = rd.parse("read", {"target": POST}, REDDIT_READ, "opencli")
        self.assertEqual(missing, ["date", "full_text", "comments"])
        self.check_items(items, "body", rd)
        self.assertTrue(all(i["title"] == "Kettle died after two years" for i in items))
        brief = [(i["part"], i.get("depth"), i["excerpt"], i.get("clipped", False), i.get("quote_omitted", False))
                 for i in items]
        self.assertEqual(brief[:4], [
            ("post", None, "It stopped heating at month 25, just after the warranty ended.", False, False),
            ("quote", None, "Expected lifetime is five years according to the box", False, False),
            ("post", None, "Update: support offered a discount code.", False, False),
            ("post", None, "Contact me: ＊ or ＊", False, False)])
        self.assertEqual(brief[4][:2], ("post", None))
        self.assertTrue(brief[4][3])
        self.assertTrue(brief[4][2].startswith("Descaling every month"))
        self.assertEqual(brief[5:], [
            ("comment", 0, "Same model, still fine after three years of daily use.", False, True),
            ("author_reply", 1, "Mine was the 1.7 L version. Bought it in 2024.", False, False),
            ("comment", 0, "Descaling monthly fixed mine.", False, False)])
        self.assertNotIn("Sixth paragraph", dump(items))
        kept = rd.parse("read", {"target": POST, "limit": 1}, REDDIT_READ, "opencli")[0]
        self.assertEqual([i["part"] for i in kept if i["part"] in social.DISCUSSION], ["author_reply"])

    def test_comment_coverage_is_only_complete_without_more_markers(self):
        rows = [reddit_row(text="Title\n\nBody"), {"type": "L0", "author": "fake_user_a", "text": "One"}]
        self.assertEqual(rd.parse("read", {"target": POST}, rows, "opencli")[1], ["date"])
        notice = rows + [{"type": "NOTICE", "author": "", "text": "[partial: /api/morechildren was rate limited]"}]
        self.assertIn("comments", rd.parse("read", {"target": POST}, notice, "opencli")[1])
        self.assertIn("comments", rd.parse("read", {"target": POST, "limit": 1},
                                           rows + [rows[1]], "opencli")[1])

    def test_link_media_crosspost_and_removed_posts_keep_their_title(self):
        target = {"target": OTHER_POST}
        cases = [
            (reddit_row(text="Teardown of the base\nhttps://example.com/teardown?utm_source=reddit", post_hint="link",
                        url_overridden_by_dest="https://example.com/teardown?utm_source=reddit"),
             ["body", "date", "link"], None),
            (reddit_row(text="Scale after one year\nhttps://i.redd.it/fake.jpg", post_hint="image",
                        url_overridden_by_dest="https://i.redd.it/fake.jpg"), ["body", "date", "media"], None),
            (reddit_row(text="Gallery\nhttps://www.reddit.com/gallery/1abc2e",
                        gallery_urls=["https://preview.redd.it/fake.jpg"],
                        url_overridden_by_dest="https://www.reddit.com/gallery/1abc2e"), ["body", "date", "media"], None),
            (reddit_row(text="Look at this thread\n/r/BuyItForLife/comments/1abc2d/kettle/",
                        url_overridden_by_dest="/r/BuyItForLife/comments/1abc2d/kettle/"), ["body", "date", "link"], POST),
            (reddit_row(text="Removed post\n\n[removed]"), ["body", "date"], None),
        ]
        for row, missing, cites in cases:
            with self.subTest(text=row["text"][:20]):
                items, got = rd.parse("read", target, [row], "opencli")
                self.assertEqual(got, missing)
                self.assertEqual([(i["part"], i["excerpt"], i.get("cites")) for i in items],
                                 [("post", row["text"].split("\n")[0], cites)])
                self.check_items(items, "body", rd)

    def test_malformed_tool_output_raises_and_errors_never_read_as_results(self):
        for rows in ([], [{"type": "L0", "author": "a", "text": "x"}], [reddit_row(text=None)],
                     [reddit_row(text="T"), {"type": "X1", "author": "a", "text": "x"}],
                     [reddit_row(text="T"), {"type": "L0", "author": "a", "text": 3}]):
            with self.subTest(rows=str(rows)[:40]), self.assertRaises(ValueError):
                rd.parse("read", {"target": POST}, rows, "opencli")
        for data in ({"ok": False, "error": {"code": "AUTH_REQUIRED"}}, {"error": "x"}, "rows", [1]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                rd.parse("search", {"query": "kettle died"}, data, "opencli")
        with self.assertRaises(ValueError):
            rd.parse("read", {"target": POST}, REDDIT_READ, "host.websearch")

    def test_browser_material_checks_page_and_coverage(self):
        page = {"url": POST + "kettle/?utm_source=share", "title": "Kettle died", "date": "2026-11-02",
                "excerpts": ["It stopped heating at month 25.", {"part": "comment", "text": "Mine too", "depth": 0},
                             {"part": "comment", "text": "Mine too", "depth": 0}],
                "read": ["comments"], "unread": ["link"]}
        items, missing = rd.parse("read", {"target": POST}, page, "host.browser")
        self.assertEqual(missing, ["full_text", "link"])
        self.assertEqual([(i["part"], i.get("date")) for i in items], [("post", "2026-11-02"), ("comment", None)])
        self.check_items(items, "body", rd)
        self.assertEqual(rd.parse("read", {"target": POST}, {"url": POST}, "manual"),
                         ([], ["body", "title", "date", "full_text", "comments"]))
        bad = [
            {"url": OTHER_POST, "excerpts": ["x"]}, {"excerpts": ["x"]}, {"url": POST, "author": "fake_user"},
            {"url": POST, "excerpts": ["长" * 141]}, {"url": POST, "excerpts": [""]},
            {"url": POST, "excerpts": [{"part": "upvotes", "text": "x"}]},
            {"url": POST, "excerpts": [{"text": "x", "score": 5}]},
            {"url": POST, "excerpts": [{"part": "post", "text": "x", "depth": 0}]},
            {"url": POST, "excerpts": [{"part": "comment", "text": "x", "depth": -1}]},
            {"url": POST, "excerpts": [{"part": "quote", "text": "x", "origin": "https://example.com/a"}]},
            {"url": POST, "excerpts": [{"part": "comment", "text": "x"}] * 11},
            {"url": POST, "excerpts": ["x"] * 11}, {"url": POST, "read": ["everything"]},
            {"url": POST, "unread": ["comments"]}, {"url": POST, "title": 3}, "body text",
        ]
        for material in bad:
            with self.subTest(material=str(material)[:60]), self.assertRaises(ValueError):
                rd.parse("read", {"target": POST}, material, "host.browser")

    def test_web_and_pasted_search_results(self):
        material = {"items": [
            {"url": POST + "kettle/kx9z1/?utm_source=share", "title": "Kettle died", "excerpt": "Mine too",
             "date": "2026-11-02"},
            {"url": "https://www.reddit.com/r/BuyItForLife/", "title": "Community page"},
            {"url": POST, "title": "Duplicate"}], "truncated": True}
        items, missing = rd.parse("search", {"query": "kettle died"}, material, "host.websearch")
        self.assertEqual(items, [{"url": POST, "scope": "summary", "key": "reddit:post:1abc2d",
                                  "title": "Kettle died", "date": "2026-11-02", "excerpt": "Mine too"}])
        self.assertEqual(missing, ["original_url", "results"])
        with self.assertRaises(ValueError):
            rd.parse("search", {"query": "kettle died"}, [{"url": POST, "author": "fake_user"}], "manual")


class XTest(CheckedItems):
    def test_routes_in_priority_order(self):
        search = xa.routes("search", {"query": "kettle warranty", "limit": 5})
        self.assertEqual([s["via"] for s in search], ["opencli", "host.websearch", "host.browser"])
        self.assertEqual(search[0]["argv"], ["opencli", "twitter", "search", "kettle warranty", "--limit", "5",
                                             "-f", "json"])
        self.assertEqual((search[1]["query"], search[1]["domains"]), ("kettle warranty", ["x.com", "twitter.com"]))
        self.assertEqual(search[2]["open"], "https://x.com/search?q=kettle%20warranty&src=typed_query")
        read = xa.routes("read", {"target": "https://twitter.com/fake_handle/status/" + TWEET_ID + "/photo/1?s=20"})
        self.assertEqual(read[0]["argv"], ["opencli", "twitter", "thread", TWEET_ID, "--limit", "100", "-f", "json"])
        self.assertEqual(read[1]["open"], TWEET)
        self.assertNotIn("fake_handle", dump(read))

    def test_targets_and_queries(self):
        for value in ("https://x.com/fake_handle/status/" + TWEET_ID, "https://www.twitter.com/a/statuses/" + TWEET_ID,
                      "https://mobile.twitter.com/a/status/" + TWEET_ID + "/video/1", TWEET + "?s=20&t=abc#m",
                      "https://x.com/i/web/status/" + TWEET_ID, TWEET + "/"):
            with self.subTest(value=value):
                ref = xa.resolve(value)
                self.assertEqual((ref["url"], ref["key"]), (TWEET, "x:status:" + TWEET_ID))
                self.assertEqual(xa.resolve(ref["url"]), ref)
        bad_targets = ["https://t.co/AbC123", "https://x.com/i/article/1866000000000000001", "https://x.com/fake_handle",
                       "https://x.com/search?q=kettle", "http://x.com/i/status/1", "https://x.com.evil.example/i/status/1",
                       "https://user@x.com/i/status/1", "https://x.com:444/i/status/1", "https://x.com/i/status/012",
                       "https://x.com/a/status/1/analytics", "https://x.com/i/lists/1", "1866000000000000001",
                       "https://x.com/a_name_longer_than_15/status/1"]
        for value in bad_targets:
            with self.subTest(value=value), self.assertRaises(ValueError):
                xa.routes("read", {"target": value})
        for query in ("kettle from:fake_handle", "kettle to:brand", "(kettle -from:x)", "kettle filter:follows",
                      "kettle near:London", "kettle geocode:1,2,3km", "kettle list:1", "@brand kettle", "k"):
            with self.subTest(query=query), self.assertRaises(ValueError):
                xa.routes("search", {"query": query})
        self.assertEqual(xa.routes("search", {"query": "kettle lang:en since:2026-01-01"})[0]["argv"][3],
                         "kettle lang:en since:2026-01-01")

    def test_opencli_search_drops_reposts_and_profiles(self):
        items, missing = xa.parse("search", {"query": "kettle warranty"}, X_SEARCH, "opencli")
        self.assertEqual(items, [{"url": TWEET, "scope": "summary", "key": "x:status:" + TWEET_ID, "date": "2026-12-16",
                                  "excerpt": "Mine broke after 3 months", "cites": QUOTED}])
        self.assertEqual(missing, ["original_url", "paging"])
        self.check_items(items, "summary", xa)
        rows = [dict(X_SEARCH["data"][0], id=str(1866000000000000010 + i),
                     url="https://x.com/i/status/" + str(1866000000000000010 + i)) for i in range(3)]
        self.assertEqual(xa.parse("search", {"query": "kettle warranty", "limit": 3}, rows, "opencli")[1], [])

    def test_opencli_thread_labels_every_excerpt(self):
        items, missing = xa.parse("read", {"target": "https://x.com/whoever/status/" + TWEET_ID}, X_THREAD, "opencli")
        self.assertEqual(missing, ["media", "link", "comments"])
        self.check_items(items, "body", xa)
        self.assertEqual([(i["part"], i.get("depth"), i["excerpt"], i.get("origin"), i.get("date")) for i in items], [
            ("post", None, "Mine broke after 3 months.", None, "2026-12-16"),
            ("post", None, "Warranty refused.", None, "2026-12-16"),
            ("quote", None, "Our X100 has a two-year warranty", QUOTED, "2026-12-14"),
            ("parent", None, "Anyone tried the X100 kettle?", "https://x.com/i/status/1866000000000000000", "2026-12-15"),
            ("author_reply", 0, "Update: replaced under consumer law.", "https://x.com/i/status/1866000000000000002",
             "2026-12-17"),
            ("comment", 0, "Same, call ＊", "https://x.com/i/status/1866000000000000003", "2026-12-17"),
            ("comment", 1, "Disagree, mine is fine.", "https://x.com/i/status/1866000000000000004", "2026-12-17")])
        for untraceable in ("Reply to a hidden reply", "Mismatched link", "Recommended elsewhere"):
            self.assertNotIn(untraceable, dump(items))
        self.assertEqual(items[0]["cites"], QUOTED)
        kept = xa.parse("read", {"target": TWEET, "limit": 2}, X_THREAD, "opencli")[0]
        self.assertEqual([i["excerpt"] for i in kept if i["part"] in social.DISCUSSION],
                         ["Update: replaced under consumer law.", "Same, call ＊"])

    def test_thread_without_the_target_or_its_parent(self):
        others = [row for row in X_THREAD if row["id"] != TWEET_ID]
        self.assertEqual(xa.parse("read", {"target": TWEET}, others, "opencli"), ([], ["body"]))
        moved = copy.deepcopy(X_THREAD)
        moved[1]["url"] = "https://x.com/fake_handle/status/1866000000000000009"
        self.assertEqual(xa.parse("read", {"target": TWEET}, moved, "opencli"), ([], ["body"]))
        orphan = copy.deepcopy(X_THREAD[1:2])
        del orphan[0]["quoted_tweet"], orphan[0]["card"]
        orphan[0].update(has_media=False, created_at="")
        items, missing = xa.parse("read", {"target": TWEET}, orphan, "opencli")
        self.assertEqual(missing, ["date", "parent", "comments"])
        self.assertEqual([i["part"] for i in items], ["post", "post"])

    def test_browser_material_and_search_material(self):
        page = {"url": "https://x.com/fake_handle/status/" + TWEET_ID + "?s=20", "title": "Fake Name on X",
                "date": "2026-12-16", "read": ["full_text", "comments"],
                "excerpts": ["Mine broke after 3 months.",
                             {"part": "quote", "text": "Two-year warranty", "origin": QUOTED + "?s=20", "date": "2026-12-14"},
                             {"part": "comment", "text": "Same here", "depth": 0,
                              "origin": "https://x.com/fake_other/status/1866000000000000003"}]}
        items, missing = xa.parse("read", {"target": TWEET}, page, "host.browser")
        self.assertEqual(missing, [])
        self.assertEqual([(i["part"], i.get("origin")) for i in items],
                         [("post", None), ("quote", QUOTED), ("comment", "https://x.com/i/status/1866000000000000003")])
        self.assertNotIn("Fake Name", dump(items))
        self.check_items(items, "body", xa)
        with self.assertRaises(ValueError):
            xa.parse("read", {"target": TWEET}, dict(page, excerpts=[{"part": "comment", "text": "x",
                                                                       "origin": POST}]), "host.browser")
        material = {"items": [{"url": "https://twitter.com/fake_handle/status/" + TWEET_ID + "?s=20",
                               "title": "Fake Name on X: \"Mine broke\" / X",
                               "excerpt": "Fake Name (@fake_handle) on X: \"Mine broke after 3 months\" / X",
                               "date": "2026-12-16"},
                              {"url": "https://x.com/fake_handle", "excerpt": "profile"}], "truncated": False}
        items, missing = xa.parse("search", {"query": "kettle warranty"}, material, "host.websearch")
        self.assertEqual(items, [{"url": TWEET, "scope": "summary", "key": "x:status:" + TWEET_ID, "date": "2026-12-16",
                                  "excerpt": "\"Mine broke after 3 months\""}])
        self.assertEqual(missing, ["original_url"])


class PlatformBoundaryTest(unittest.TestCase):
    """The common receipt boundary, with both sources added to the registry for the test only."""

    def setUp(self):
        sources = platforms.SOURCES + tuple(s for s in ("reddit", "x") if s not in platforms.SOURCES)
        patcher = mock.patch.object(platforms, "SOURCES", sources)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_receipts_round_trip_with_canonical_targets(self):
        target = POST + "kettle/kx9z1/?utm_source=share&context=3"
        receipts = [
            platforms.normalize("reddit", "read", {"target": target}, "opencli", {"ok": True, "data": REDDIT_READ}),
            platforms.normalize("reddit", "search", {"query": "kettle died", "limit": 10}, "opencli", REDDIT_SEARCH),
            platforms.normalize("x", "read", {"target": "https://x.com/a/status/" + TWEET_ID + "?s=20", "limit": 5},
                                "opencli", X_THREAD),
            platforms.normalize("x", "search", {"query": "kettle warranty", "limit": 10}, "opencli", X_SEARCH),
            platforms.normalize("reddit", "read", {"target": target}, "host.browser",
                                {"url": POST, "title": "Kettle died", "date": "2026-11-02",
                                 "excerpts": ["It stopped heating."], "read": ["full_text", "comments"]}),
        ]
        self.assertEqual([r["status"] for r in receipts], ["partial", "partial", "partial", "partial", "ok"])
        self.assertEqual(receipts[0]["input"], {"target": POST})
        self.assertEqual(receipts[2]["input"], {"target": TWEET, "limit": 5})
        for receipt in receipts:
            platforms.validate_result(copy.deepcopy(receipt))
            for leak in LEAKS:
                self.assertNotIn(leak, dump(receipt))
        forged = copy.deepcopy(receipts[0])
        forged["items"][0]["url"] += "?utm_source=share"
        other = copy.deepcopy(receipts[2])
        other["items"][0].update(key="x:status:1866000000000000003", url="https://x.com/i/status/1866000000000000003")
        card = copy.deepcopy(receipts[1])
        card["items"][0]["scope"] = "card"
        for receipt in (forged, other, card):
            with self.assertRaises(ValueError):
                platforms.validate_result(receipt)

    def test_blocks_failures_and_empty_results_stay_distinct(self):
        def envelope(code, message, exit_code=1):
            return {"ok": False, "error": {"code": code, "message": message + " SECRET", "exitCode": exit_code}}
        search = {"query": "kettle warranty", "limit": 10}
        cases = [
            ("x", envelope("COMMAND_EXEC", "HTTP 429: SearchTimeline fetch failed"), 1, "blocked", "RATE_LIMITED"),
            ("x", envelope("AUTH_REQUIRED", "Not logged into x.com", 77), 77, "blocked", "NEED_LOGIN"),
            ("x", envelope("COMMAND_EXEC", "HTTP 404: SearchTimeline fetch failed"), 1, "failed", "NOT_FOUND"),
            ("reddit", envelope("SECURITY_BLOCK", "blocked by network security"), 1, "blocked", "ACCESS_RESTRICTED"),
            ("reddit", envelope("RATE_LIMITED", "Reddit rate limited /search/", 75), 75, "blocked", "RATE_LIMITED"),
            ("reddit", envelope("BROWSER_CONNECT", "no extension", 69), 69, "failed", "TOOL_UNAVAILABLE"),
            ("reddit", {"ok": True, "data": []}, 0, "failed", "NO_CONTENT"),
        ]
        for source, data, rc, status, code in cases:
            with self.subTest(source=source, code=code):
                r = platforms.normalize(source, "search", search, "opencli", data, exit_code=rc)
                self.assertEqual((r["status"], r["error"]), (status, {"code": code}))
                self.assertNotIn("SECRET", dump(r))
                platforms.validate_result(r)
        private = envelope("EMPTY_RESULT", "Reddit post 1abc2d is not accessible (HTTP 403). returned no data", 66)
        r = platforms.normalize("reddit", "read", {"target": POST}, "opencli", private, exit_code=66)
        self.assertEqual((r["status"], r["error"]), ("blocked", {"code": "ACCESS_RESTRICTED"}))
        for via in ("host.browser", "manual"):
            r = platforms.normalize("x", "search", search, via, {"empty": True})
            self.assertEqual(r["status"], "empty")
            platforms.validate_result(r)
        r = platforms.normalize("x", "read", {"target": TWEET}, "opencli", X_THREAD[:1])
        self.assertEqual((r["status"], r["error"], r["missing"]), ("failed", {"code": "NO_CONTENT"}, ["body"]))

    def test_plans_only_offer_declared_read_paths(self):
        with mock.patch.object(platforms.subprocess, "run", side_effect=AssertionError("unexpected tool")):
            plan = platforms.plan("reddit", "search", {"query": "kettle died"}, ["host.websearch"])
            self.assertEqual([s["via"] for s in plan["steps"]], ["host.websearch"])
            self.assertEqual(platforms.plan("x", "read", {"target": TWEET}, ["host.vision"])["unavailable"], "NO_ROUTE")
            for source, target in (("reddit", POST), ("x", TWEET)):
                for via in ("host.browser", "manual", "host.websearch"):
                    with self.assertRaises(ValueError):
                        platforms.execute(source, "read", {"target": target}, via)
                with self.assertRaises(ValueError):
                    platforms.normalize(source, "read", {"target": target}, "host.websearch", {})
        commands = {("reddit", "search"): ["opencli", "reddit", "search"], ("reddit", "read"): ["opencli", "reddit", "read"],
                    ("x", "search"): ["opencli", "twitter", "search"], ("x", "read"): ["opencli", "twitter", "thread"]}
        targets = {"reddit": POST, "x": TWEET}
        for (source, action), command in commands.items():
            module = platforms.adapter(source)
            self.assertFalse(hasattr(module, "item_id"))
            self.assertEqual(module.ACTIONS, ("search", "read"))
            params = {"query": "kettle"} if action == "search" else {"target": targets[source]}
            argv = module.routes(action, params)[0]["argv"]
            self.assertEqual((argv[:3], argv[-2:]), (command, ["-f", "json"]))
            self.assertNotIn("--expand-more", argv)


class OfflineTest(unittest.TestCase):
    def test_adapters_stay_offline_and_import_only(self):
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network")):
            rd.parse("read", {"target": POST}, REDDIT_READ, "opencli")
            xa.parse("read", {"target": TWEET}, X_THREAD, "opencli")
        for module in (rd, xa, social):
            source = Path(module.__file__).read_text(encoding="utf-8")
            self.assertNotRegex(source, r"sys\.path|argparse|subprocess|__main__|urlopen|socket|import os")
        for module in (rd, xa):
            self.assertEqual(set(module.VIAS), set(module.ACTIONS))
            self.assertTrue(all(set(module.VIAS[a]) <= set(module.READERS[a]) for a in module.ACTIONS))

    def test_guides_have_valid_examples(self):
        for module, name in ((rd, "reddit"), (xa, "x")):
            guide = (ROOT / "sources" / name / "hosts.md").read_text(encoding="utf-8")
            search, read = [json.loads(b) for b in re.findall(r"```json\n(.*?)```", guide, re.S)]
            with self.subTest(source=name):
                target = module.resolve(read["url"])["url"]
                items, missing = module.parse("read", {"target": target}, read, "host.browser")
                self.assertTrue(items)
                self.assertNotIn("body", missing)
                self.assertEqual(module.parse("search", {"query": "kettle"}, search, "host.websearch")[0][0]["key"],
                                 module.resolve(search["items"][0]["url"])["key"])
                self.assertIn(f"agent.py source {name} route", guide)


if __name__ == "__main__":
    unittest.main()
