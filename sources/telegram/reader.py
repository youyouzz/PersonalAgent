"""Two bounded reads: pending updates of the user's own bot, and the web page of one public post.

Standard library only. urllib follows the system proxy, which Telegram often needs. The bot token
is part of the request address, so no address, response or exception text ever leaves this module.
"""

from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request

ENV, SERVICE, SECURITY = "PERSONAL_AGENT_TELEGRAM", "personal-agent-telegram", "/usr/bin/security"
# The stored value is "<bot token> <group id>". Only that one group is ever looked at.
_SETTING = re.compile(r"(\d{5,20}:[A-Za-z0-9_-]{30,64})\s+(-\d{5,20})")
ENGINES = {"kuai": "快搜", "kuaia": "快搜", "kuaiaa": "快搜", "soso": "SOSO"}
KINDS = ("message", "edited_message")
MAX_BYTES = 4_000_000
# Look for up to WAIT seconds. GRACE lets the slower search bot answer a question just asked.
WAIT, GRACE, PAUSE, TIMEOUT = 25, 4, 2, 8
HTTP_ERRORS = {401: "NEED_LOGIN", 403: "ACCESS_RESTRICTED", 404: "NOT_FOUND", 429: "RATE_LIMITED"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # Reported as an HTTP error. A redirect could carry the token elsewhere.


def _get(url, body=None):
    """Return (bytes, None) or (None, error code)."""
    headers = {"User-Agent": "Mozilla/5.0", **({"Content-Type": "application/json"} if body else {})}
    request = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as response:
            raw = response.read(MAX_BYTES + 1)
        return (raw, None) if len(raw) <= MAX_BYTES else (None, "TOOL_ERROR")
    except urllib.error.HTTPError as error:
        error.close()
        return None, HTTP_ERRORS.get(error.code, "TOOL_ERROR")
    except OSError:  # URLError and timeouts included. The proxy drops connections now and then.
        return None, "TIMEOUT"
    except Exception:
        return None, "TOOL_ERROR"


def setting():
    """(token, group id) from this process's environment or the macOS keychain, else None."""
    value = os.environ.get(ENV)
    if value is None and os.path.isfile(SECURITY):
        try:
            value = subprocess.run([SECURITY, "find-generic-password", "-s", SERVICE, "-w"], timeout=10,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, check=True, encoding="utf-8").stdout
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    found = _SETTING.fullmatch((value or "").strip())
    return (found[1], int(found[2])) if found else None


def _same(text, query):
    return isinstance(text, str) and " ".join(text.split()).casefold() == " ".join(query.split()).casefold()


def find_replies(updates, chat, query):
    """The user's latest message with this keyword and every search-bot answer to it, page edits included."""
    rows = [(kind, u[kind]) for u in updates for kind in KINDS if kind in u and u[kind]["chat"]["id"] == chat]
    asked = None
    for kind, message in rows:
        # An anonymous group owner writes as the group itself.
        person = (not message.get("from", {}).get("is_bot")
                  or message.get("sender_chat", {}).get("id") == chat)
        if kind == "message" and person and _same(message.get("text"), query):
            asked = message
    if not asked:
        return None, []
    ids, replies = set(), []
    for kind, message in rows:
        sender = message.get("from", {})
        if (not sender.get("is_bot") or str(sender.get("username")).lower() not in ENGINES
                or not isinstance(message.get("text"), str)):
            continue
        if (message.get("reply_to_message", {}).get("message_id") == asked["message_id"]
                or message["message_id"] in ids):
            ids.add(message["message_id"])
            replies.append(message)
    return asked, replies


class BotInbox:
    LOCAL_NOTE = "仅检查环境变量或系统钥匙串工具是否存在，未验证令牌、群设置和网络"

    @staticmethod
    def available():
        return ENV in os.environ or os.path.isfile(SECURITY)

    @staticmethod
    def _updates(token):
        # A negative offset re-reads the latest updates without confirming them, so a repeated
        # run sees the same replies. Telegram itself drops them after 24 hours.
        body = json.dumps({"offset": -100, "limit": 100, "timeout": 0, "allowed_updates": KINDS}).encode()
        raw, error = _get(f"https://api.telegram.org/bot{token}/getUpdates", body)
        if error:
            return None, "NEED_LOGIN" if error == "NOT_FOUND" else error
        reply = json.loads(raw)
        return (reply["result"], None) if reply.get("ok") is True else (None, "TOOL_ERROR")

    def fetch_request(self, action, params):
        config = setting()
        if not config:
            return {"error": "TOOL_UNAVAILABLE"}
        token, chat = config
        deadline, asked, replies, error = time.monotonic() + WAIT, None, [], None
        while True:
            updates, error = self._updates(token)
            if error and error != "TIMEOUT":
                return {"error": error}
            if not error:
                asked, replies = find_replies(updates, chat, params["query"])
                if replies and time.time() - asked["date"] > GRACE:
                    break
            if time.monotonic() + PAUSE > deadline:
                break
            time.sleep(PAUSE)
        if replies:
            moment = datetime.fromtimestamp(asked["date"], timezone.utc).isoformat(timespec="seconds")
            return {"asked_at": moment, "replies": replies}
        # Nothing was searched until the user sends the keyword. That is not an empty result.
        return {"error": error or ("NO_CONTENT" if asked else "SKIPPED")}


class _Post(HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
    BLOCKS = {"js-message_text": "text", "tgme_widget_message_error": "error",
              "tgme_widget_message_forwarded_from": "forward"}
    MEDIA = re.compile(r"tgme_widget_message_(?:photo_wrap|video_player|document|voice_player|roundvideo_player|poll)\b")

    def __init__(self, page):
        super().__init__()
        self.depth, self.block, self.close_at = 0, None, 0
        self.parts = {"text": [], "error": [], "forward": []}
        self.links, self.origin, self.date, self.media = [], None, None, False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or "" for k, v in attrs}
        names = attrs.get("class", "")
        if tag not in self.VOID:
            self.depth += 1
            block = next((b for name, b in self.BLOCKS.items() if name in names.split()), None)
            if block and not self.block:
                self.block, self.close_at = block, self.depth
        if tag == "br" and self.block:
            self.parts[self.block].append("\n")
        elif tag == "a" and self.block == "text" and attrs.get("href", "").startswith("http"):
            self.links.append(attrs["href"])
        elif tag == "a" and self.block == "forward":
            self.origin = attrs.get("href")
        elif tag == "time" and attrs.get("datetime"):
            self.date = attrs["datetime"]
        self.media = self.media or bool(self.MEDIA.search(names))

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self.block and self.depth == self.close_at:
            self.block = None
        self.depth -= 1

    def handle_data(self, data):
        if self.block:
            self.parts[self.block].append(data)


class PostPage:
    LOCAL_NOTE = "仅检查 Python 标准库的 HTTPS 支持，未验证网络"

    @staticmethod
    def available():
        return hasattr(urllib.request, "HTTPSHandler")

    @staticmethod
    def fetch(url):
        raw, error = _get(url + "?embed=1&mode=tme")
        return {"error": error} if error else read_post(raw.decode("utf-8", "replace"))


def read_post(page):
    post = _Post(page)
    problem = "".join(post.parts["error"])
    if problem:
        return {"error": "NOT_FOUND" if "not found" in problem.lower() else "NO_CONTENT"}
    if not post.date:
        return {"error": "NO_CONTENT"}
    return {"text": "".join(post.parts["text"]), "date": post.date, "links": post.links,
            "origin": post.origin, "media": post.media}
