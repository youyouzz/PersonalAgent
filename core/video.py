"""Shared rules for video sources: canonical links, read-only routes and existing subtitles.

Python 3.9 standard library, import only. Nothing here opens a connection, runs a tool, plays or
downloads media, or transcribes audio. Each adapter supplies its own link rules and upstream
commands. This module turns search rows and subtitle text into receipt items: search hits are
`summary`, subtitle segments are `body`, and every segment carries the track it came from.
"""

import html
import math
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from core import content, web_search
from core.coverage import DEFAULT_LIMIT

ACTIONS = ("search", "read")
SCOPE = {"search": "summary", "read": "body"}
PARAMS = {"search": ("query", "limit"), "read": ("target",)}
MAX_LIMIT = 20
# uploaded: subtitles the creator or platform staff provided. auto: platform speech recognition.
# translated: a translation track. unknown: nobody said where the text came from.
TRACKS = ("uploaded", "auto", "translated", "unknown")
SEGMENT_SECONDS, SEGMENT_CHARS, GAP_SECONDS = 60, 360, 10
DIGEST_CHARS = 4800
MAX_SECONDS = 24 * 3600
EARLIEST = date(2005, 1, 1)
CHINA, UTC = timezone(timedelta(hours=8)), timezone.utc

RULES = ("只读：不打开或播放视频页，不下载音视频、封面或弹幕，不做语音转写，不登录、点赞、投币、收藏、评论或关注。"
         "遇到登录、验证、限流或访问受限就停止并报告受阻。")
_SEARCH_STEP = ("用宿主网页搜索执行 query。" + web_search.DOMAIN_RULE + "只看结果列表里的标题、链接、摘要和日期，不打开结果页或播放页。"
                "按结果顺序交回前 {limit} 条{name}视频页链接："
                '{"items": [{"url", "title", "excerpt", "date"}], "truncated": 是否还有没看的结果}。'
                '没有命中交 {"empty": true}，只记为这次没搜到，不代表平台上没有这个视频。')
_MANUAL_STEP = ("只整理用户提供或已有的字幕：SRT、VTT、逐条字幕或带时间的文字稿。没有字幕就如实报告，"
                "不为取字幕打开播放页、下载视频或做语音转写。open 只是规范链接，不要在浏览器打开，交回材料时 url 填它。"
                '交回 {"url", "track", "lang", "subtitles", "truncated"}，track 为 uploaded、auto、translated 或 unknown。')

_LINK = re.compile(r"[\x21-\x7e]{1,2048}")
_CONTROL = re.compile("[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2028\u2029\u2060-\u2064\ufeff]")
_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
_TIME_TAG = re.compile(r"<\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?>")
_STYLE_TAG = re.compile(r"\{\\[^{}]*\}")
# Links, e-mail, contact handles, mentions, phone and ID numbers are masked. ASCII keywords need
# word boundaries and a digit in the handle, so "iPhone camera" or "hotel booking" stay intact.
_PRIVATE = (
    re.compile(r"(?i)(?:https?://|www\.)\S+"),
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    re.compile(r"(?i)(?:微信|v信|扣扣|电话|手机|(?<![a-z])(?:vx|wx|wechat|weixin|qq|tel|phone)(?![a-z]))"
               r"\s*号?\s*[:：]?\s*(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{5,}"),
    re.compile(r"@[^\s@,，。:：;；!！?？]{1,30}"),
    re.compile(r"\d{8,}|1\d{2}[ .-]\d{4}[ .-]\d{4}|\d{3,4}-\d{7,8}"),
)
_LANG = re.compile(r"[A-Za-z0-9]{1,8}(?:[-_][A-Za-z0-9]{1,8}){0,3}")
_HMS = re.compile(r"(\d{1,2}):(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?")
_MS = re.compile(r"(\d{1,3}):(\d{1,2})(?:[.,](\d{1,3}))?")
_SEC = re.compile(r"(\d{1,5})(?:\.(\d{1,3}))?s?")
_DURATION = re.compile(r"(?:\d{1,2}:)?\d{1,3}:\d{2}")
_ARROW = re.compile(r"\s*(\S+)\s+-->\s+(\S+)(?:\s.*)?")
_TIME = r"((?:\d{1,2}:)?\d{1,3}:\d{2}(?:[.,]\d{1,3})?)"
_STAMP = r"[\[(]?" + _TIME + r"[\])]?"
_RANGE = re.compile(r"\[" + _TIME + r"[ \t]*-[ \t]*" + _TIME + r"\][ \t]*(.*)")
_STAMP_ONLY = re.compile(_STAMP)
_STAMP_LEAD = re.compile(_STAMP + r"\s+(\S.*)")
_DATE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?"
                   r"(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?)?")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_EN_MDY = re.compile(r"([A-Za-z]{3})[A-Za-z]*\.?\s+(\d{1,2}),?\s+(\d{4})")
