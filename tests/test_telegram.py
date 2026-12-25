"""Offline replay of invented search-group updates and post pages. No token, group or post is real."""

from copy import deepcopy
import io
import json
import os
import time
import unittest
from unittest.mock import patch
import urllib.error

from core import platforms
from sources.telegram import adapter, reader

CHAT, TOKEN = -1001234567890, "123456:" + "A" * 35
Q = "城市树冠"
USER = {"id": 1, "is_bot": False}


def bot(name):
    return {"id": 2, "is_bot": True, "username": name}


def message(number, sender, text, *, reply=None, kind="message", chat=CHAT, links=(), more=False, **extra):
    """links pairs a visible label with its address. Offsets are counted the way Telegram does."""
    entities = []
    for label, url in links:
        before = text[:text.index(label)]
        entities.append({"type": "text_link", "offset": len(before.encode("utf-16-le")) // 2,
                         "length": len(label.encode("utf-16-le")) // 2, "url": url})
    out = {"message_id": number, "from": sender, "chat": {"id": chat}, "date": int(time.time()) - 60,
           "text": text, "entities": entities, **extra}
    if reply:
        out["reply_to_message"] = {"message_id": reply}
    if more:
        out["reply_markup"] = {"inline_keyboard": [[{"text": "群组"}, {"text": "➡️下一页"}]]}
    return {"update_id": number, kind: out}


ASK = message(10, USER, f" {Q} ")
KUAI = message(11, bot("kuai"), "🥇顶部推广\n🏞 树冠降温😀记录\n👥 园艺交流 3k\n📢 小程序推广\n热搜：甲 乙", reply=10, more=True, links=[
    ("顶部推广", "https://t.me/example_ad"), ("树冠降温😀记录", "https://t.me/Example_One/7?single"),
    ("园艺交流", "https://t.me/example_group"), ("小程序推广", "https://t.me/ExampleMiniBot/community"),
    ("甲", "http://t.me/kuai?start=query_a"), ("乙", "http://t.me/kuai?start=query_b")])
SOSO = message(12, bot("soso"), "赞助商: 某平台\n\n关键词：城市树冠\n\n💎 顶部推广\n🖼 树冠降温长标题..\n📢 绿化频道 2.5 K\n✅ 尾部推广",
               reply=10, links=[
    ("某平台", "https://t.me/+invite"), ("顶部推广", "https://t.me/example_ad"),
    ("树冠降温长标题..", "https://t.me/example_one/7"), ("绿化频道", "https://t.me/example_green"),
    ("尾部推广", "https://t.me/example_tail")])
PAGE = """<div class="tgme_widget_message"><a class="tgme_widget_message_owner_name">示例作者</a>
<div class="tgme_widget_message_forwarded_from accent_color">Forwarded from
<a class="tgme_widget_message_forwarded_from_name" href="https://t.me/example_origin/3">来源</a></div>
<div class="tgme_widget_message_text js-message_reply_text">被回复的内容</div>
<a class="tgme_widget_message_photo_wrap 1 2" href="#"><div style="x"></div></a>
<div class="tgme_widget_message_text js-message_text" dir="auto"><i class="emoji"><b>🌳</b></i> <b>树冠</b><br/>
降温 2 度，联系 @example_person<br/><div>引用<img src="x"></div><a href="https://example.org/a?id=1&utm_source=x">原文</a>
<a href="?q=%23tag">#tag</a><a href="https://t.me/example_bot?start=1">机器人</a></div>
<div class="tgme_widget_message_footer">1.2K views <time datetime="2026-12-20T01:02:03+00:00">x</time></div></div>"""


class TelegramTest(unittest.TestCase):
    def search(self, *polls, **params):
        """Each poll is a list of updates or an error code. The last one repeats."""
        polls = [(None, p) if isinstance(p, str) else (p, None) for p in polls]
        with patch.object(reader, "setting", return_value=(TOKEN, CHAT)), patch.object(reader, "PAUSE", 0), \
                patch.object(reader, "WAIT", 0.02), \
                patch.object(reader.BotInbox, "_updates",
                             side_effect=lambda token: polls.pop(0) if len(polls) > 1 else polls[0]):
            out = platforms.execute("telegram", "search", {"query": Q, **params}, "telegram-bot")
        self.assertNotIn(TOKEN, json.dumps(out))
        return platforms.validate_result(out)

    def test_ads_are_dropped_and_two_bots_are_merged(self):
        out = self.search([ASK, KUAI, SOSO])
        self.assertEqual([(i["url"], i["kind"], i["title"], i["found_by"]) for i in out["items"]], [
            ("https://t.me/Example_One/7", "post", "树冠降温😀记录", ["快搜", "SOSO"]),
            ("https://t.me/example_group", "group", "园艺交流", ["快搜"]),
            ("https://t.me/example_green", "channel", "绿化频道", ["SOSO"])])
        self.assertEqual(out["collected"]["engines"], ["快搜", "SOSO"])
        self.assertEqual(out["collected"]["ads_dropped"], 5)
        self.assertEqual((out["status"], out["missing"], out["coverage"]["stop_reason"]),
                         ("partial", ["search"], "tool_limit"))
        out = self.search([ASK, KUAI, SOSO], limit=1)
        self.assertEqual((len(out["items"]), out["coverage"]["stop_reason"]), (1, "user_limit"))
        out = self.search([ASK, SOSO])
        self.assertEqual((out["status"], out["coverage"]["stop_reason"]), ("ok", "unknown"))

    def test_a_page_turn_adds_to_the_same_reply(self):
        turned = message(11, bot("kuai"), "🏞 第二页", kind="edited_message", links=[("第二页", "https://t.me/example_two/8")])
        out = self.search([ASK, KUAI, turned])
        self.assertEqual([i["title"] for i in out["items"]], ["树冠降温😀记录", "园艺交流", "第二页"])
        self.assertEqual(out["status"], "ok")  # The last page has no next button.
        turned["edited_message"]["reply_markup"] = {"inline_keyboard": [[{"text": "⏮️"}, {"text": "➡️"}]]}
        self.assertEqual(self.search([ASK, KUAI, turned])["missing"], ["search"])

    def test_only_trusted_replies_to_the_users_own_message_count(self):
        row = {"links": [("假结果", "https://t.me/example_fake/1")], "reply": 10}
        noise = [message(21, bot("kuai_fake"), "🏞 假结果", **row), message(22, USER, "🏞 假结果", **row),
                 message(23, bot("kuai"), "🏞 假结果", **{**row, "reply": 9}),
                 message(24, bot("kuai"), "🏞 假结果", chat=-1009, **row), {"update_id": 25, "my_chat_member": {}}]
        out = self.search([ASK, *noise])
        self.assertEqual((out["status"], out["error"]["code"]), ("failed", "NO_CONTENT"))
        for asked in ([], [message(10, USER, Q + "吗")], [message(10, bot("example"), Q)], [message(10, USER, Q, chat=-1009)]):
            out = self.search([*asked, KUAI])
            self.assertEqual((out["status"], out["error"]["code"], out["via"]), ("not_attempted", "SKIPPED", []))
        anonymous = message(10, bot("GroupAnonymousBot"), Q, sender_chat={"id": CHAT})
        self.assertEqual(self.search([anonymous, SOSO])["status"], "ok")

    def test_waits_through_a_dropped_connection_but_not_through_a_refusal(self):
        self.assertEqual(self.search("TIMEOUT", [ASK], [ASK, SOSO])["status"], "ok")
        self.assertEqual(self.search("TIMEOUT")["error"]["code"], "TIMEOUT")
        for code in ("RATE_LIMITED", "NEED_LOGIN"):
            self.assertEqual(self.search(code, [ASK, SOSO])["status"], "blocked")

    def test_token_stays_inside_the_reader(self):
        with patch.dict(os.environ, {reader.ENV: ""}):
            out = platforms.execute("telegram", "search", {"query": Q}, "telegram-bot")
            self.assertEqual(out["error"]["code"], "TOOL_UNAVAILABLE")
        for value in (TOKEN, f"{TOKEN} 123", f"{TOKEN} {CHAT} x", "x " + str(CHAT)):
            with patch.dict(os.environ, {reader.ENV: value}):
                self.assertIsNone(reader.setting())
        with patch.dict(os.environ, {reader.ENV: f"{TOKEN} {CHAT}\n"}):
            self.assertEqual(reader.setting(), (TOKEN, CHAT))
            for status, code in ((401, "NEED_LOGIN"), (404, "NEED_LOGIN"), (429, "RATE_LIMITED"), (302, "TOOL_ERROR")):
                def refuse(_, request, timeout):
                    self.assertIn(TOKEN, request.full_url)
                    self.assertEqual(json.loads(request.data)["offset"], -100)  # Never confirms updates.
                    raise urllib.error.HTTPError(request.full_url, status, TOKEN, {}, io.BytesIO(TOKEN.encode()))
                with patch.object(reader.urllib.request.OpenerDirector, "open", refuse):
                    out = platforms.execute("telegram", "search", {"query": Q}, "telegram-bot")
                self.assertEqual(out["error"]["code"], code)
                self.assertNotIn(TOKEN, json.dumps(out))
        self.assertIsNone(reader._NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.org"))

    def read(self, page, target="https://t.me/s/example_one/7?single"):
        with patch.object(reader, "_get", return_value=page) as get:
            out = platforms.execute("telegram", "read", {"target": target}, "telegram-web")
        get.assert_called_once_with("https://t.me/example_one/7?embed=1&mode=tme")
        return platforms.validate_result(out)

    def test_read_one_public_post(self):
        out = self.read((PAGE.encode(), None))
        item, = out["items"]
        self.assertEqual(item, {"key": "telegram:example_one/7", "url": "https://t.me/example_one/7", "scope": "body",
                                "text": "🌳 树冠\n降温 2 度，联系 ＊\n引用原文\n#tag机器人", "date": "2026-12-20T01:02:03+00:00",
                                "links": ["https://example.org/a?id=1"], "origin": "https://t.me/example_origin/3"})
        self.assertEqual((out["status"], out["missing"]), ("partial", ["media"]))
        long = self.read((PAGE.replace("降温", "长" * 5000).encode(), None))
        self.assertEqual((len(long["items"][0]["text"]), long["missing"]), (adapter.MAX_BODY, ["media", "full_text"]))
        for text, code in (("Post not found", "NOT_FOUND"), ("Please open Telegram", "NO_CONTENT")):
            page = f'<div class="tgme_widget_message_error" dir="auto">{text}</div>'.encode()
            self.assertEqual(self.read((page, None))["error"]["code"], code)
        self.assertEqual(self.read((None, "RATE_LIMITED"))["status"], "blocked")

    def test_links_and_receipts_are_checked(self):
        for url in ("https://t.me/+abcdefgh", "https://t.me/joinchat/x", "https://t.me/c/123/4", "https://t.me/example_bot",
                    "https://t.me/example?start=1", "https://example.org/a/1", "https://t.me.example.org/abcd/1", None):
            with self.assertRaises(ValueError, msg=url):
                adapter.resolve(url)
        self.assertEqual(adapter.resolve("https://t.me/example_topic/12/34")["url"], "https://t.me/example_topic/34")
        for params in ({"target": "https://t.me/example_one"}, {"target": "https://t.me/example_one/7", "limit": 1}):
            with self.assertRaises(ValueError):
                adapter.routes("read", params)
        for query in ("token=abc", "@example_person", "13800000000"):
            with self.assertRaises(ValueError):
                adapter.routes("search", {"query": query})
        good = self.search([ASK, KUAI, SOSO])
        for change in (lambda r: r["items"][0].update(url="https://t.me/example_one/8"),
                       lambda r: r["items"][0].update(title="联系 @example_person"),
                       lambda r: r["items"][0].update(note="x"), lambda r: r["items"].append(r["items"][0]),
                       lambda r: r["items"][1].update(kind="post"), lambda r: r["items"][0].update(found_by=["x"]),
                       lambda r: r["collected"].update(chat=CHAT), lambda r: r["collected"].update(engines=[])):
            bad = deepcopy(good)
            change(bad)
            with self.assertRaises(ValueError):
                platforms.validate_result(bad)

    def test_material_the_user_pasted(self):
        rows = {"items": [{"url": "https://t.me/s/example_one/7", "title": "树冠"}], "truncated": True}
        out = platforms.normalize("telegram", "search", {"query": Q}, "manual", rows)
        self.assertEqual(platforms.validate_result(out)["items"][0]["url"], "https://t.me/example_one/7")
        self.assertNotIn("collected", out)
        out = platforms.normalize("telegram", "search", {"query": Q}, "manual", {"empty": True})
        self.assertEqual(platforms.validate_result(out)["status"], "empty")


if __name__ == "__main__":
    unittest.main()
