"""QQ Music read paths, normalized observations and replay checks."""

from core import content
from core.coverage import DEFAULT_LIMIT
from . import api
from .links import link, playlist_id

ACTIONS = tuple(api.PATHS)
API = "qqmusic-api"
OPTIONAL_READERS = {API: api}
PAGED_PATHS = {(action, API) for action in ("search", "playlist")}
EXTRA_PARAMS = {"kind": tuple(api.TYPES), "period": tuple(api.PERIODS)}
MAX_LIMIT = {"search": 100, "playlist": 5000, "daily": 30, "radio": 100, "ai-playlists": 50}
DEFAULTS = {"playlist": 1000, "daily": 30, "radio": 30}
SCOPE = {"search": "catalog", "playlist": "song", "report": "aggregate",
         "daily": "song", "radio": "song", "ai-playlists": "playlist"}
DESCRIBE = {
    "example": {"playlist": {"target": "100000001"}, "search": {"query": "晴天"},
                "report": {"period": "month"}, "daily": {"limit": 30},
                "radio": {"limit": 30}, "ai-playlists": {"limit": 10}},
    "paths": {API: {"login": "required", "account": "credential",
                    "note": "腾讯音乐官方只读查询，需 QQMUSIC_API_KEY。遇验证、限流或权限错误停止"},
              "host.vision": {"note": "只整理获准查看的曲目，不播放、不读取凭据"}},
    "about": {"playlist": "第 0 页开始。核实 hasMore、总数和去重后的曲数，仅接收指定歌单",
              "report": "日、周、月聚合统计，歌曲单位为次数，歌手单位为秒。省略城市和账号",
              "daily": "账号每日推荐，实际数量以返回为准", "radio": "猜你喜欢电台的一批候选",
              "ai-playlists": "返回歌单线索，另用 playlist 核对曲目", "search": "搜索歌曲、歌单、专辑或歌手"},
}


def describe_params(action):
    out = {}
    if action in MAX_LIMIT:
        out["limit"] = {"required": False, "type": "integer", "min": 1, "max": MAX_LIMIT[action],
                        "default": DEFAULTS.get(action, DEFAULT_LIMIT), "means": "最多保留的曲目或搜索条目数"}
    if action == "playlist":
        out["target"] = {"required": True, "type": "string", "means": "歌单 ID、官方完整链接或离线材料 manual"}
    if action == "search":
        out["query"] = {"required": True, "type": "string", "min_length": 1, "max_length": 100,
                        "means": "歌名、歌手或主题"}
        out["kind"] = {"required": False, "type": "string", "choices": list(api.TYPES), "default": "song"}
    if action == "report":
        out["period"] = {"required": False, "type": "string", "choices": list(api.PERIODS), "default": "month"}
    return out


def _params(action, params):
    if action not in ACTIONS or set(params) - describe_params(action).keys():
        raise ValueError("不支持的 QQ 音乐动作或参数")
    out = {}
    for name, rule in describe_params(action).items():
        value = params.get(name, rule.get("default"))
        if name == "limit":
            if type(value) is not int or not 1 <= value <= rule["max"]:
                raise ValueError("读取上限不在允许范围内")
        elif name == "query":
            value = content.query(value, minimum=1)
            if "qmk-" in value.lower():
                raise ValueError("关键词不能包含凭据")
        elif name == "target":
            value = "manual" if value == "manual" else link("playlist", playlist_id(value))
        elif value not in rule["choices"]:
            raise ValueError("无效的搜索类型或报告周期")
        out[name] = value
    return out


canonical_input = _params


def routes(action, params):
    checked = _params(action, params)
    vias = [API]
    if action in ("playlist", "search"):
        vias.extend(("host.browser", "host.vision"))
    if checked.get("target") == "manual":
        vias = []
    return [{"via": via, "action": action, "params": checked} for via in vias + ["manual"]]


EMPTY_PATHS = PAGED_PATHS | {("playlist", via) for via in ("manual", "host.browser")}
KINDS = {"song": ("songMid", "songName"), "playlist": ("dissId", "dissName"),
         "album": ("albumMid", "albumName"), "singer": ("singerMid", "singerName")}