_EN_DMY = re.compile(r"(\d{1,2})\s+([A-Za-z]{3})[A-Za-z]*\.?,?\s+(\d{4})")
_BREAKS = " 。！？!?，,；;、"
_MATERIAL = ("url", "track", "lang", "subtitles", "truncated")


# ── parameters, links and routes ─────────────────────────────────────────────

def check(action, params, resolve):
    """Validated parameters: {query, limit} for search, {target: resolve(target)} for read."""
    if action not in ACTIONS:
        raise ValueError("视频来源只开放只读动作 " + "、".join(ACTIONS))
    if not isinstance(params, dict):
        raise ValueError("params 须为对象")
    extra = sorted(set(map(str, params)) - set(PARAMS[action]))
    if extra:
        raise ValueError(f"{action} 不接受参数 {', '.join(extra)}")
    if action == "read":
        if "target" not in params:
            raise ValueError("read 需要 target")
        return {"target": resolve(params["target"])}
    if "query" not in params:
        raise ValueError("search 需要 query")
    query = content.query(params["query"])
    if re.search(r"(?i)\bsite:", query):
        raise ValueError("query 不要带 site:，搜索范围由来源决定")
    limit = params.get("limit", DEFAULT_LIMIT)
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"search 的 limit 须为 1 到 {MAX_LIMIT} 的整数")
    return {"query": query, "limit": limit}


def split_link(value):
    """Host, path and query of one https link without credentials, port or whitespace."""
    if not isinstance(value, str) or not _LINK.fullmatch(value) or "\\" in value:
        raise ValueError("视频链接须为不含空白和反斜杠的 ASCII 字符串，最长 2048 字符")
    parts = urlsplit(value)
    host = parts.hostname or ""
    if parts.scheme != "https" or not host or parts.netloc.lower() != host:
        raise ValueError("只接受 https 视频链接，不能带账号或端口")
    return host, parts.path, parts.query


def one_param(query, name):
    """The single decoded value of `name` in a query string, or None. Repeats raise."""
    values = parse_qs(query, keep_blank_values=True).get(name, [])
    if len(values) > 1:
        raise ValueError(f"链接里的 {name} 参数重复，无法确定目标")
    return values[0] if values else None


def search_route(site, name, p):
    """The host web-search call. Only the result list is read; no result page is opened."""
    step = _SEARCH_STEP.replace("{limit}", str(p["limit"])).replace("{name}", name)
    return web_search.site_step(p["query"], site, instruction=RULES + step)


def manual_route(ref):
    """Subtitles the user supplied. `open` is the canonical link receipts are checked against."""
    return {"via": "manual", "open": ref["url"], "instruction": RULES + _MANUAL_STEP}


# ── text, times and dates ─────────────────────────────────────────────────────

def _plain(value):
    text = _STYLE_TAG.sub("", _TIME_TAG.sub("", value))
    text = _TAG.sub(" ", html.unescape(_TAG.sub(" ", text)))
    return " ".join(_CONTROL.sub(" ", text).split())


def _mask(text):
    for pattern in _PRIVATE:
        text = pattern.sub("＊", text)
    return text


