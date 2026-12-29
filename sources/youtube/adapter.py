"""YouTube title search and existing captions. Never route through a playback command."""

import re
from urllib.parse import parse_qs, urlsplit

from core import content, opencli_text, video
from sources.youtube import captions

SOURCE = "youtube"
ACTIONS = video.ACTIONS
SCOPE = video.SCOPE
CAPTION_READER = "youtube-transcript-api"
OPTIONAL_READERS = {
    "opencli-panel": opencli_text.Reader(SOURCE, "visible.mjs"),
    "opencli-text": opencli_text.Reader(SOURCE, "session.mjs"),
    CAPTION_READER: captions,
}
VIAS = {"search": ("host.websearch",), "read": ("manual", *OPTIONAL_READERS)}
# Parsing also takes search results the user pasted.
READERS = {"search": VIAS["search"] + ("manual",), "read": VIAS["read"]}
DESCRIBE = {
    "target": "11 位视频 ID，或 watch、youtu.be、shorts、live、embed 链接",
    "example": {"search": {"query": "keyboard switch comparison"}, "read": {"target": "TestVideo01"}},
    "paths": {
        "opencli-panel": {"login": "none", "account": "browser",
                          "note": "仅在获准后读取当前标签已展开的文字稿。不要在浏览器打开或刷新页面。"},
        "opencli-text": {"login": "may_wall", "account": "browser",
                         "note": "仅在获准后借用 YouTube 会话读取已有字幕。不要在浏览器打开播放页。"},
        CAPTION_READER: {"login": "may_wall", "account": "none",
                         "note": "用可选文本读取器匿名读取已有字幕。不要在浏览器打开或播放。"},
    },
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


def citation_url(url, *, require_identity=False):
    parts = urlsplit(url)
    watch = parts.path in ("/watch", "/watch/")
    if ((parts.hostname == "youtu.be" and _SHORT.fullmatch(parts.path)) or
            (parts.hostname in _HOSTS and (watch or _PATH.fullmatch(parts.path)))):
        known = {"si", "t", "start", "list", "index", "pp", "feature"} | ({"v"} if watch else set())
        if require_identity and parse_qs(parts.query, keep_blank_values=True).keys() - known:
            raise ValueError("无法确定 YouTube 视频")
        return resolve(url)["url"]


def routes(action, params):
    """Select one explicitly authorized reader. Never navigate to a watch page."""
    p = video.check(action, params, resolve)
    if action == "search":
        return [video.search_route("youtube.com", "YouTube ", p)]
    return [video.manual_route(p["target"])] + [
        {"via": via, "open": p["target"]["url"],
         "instruction": DESCRIBE["paths"][via]["note"] + "需登录、验证或播放器令牌时停止，不切换路径。"}
        for via in OPTIONAL_READERS
    ]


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