def _text(value):
    if not isinstance(value, str) or "qmk-" in value.lower():
        return None
    return content.clean(value, 160)


def _number(value):
    return type(value) is int and 0 <= value < 2**63


def _kind(action, params):
    if action == "ai-playlists":
        return "playlist"
    return params.get("kind", "song")


def _item(row, kind, allow_no_id=False):
    if not isinstance(row, dict):
        return None
    mid_key, title_key = KINDS[kind]
    mid = row.get(mid_key)
    title, artist = _text(row.get(title_key)), _text(row.get("singerName"))
    if not title or (kind in ("song", "album") and not artist):
        return None
    item = {"scope": kind, "title": title}
    if kind in ("song", "album"):
        item["artist"] = artist
    album = _text(row.get("albumName"))
    if kind == "song" and album:
        item["album"] = album
    if mid in (None, "") and allow_no_id and kind == "song":
        return item
    if kind == "playlist" and not str(mid).isdigit():
        return None
    try:
        url = link(kind, mid)
    except ValueError:
        return None
    return dict(item, mid=str(mid), url=url)


def _report(period, data):
    block = data.get(period + "Data")
    if not isinstance(block, dict):
        return {"error": "NO_CONTENT"}
    month = period == "month"
    for field in ("topGenre", "nicheSongs", "newSongs"):
        if block.get(field) is not None and not isinstance(block[field], dict):
            return {"error": "TOOL_ERROR"}
    artists, songs, genres, missing = [], [], [], []
    artist_rows = block.get("topSinger" if month else "singerListen") or []
    song_rows = block.get("topSong" if month else "songListen") or []
    genre_rows = ((block.get("topGenre") or {}).get("genre2Count") or []) if month else []
    if not all(isinstance(rows, list) for rows in (artist_rows, song_rows, genre_rows)):
        return {"error": "TOOL_ERROR"}
    for entry in artist_rows:
        if isinstance(entry, dict) and _text(entry.get("singerName")) and _number(entry.get("sum")):
            artists.append({"artist": _text(entry["singerName"]), "seconds": entry["sum"]})
    for entry in song_rows:
        song = _item(entry, "song", allow_no_id=True)
        if song and _number(entry.get("sum")):
            songs.append(dict(song, plays=entry["sum"]))
    for entry in genre_rows:
        if isinstance(entry, dict) and _text(entry.get("name")) and _number(entry.get("sum")):
            genres.append({"name": _text(entry["name"]), "count": entry["sum"]})
    if len(artist_rows) + len(song_rows) + len(genre_rows) != len(artists) + len(songs) + len(genres):
        missing.append("invalid_items")
    out = {"scope": "aggregate", "period": period, "artists": artists, "songs": songs, "genres": genres}
    if month:
        niche = (block.get("nicheSongs") or {}).get("nichePercent")
        fresh = (block.get("newSongs") or {}).get("newSongCount")
        if _number(niche) and niche <= 100:
            out["niche_percent"] = niche
        if _number(fresh):
            out["new_count"] = fresh
    elif _number(block.get("listenTime")):
        out["daily_seconds" if period == "day" else "daily_average_seconds"] = block["listenTime"]
    if not artists:
        missing.append("top_artists")
    if not songs:
        missing.append("top_songs")
    if month and not genres:
        missing.append("genres")
    if not (artists or songs or genres or {"daily_seconds", "daily_average_seconds", "niche_percent", "new_count"} & out.keys()):
        return {"error": "NO_CONTENT"}
    return {"items": [out], "missing": missing}