def clean(value):
    """Single-line plain text with markup removed and personal details masked, or None."""
    return (_mask(_plain(value)) or None) if isinstance(value, str) else None


def clip(text, limit):
    if text and len(text) > limit:
        return text[:limit - 1].rstrip() + "…"
    return text


def clean_title(value, suffixes=()):
    text = clean(value)
    for suffix in suffixes:
        if text and text.endswith(suffix):
            text = text[:-len(suffix)].rstrip(" -_|") or None
    return clip(text, content.MAX_TITLE)


def language(value):
    """A short language code such as zh-CN, en or ai-zh, or None."""
    if isinstance(value, str) and len(value) <= 24 and _LANG.fullmatch(value):
        return value
    return None


def _fraction(digits):
    return int(digits) / 10 ** len(digits) if digits else 0.0


def seconds(value):
    """Seconds from a number, `12.50s`, `MM:SS(.mmm)` or `HH:MM:SS(,mmm)`."""
    total = None
    if type(value) in (int, float):
        total = math.inf if type(value) is int and abs(value) > MAX_SECONDS else float(value)
    elif isinstance(value, str):
        text = value.strip()
        hms, ms, sec = _HMS.fullmatch(text), _MS.fullmatch(text), _SEC.fullmatch(text)
        if hms and int(hms[2]) < 60 and int(hms[3]) < 60:
            total = int(hms[1]) * 3600 + int(hms[2]) * 60 + int(hms[3]) + _fraction(hms[4])
        elif ms and int(ms[2]) < 60:
            total = int(ms[1]) * 60 + int(ms[2]) + _fraction(ms[3])
        elif sec:
            total = int(sec[1]) + _fraction(sec[2])
    if total is None:
        raise ValueError("字幕时间须为秒数、12.5s、分:秒或时:分:秒")
    if not (math.isfinite(total) and 0 <= total <= MAX_SECONDS):
        raise ValueError("字幕时间须在 0 到 24 小时之间")
    return total


def clock(value, up=False):
    """`MM:SS` under an hour, `H:MM:SS` otherwise. Starts round down and ends round up."""
    total = int(math.ceil(value) if up else math.floor(value))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def duration(value):
    """Video length as a clock string from seconds or `MM:SS`. Zero or unreadable → None."""
    if type(value) in (int, float):
        total = math.inf if type(value) is int and abs(value) > MAX_SECONDS else value
    elif isinstance(value, str) and _DURATION.fullmatch(value.strip()):
        try:
            total = seconds(value)
        except ValueError:
            return None
    else:
        return None
    if not (math.isfinite(total) and 0 < total <= MAX_SECONDS):
        return None
    return clock(total)


