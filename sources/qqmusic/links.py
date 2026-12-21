"""Only canonical QQ Music links leave this adapter. Never fetch input URLs."""

import re
from urllib.parse import parse_qs, urlsplit


def playlist_id(value):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not 1 <= len(value) <= 2048 or "\\" in value or not value.isprintable():
        raise ValueError("需要 QQ 音乐歌单 ID 或完整链接")
    if not value.isascii() or not value.isdigit():
        url = urlsplit(value)
        if url.scheme != "https" or url.netloc.lower() not in {"y.qq.com", "i.y.qq.com", "i2.y.qq.com",
                                                              "m.y.qq.com", "c.y.qq.com"}:
            raise ValueError("请提供 QQ 音乐官方 HTTPS 歌单链接或数字 ID")
        path = url.path.rstrip("/")
        match = re.fullmatch(r"/(?:a/playlist|n/ryqq(?:_v2)?/playlist|n/yqq/playlist)/([0-9]+)(?:\.html)?", path)
        if match:
            value = match[1]
        elif path in ("/n/ryqq/playlist", "/n/ryqq_v2/playlist", "/w/taoge.html",
                      "/base/fcgi-bin/u", "/n/m/detail/taoge/index.html", "/n/m/detail/taoge"):
            params = parse_qs(url.query, max_num_fields=80)
            ids = [v for key in ("id", "dissid", "dissId", "disstid") for v in params.get(key, [])]
            value = ids[0] if len(ids) == 1 else ""
        else:
            value = ""
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) >= 2**63:
        raise ValueError("未识别歌单 ID，短链接请从 QQ 音乐打开后提供完整歌单地址")
    return value


def link(kind, mid):
    if kind == "playlist":
        mid = playlist_id(mid)
    elif kind not in ("song", "singer", "album") or not isinstance(mid, str) or not re.fullmatch(
            r"[a-zA-Z0-9]{1,48}", mid):
        raise ValueError("无效的 QQ 音乐标识")
    return f"https://i2.y.qq.com/a/{kind}/{mid}"