def _pages(action, params, data):
    """Join an observed sequence only. A single copied reply has no proven start page."""
    pages = data.get("pages")
    if pages is None:
        pages = [{"page": None, "data": data}]
    if not isinstance(pages, list) or not 1 <= len(pages) <= api.MAX_PAGES:
        raise ValueError("分页材料须为有限的非空数组")
    rows, missing = [], []
    total, more = None, None
    interruption = data.get("interruption")
    if interruption is not None:
        interruption = api.failure({"error": interruption}) or "TOOL_ERROR"
    for index, page in enumerate(pages):
        if not isinstance(page, dict) or not isinstance(page.get("data"), dict):
            raise ValueError("分页材料格式错误")
        part = page["data"]
        if (type(page.get("page")) is not int or page["page"] != index
                or (index and more is not True) or ("page" in part and part["page"] != index)):
            missing.append("page_sequence")
        err = api.failure(part)
        if err:
            if not index:
                return {"error": err}
            interruption = err
            break
        if action == "playlist":
            if str(part.get("dissId")) != playlist_id(params["target"]):
                raise ValueError("返回歌单与指定 ID 不符")
            observed = part.get("totalNum")
            if not _number(observed) or (index and total != observed):
                missing.append("total_mismatch")
            elif index == 0:
                total = observed
        more = part.get("hasMore")
        if type(more) is not bool:
            more = None
            missing.append("paging")
        chunk = part.get(api.rows_key(action, params))
        if not isinstance(chunk, list):
            raise ValueError("缺少歌曲或搜索列表")
        if not chunk and (more or index):
            missing.append("paging")
        rows.extend(chunk)
    if interruption or more is True:
        missing.append(action)
    if total is not None and (len(rows) > total or (more is False and len(rows) != total)):
        missing.append("total_mismatch")
    info = {"pages": len(pages), "returned_raw": len(rows), "has_more": more, "total": total}
    if action == "playlist":
        info["playlist_id"] = playlist_id(params["target"])
    if interruption:
        info["interruption"] = interruption
    if not rows:
        if more is False and not missing and (action == "search" or total == 0):
            return {"empty": True, "page_info": info}
        return {"error": interruption or "NO_CONTENT"}
    return {"rows": rows, "missing": missing, "page_info": info}


def prepare_read(action, params, data, via):
    params = _params(action, params)
    if isinstance(data, list) and via != API:
        data = {"items": data}
    error = api.failure(data)
    if error:
        return {"error": error}
    if action == "report":
        return _report(params["period"], data)
    if (action, via) in PAGED_PATHS:
        out = _pages(action, params, data)
        if "rows" not in out:
            return out
        rows = out.pop("rows")
    else:
        if via != API and data == {"empty": True} and via in ("manual", "host.browser") and action in ("playlist", "search"):
            return {"empty": True}
        rows = data.get("items") if via != API else data.get(api.rows_key(action, params))
        if not isinstance(rows, list):
            return {"error": "NO_CONTENT"}
        if via != API and action == "playlist" and params["target"] != "manual":
            if playlist_id(data.get("dissId")) != playlist_id(params["target"]):
                raise ValueError("请核实提供的歌单 ID")
        out = {"missing": [], "truncated": via != API and data.get("truncated") is True}
    missing, items, seen = out["missing"], [], set()
    kind = _kind(action, params)
    for row in rows[:params["limit"]]:
        item = _item(row, kind, allow_no_id=via != API)
        if not item:
            missing.append("invalid_items")
            continue
        if "mid" not in item:
            missing.append("song_id")
        elif item["mid"] in seen:
            missing.append("duplicate_ids")
            continue
        else:
            seen.add(item["mid"])
        items.append(item)
    if len(rows) > params["limit"] or out.get("truncated"):
        missing.append(action)
    if not items and out.get("page_info", {}).get("interruption"):
        return {"error": out["page_info"]["interruption"]}
    out.update(items=items, missing=list(dict.fromkeys(missing)))
    return out


def parse(action, params, data, via):
    return data["items"], data["missing"]


def read_metadata(data):
    return {"page_info": data["page_info"]} if "page_info" in data else {}


def stop_reason(action, via, data, result):
    if (action, via) in PAGED_PATHS:
        info = data.get("page_info", {})
        if info.get("has_more") is False and not result["missing"]:
            return "end_of_list"
        if action in result["missing"] and len(result["items"]) < result["input"]["limit"]:
            return "tool_limit"
    return None