def day(value, zone):
    """YYYY-MM-DD in `zone` from an epoch, an ISO, Chinese or English date. Relative → None."""
    try:
        if type(value) is int or isinstance(value, str) and re.fullmatch(r"\d{10}|\d{13}", value):
            stamp = int(value)
            found = datetime.fromtimestamp(stamp // 1000 if stamp >= 10 ** 12 else stamp, zone).date()
        elif isinstance(value, str):
            text = value.strip()
            match = _DATE.search(text)
            if match and match[7]:
                offset = timezone.utc if match[7] == "Z" else timezone(
                    (-1 if match[7][0] == "-" else 1)
                    * timedelta(hours=int(match[7][1:3]), minutes=int(match[7][-2:])))
                moment = datetime(int(match[1]), int(match[2]), int(match[3]), int(match[4]),
                                  int(match[5]), int(match[6] or 0), tzinfo=offset)
                found = moment.astimezone(zone).date()
            elif match:
                found = date(int(match[1]), int(match[2]), int(match[3]))
            else:
                mdy, dmy = _EN_MDY.search(text), _EN_DMY.search(text)
                if mdy and mdy[1].lower() in _MONTHS:
                    found = date(int(mdy[3]), _MONTHS.index(mdy[1].lower()) + 1, int(mdy[2]))
                elif dmy and dmy[2].lower() in _MONTHS:
                    found = date(int(dmy[3]), _MONTHS.index(dmy[2].lower()) + 1, int(dmy[1]))
                else:
                    return None
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    if not EARLIEST <= found <= datetime.now(zone).date() + timedelta(days=1):
        return None
    return found.isoformat()


# ── search results ────────────────────────────────────────────────────────────

def tool_rows(data):
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError("OpenCLI 输出须为剥除包装后的对象数组")
    return data


def search_items(rows, resolve, limit, *, zone, suffixes=(), truncated=False):
    """Summary items from search rows with url, title, excerpt, date and duration.

    Rows without an https link to a video page are dropped and reported as `original_url`.
    Uploader names, avatars, counts and tracking parameters are never copied.
    """
    items, missing, seen = [], [], set()
    for row in rows:
        if len(items) >= limit:
            break
        if not isinstance(row, dict):
            raise ValueError("结果条目须为 JSON 对象")
        link = row.get("url")
        try:
            if not isinstance(link, str) or not link.startswith("https://"):
                raise ValueError("搜索结果须带视频页链接")
            ref = resolve(link)
        except ValueError:
            content.add_missing(missing, "original_url")
            continue
        if ref["key"] in seen:
            continue
        seen.add(ref["key"])
        item = {"url": ref["url"], "scope": "summary", "key": ref["key"]}
        for name, value in (("title", clean_title(row.get("title"), suffixes)),
                            ("excerpt", clip(clean(row.get("excerpt")), content.MAX_SUMMARY)),
                            ("date", day(row.get("date"), zone)),
                            ("duration", duration(row.get("duration")))):
            if value:
                item[name] = value
        items.append(item)
    if truncated:
        content.add_missing(missing, "results")
    return items, missing


# ── subtitles ─────────────────────────────────────────────────────────────────

def subtitle_text(text):
    """(cues, skipped) from SRT or WebVTT text, a timestamped transcript or plain text.

    A cue is (start, end, text) in seconds; a transcript line without a time has start None.
    `skipped` is True when some SRT or WebVTT blocks had a timing line that could not be read.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    if "-->" not in text or _RANGE.fullmatch(text.lstrip().partition("\n")[0].strip()):
        return _transcript(text), False
    cues, skipped = [], False
    for block in re.split(r"\n[ \t]*\n", text.strip()):
        lines = block.strip().split("\n")
        if re.match(r"^(NOTE|STYLE|REGION)(?:\s|$)", lines[0]):
            continue
        at = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if at is None:
            if not lines[0].startswith("WEBVTT") and any(line.strip() and not line.strip().isdigit() for line in lines):
                skipped = True
            continue
        match = _ARROW.fullmatch(lines[at])
        try:
            if not match:
                raise ValueError("时间轴格式无法识别")
            start, end = seconds(match[1]), seconds(match[2])
        except ValueError:
            skipped = True
            continue
        if end < start:
            skipped = True
            continue
        cues.append((start, end, "\n".join(lines[at + 1:])))
    if not cues:
        raise ValueError("没有可解析的 SRT 或 WebVTT 时间轴")
    return cues, skipped


def _transcript(text):
    cues = []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        # Copied subtitles include explicit end times. Keep the gaps between cues.
        interval = _RANGE.fullmatch(line)
        if interval:
            start, end = seconds(interval[1]), seconds(interval[2])
            if end < start:
                raise ValueError("字幕的结束时间不能早于开始时间")
            cues.append([start, end, [interval[3]]])
            continue
        match = _STAMP_ONLY.fullmatch(line) or _STAMP_LEAD.fullmatch(line)
        start = None
        if match:
            try:
                start = seconds(match[1])
            except ValueError:
                start = None
        if start is not None:
            cues.append([start, None, [match[2]] if match.lastindex == 2 else []])
        elif cues:
            cues[-1][2].append(line)
        else:
            cues.append([None, None, [line]])
    following = None  # A timed line runs until the next timed line starts.
    for cue in reversed(cues):
        if cue[0] is not None:
            if cue[1] is None:
                cue[1] = following if following is not None and following >= cue[0] else cue[0]
            following = cue[0]
    return [(start, end, "\n".join(lines)) for start, end, lines in cues]


def subtitle_rows(rows):
    """Cues from [{start, end, text}]. start and end may be omitted together."""
    cues = []
    for row in rows:
        if not isinstance(row, dict) or set(map(str, row)) - {"start", "end", "text"} or "text" not in row:
            raise ValueError("逐条字幕只接受 start、end、text 字段，且须有 text")
        start = None if row.get("start") is None else seconds(row["start"])
        end = None if row.get("end") is None else seconds(row["end"])
        if start is None and end is not None:
            raise ValueError("只有结束时间的字幕无法定位")
        cues.append((start, end, row["text"]))
    return cues


def caption_lines(rows, *, timed):
    """Format the selected track before merging or deduplicating lines."""
    def stamp(value):
        minutes, rest = divmod(round(value * 100), 6000)
        seconds, hundredths = divmod(rest, 100)
        prefix = f"{minutes:02d}" if minutes < 1000 else f"{minutes // 60}:{minutes % 60:02d}"
        return f"{prefix}:{seconds:02d}.{hundredths:02d}"

    lines = []
    for start, end, text in subtitle_rows(rows):
        if (not isinstance(text, str) or (timed and (start is None or end is None))
                or (end is not None and end < start)):
            raise ValueError("字幕条目不完整，未复制")
        line = clean(text)
        if line:
            lines.append(f"[{stamp(start)} - {stamp(end)}] {line}" if timed else line)
    return lines


def _tidy(cues):
    """Only remove a rolling overlap at the boundary of adjacent timed cues."""
    if all(cue[0] is not None for cue in cues):
        cues = sorted(cues, key=lambda cue: cue[0])
    out, previous, previous_end = [], [], None
    for start, end, text in cues:
        if not isinstance(text, str):
            raise ValueError("字幕文本须为字符串")
        lines = list(filter(None, map(_plain, text.splitlines())))
        overlap = 0
        if lines and previous and start is not None and previous_end is not None and start <= previous_end:
            # Match before masking. Different values may clean to the same placeholder.
            if lines == previous:
                overlap = len(lines)
            elif previous[-1] == lines[0]:
                overlap = 1
        if start is not None and (end is None or end < start):
            end = start
        fresh = " ".join(map(_mask, lines[overlap:]))
        if fresh:
            out.append((start, end, fresh))
        previous, previous_end = lines, end
    return out


def _chunks(text, size):
    start = 0
    while len(text) - start > size:
        cut = max(text.rfind(mark, start, start + size) for mark in _BREAKS)
        cut = cut + 1 if cut >= start + size // 2 else start + size
        yield text[start:cut].strip()
        start = cut
    if start < len(text):
        yield text[start:].strip()


def segment(cues):
    """Merge cues into segments of at most SEGMENT_SECONDS and SEGMENT_CHARS.

    A pause longer than GAP_SECONDS starts a new segment, so missing stretches show up as jumps
    between one segment's end and the next start. Keep the entire supplied track.
    """
    parts, current, last = [], None, None
    for start, end, text in cues:
        timed = start is not None
        pause = timed and last is not None and start - last > GAP_SECONDS
        for piece in _chunks(text, SEGMENT_CHARS):
            if current is not None and (
                    pause or timed != (current["start"] is not None)
                    or len(current["text"]) + 1 + len(piece) > SEGMENT_CHARS
                    or timed and start - current["start"] >= SEGMENT_SECONDS):
                parts.append(current)
                current = None
            pause = False
            if current is None:
                current = {"start": start, "end": end, "text": piece}
            else:
                current["text"] += " " + piece
                if timed:
                    current["end"] = max(current["end"], end)
        if timed:
            last = end if last is None else max(last, end)
    if current is not None:
        parts.append(current)
    return parts


def read_items(ref, cues, *, track, lang=None, truncated=False):
    """Body items, one per segment, each with its time range, text, track and language.

    Missing: `timestamps` when some text has no time, `track` when the track is unknown,
    `full_text` when the supplied material was incomplete or some cues failed to parse.
    """
    if track not in TRACKS:
        raise ValueError("track 须为 " + "、".join(TRACKS))
    parts = segment(_tidy(cues))
    if not parts:
        return [], []
    items = []
    for part in parts:
        item = {"url": ref["url"], "scope": "body", "key": ref["key"]}
        if part["start"] is not None:
            item.update(start=clock(part["start"]), end=clock(part["end"], up=True))
        item.update(excerpt=part["text"], track=track)
        if lang:
            item["lang"] = lang
        items.append(item)
    missing = [name for name, gap in (("timestamps", any(p["start"] is None for p in parts)),
                                      ("track", track == "unknown"),
                                      ("full_text", truncated)) if gap]
    return items, missing


def read_material(ref, data, resolve):
    """Items from subtitles the user supplied: {url, track, lang, subtitles, truncated}."""
    if not isinstance(data, dict):
        raise ValueError("read 需要字幕材料对象")
    extra = sorted(set(map(str, data)) - set(_MATERIAL))
    if extra:
        raise ValueError("字幕材料只接受 url、track、lang、subtitles、truncated，多余字段 " + ", ".join(extra))
    if "url" not in data or resolve(data["url"])["key"] != ref["key"]:
        raise ValueError("字幕材料须写明所属视频的 url，且与目标是同一个视频和分P")
    track, truncated = data.get("track", "unknown"), data.get("truncated", False)
    if track not in TRACKS or type(truncated) is not bool:
        raise ValueError("track 须为 uploaded、auto、translated 或 unknown，truncated 须为布尔值")
    subtitles = data.get("subtitles")
    if isinstance(subtitles, str):
        cues, skipped = subtitle_text(subtitles)
    elif isinstance(subtitles, list):
        cues, skipped = subtitle_rows(subtitles), False
    else:
        raise ValueError("subtitles 须为字幕文本或逐条字幕数组")
    return read_items(ref, cues, track=track, lang=language(data.get("lang")),
                      truncated=truncated or skipped)


def digest_input(receipt):
    """Pack a single normalized track for the host model, without repeating metadata.

    Blocks are transport units, not chapter boundaries. No excerpt is sampled or clipped.
    """
    if receipt["action"] != "read" or receipt["status"] not in ("ok", "partial") or not receipt["items"]:
        raise ValueError("总结需要已读到的字幕正文")
    items = receipt["items"]
    first = items[0]
    blocks, lines = [], []
    length = gaps = 0
    previous_end = None
    for item in items:
        if (item["scope"] != "body" or item["url"] != receipt["input"]["target"]
                or item["track"] != first["track"] or item.get("lang") != first.get("lang")):
            raise ValueError("一次只整理同一视频、分 P 和语言的单条字幕轨")
        if "start" in item and "end" in item:
            start, end = seconds(item["start"]), seconds(item["end"])
            if previous_end is not None and start - previous_end > GAP_SECONDS:
                gaps += 1
            previous_end = max(previous_end or 0, end)
        else:
            previous_end = None
        line = item["excerpt"]
        if lines and length + len(line) > DIGEST_CHARS:
            blocks.append({"number": len(blocks) + 1, "text": "\n".join(lines)})
            lines, length = [], 0
        lines.append(line)
        length += len(line) + 1
    blocks.append({"number": len(blocks) + 1, "text": "\n".join(lines)})
    return {"schema": "video-digest-input/1", "source": receipt["source"], "url": first["url"],
            **({"coverage": receipt["coverage"]} if "coverage" in receipt else {}),
            "observed_at": receipt["observed_at"], "via": receipt["via"], "status": receipt["status"],
            "missing": receipt["missing"], "track": first["track"], "lang": first.get("lang"),
            "gap_count": gaps, "segment_count": len(items), "block_count": len(blocks), "blocks": blocks}
