"""YouTube title search and existing captions, supplied or explicitly fetched as text.

Checked against the local OpenCLI 2.1.0 package. `youtube transcript` loads the watch page,
selects a caption track through the player and calls playVideo(). `youtube search` and
`youtube video` first open the YouTube home page, which can autoplay previews and ads, and
search then opens the results page. None of them is routed. The optional reader stops when
timed text requires an account or a player token. See hosts.md next to this file.
"""

import re

from core import content, video
from sources.youtube import captions

SOURCE = "youtube"
ACTIONS = video.ACTIONS
SCOPE = video.SCOPE
CAPTION_READER = "youtube-transcript-api"
OPTIONAL_READERS = {CAPTION_READER: captions}
VIAS = {"search": ("host.websearch",), "read": ("manual", *OPTIONAL_READERS)}
# Parsing also takes search results the user pasted.
READERS = {"search": VIAS["search"] + ("manual",), "read": VIAS["read"]}
# Static facts for core.describe. The optional reader needs network access and its pinned package.
DESCRIBE = {
    "target": "11 位视频 ID，或 watch、youtu.be、shorts、live、embed 链接",
    "example": {"search": {"query": "keyboard switch comparison"}, "read": {"target": "TestVideo01"}},
    "paths": {CAPTION_READER: {"login": "may_wall", "account": "none",
                               "note": "可选依赖，不启动浏览器。遇到同意页、登录或播放器令牌要求就停止"}},
    "about": {"search": "只看结果列表，不打开 YouTube 页面"},
}
TITLE_SUFFIXES = (" - YouTube",)
_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_SHORT = re.compile(r"/([A-Za-z0-9_-]{11})/?")
_PATH = re.compile(r"/(?:shorts|live|embed|v)/([A-Za-z0-9_-]{11})/?")
_HOSTS = ("www.youtube.com", "youtube.com", "m.youtube.com")


def resolve(value):
    """Return id, canonical watch url and key of one YouTube video link or 11-character id.

    Accepts watch, youtu.be, shorts, live and embed links. Only the video id is kept; si, t,
    list, pp, feature and every other parameter is dropped. Channels, playlists, search pages
    and other sites raise ValueError.
    """
    if isinstance(value, str) and _ID.fullmatch(value):
        ident = value
    else:
        host, path, query = video.split_link(value)
        ident = None
        if host == "youtu.be":
            match = _SHORT.fullmatch(path)
            ident = match[1] if match else None
        elif host in _HOSTS:
            if path in ("/watch", "/watch/"):
                ident = video.one_param(query, "v")
            else:
                match = _PATH.fullmatch(path)
                ident = match[1] if match else None
        if not isinstance(ident, str) or not _ID.fullmatch(ident):
            raise ValueError("只接受 YouTube 视频链接（watch、youtu.be、shorts、live）或 11 位视频 ID，"
                             "不接受频道、播放列表、搜索页和其他站点")
    return {"id": ident, "url": "https://www.youtube.com/watch?v=" + ident, "key": "youtube:" + ident}


def routes(action, params):
    """No browser navigation. An explicit opt-in enables the optional HTTP text reader."""
    p = video.check(action, params, resolve)
    if action == "search":
        return [video.search_route("youtube.com", "YouTube ", p)]
    return [video.manual_route(p["target"]),
            {"via": CAPTION_READER, "open": p["target"]["url"],
             "instruction": "仅用可选文本读取器取得已有字幕。不要在浏览器打开或播放。需登录、验证或播放器令牌时停止。"}]


def parse(action, params, data, via):
    """Return (items, missing) for web-search results or existing subtitles."""
    p = video.check(action, params, resolve)
    if via not in READERS[action]:
        raise ValueError(f"{action} 只能解析 {'、'.join(READERS[action])} 的结果")
    if action == "search":
        rows, truncated = content.material(data, action)
        return video.search_items(rows, resolve, p["limit"], zone=video.UTC, suffixes=TITLE_SUFFIXES,
                                  truncated=truncated)
    return video.read_material(p["target"], data, resolve)