def _check_item(item, kind, allow_no_id=False):
    mid_key, title_key = KINDS[kind]
    raw = {"singerName": item.get("artist"), "albumName": item.get("album"),
           mid_key: item.get("mid"), title_key: item.get("title")}
    if _item(raw, kind, allow_no_id) != item:
        raise ValueError("曲目、歌手或链接与 QQ 音乐标识不符")


def _check_report(item, period):
    optional = {"day": {"daily_seconds"}, "week": {"daily_average_seconds"}, "month": {"niche_percent", "new_count"}}
    required = {"scope", "period", "artists", "songs", "genres"}
    if (item.get("scope") != "aggregate" or item.get("period") != period
            or not required <= item.keys() <= required | optional[period]
            or any(not _number(item[k]) for k in item.keys() - required)
            or item.get("niche_percent", 0) > 100
            or not all(isinstance(item[k], list) for k in ("artists", "songs", "genres"))):
        raise ValueError("听歌报告格式或周期不符")
    for field, label, count in (("artists", "artist", "seconds"), ("genres", "name", "count")):
        for row in item[field]:
            if (not isinstance(row, dict) or set(row) != {label, count} or not _number(row[count])
                    or not row[label] or _text(row[label]) != row[label]):
                raise ValueError("报告统计项不合法")
    for row in item["songs"]:
        if not isinstance(row, dict) or not _number(row.get("plays")):
            raise ValueError("歌曲播放次数不合法")
        _check_item({k: v for k, v in row.items() if k != "plays"}, "song", True)


def validate_receipt(raw):
    action, params, items = raw["action"], raw["input"], raw["items"]
    via = raw["via"][0] if raw["via"] else None
    coverage = raw.get("coverage")
    if (not isinstance(coverage, dict) or coverage.get("limit") != params.get("limit")
            or not set(raw["missing"]) <= {action, "invalid_items", "song_id", "duplicate_ids", "page_sequence",
                                           "total_mismatch", "paging", "top_artists", "top_songs", "genres"}):
        raise ValueError("音乐回执须保留读取范围")
    if action == "report":
        if len(items) > 1:
            raise ValueError("一个周期只接受一份报告")
        for item in items:
            _check_report(item, params["period"])
            for key, gap in (("artists", "top_artists"), ("songs", "top_songs"), ("genres", "genres")):
                if key != "genres" or params["period"] == "month":
                    if (not item[key]) != (gap in raw["missing"]):
                        raise ValueError("报告缺项与内容不符")
    else:
        for item in items:
            _check_item(item, _kind(action, params), via != API)
        ids = [item["mid"] for item in items if "mid" in item]
        if len(ids) != len(set(ids)) or (len(ids) < len(items) and "song_id" not in raw["missing"]):
            raise ValueError("重复或缺少歌曲编号")
    if (action, via) in PAGED_PATHS and (items or raw["status"] == "empty"):
        info = raw.get("page_info")
        fields = {"has_more", "pages", "total", "returned_raw"}
        if action == "playlist":
            fields.add("playlist_id")
            if not isinstance(info, dict) or info.get("playlist_id") != playlist_id(params["target"]):
                raise ValueError("分页信息与目标歌单不符")
        if (not isinstance(info, dict) or not fields <= info.keys() <= fields | {"interruption"}
                or not _number(info["pages"]) or not 1 <= info["pages"] <= api.MAX_PAGES
                or not _number(info["returned_raw"]) or info["returned_raw"] < len(items)
                or (info["total"] is not None and not _number(info["total"]))
                or (info["has_more"] is not None and type(info["has_more"]) is not bool)):
            raise ValueError("歌单或搜索分页信息有误")
        if "interruption" in info and (not raw["missing"] or not info["interruption"] or
                                      api.failure({"error": info["interruption"]}) != info["interruption"]):
            raise ValueError("无效的中断记录")
        complete = (info["has_more"] is False and info["returned_raw"] == len(items)
                    and (action == "search" or info["total"] == len(items)) and not raw["missing"])
        if ((coverage.get("stop_reason") in ("end_of_list", "empty")) != complete
                or (not complete and not raw["missing"])):
            raise ValueError("分页信息与读取范围矛盾")
    elif "page_info" in raw:
        raise ValueError("该路径没有分页信息")
