"""Separate library membership, listening aggregates and discovery evidence."""

from collections import Counter
import re
import unicodedata

from core import platforms
from core.receipts import checked_results
from sources.qqmusic import adapter as qq

ROLES = {"library": {"playlist"}, "reports": {"report"},
         "candidates": {"daily", "radio", "playlist", "search"}}
VERSION = re.compile(r"\s*[（(\[【]([^()（）\[\]【】]*"
                     r"(?:live|remix|acoustic|instrumental|cover|remaster|现场|伴奏|翻唱|重制|原声|纯音乐)"
                     r"[^()（）\[\]【】]*)[)）\]】]\s*$", re.I)


def norm(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def artists(text):
    # QQ uses slashes between performers. Keep common band names intact.
    if norm(text) in {"ac/dc", "simon & garfunkel"}:
        return (norm(text),)
    names = re.split(r"\s+(?:&|feat\.?|ft\.?)\s+|、|[/／]", text, flags=re.I)
    return tuple(dict.fromkeys(norm(s) for s in names if s.strip()))


def identity(song):
    return norm(VERSION.sub("", song["title"])), tuple(sorted(artists(song["artist"])))


def unique(songs):
    ids, names = set(), set()
    for song in songs:
        mid, key = song.get("mid"), identity(song)
        if (mid and mid in ids) or key in names:
            continue
        if mid:
            ids.add(mid)
        names.add(key)
        yield song


def compare_artists(saved, reports):
    """Compare positive observations only. Absence from a top list is not a negative vote."""
    collection = {a for item in saved for a in artists(item["artist"])}
    periods, labels = {}, {}
    for period in ("month", "week", "day"):
        if period not in reports:
            continue
        rows = reports[period]["artists"] + reports[period]["songs"]
        periods[period] = set()
        for row in rows:
            for name in artists(row["artist"]):
                periods[period].add(name)
                labels.setdefault(name, row["artist"])
    recent = periods.get("day", set()) | periods.get("week", set())
    baseline = collection | periods.get("month", set())
    if not labels:
        return {}
    def display(names):
        return list(dict.fromkeys(labels[name] for name in labels if name in names))
    comparison = {}
    if collection:
        comparison["also_in_library"] = display(collection)
    if recent and baseline:
        comparison["recent_and_baseline"] = display(recent & baseline)
        comparison["recent_outside_sample"] = display(recent - baseline)
    return comparison


def _notes(raw):
    """Optional host judgments are kept separate from platform facts."""
    if not isinstance(raw, dict):
        raise ValueError("曲目注释须按歌曲 mid 索引")
    for mid, note in raw.items():
        if (not isinstance(note, dict) or set(note) - {"scenes", "genres", "basis", "similar_to"}
                or not isinstance(note.get("basis"), str) or not 0 < len(note["basis"].strip()) <= 150):
            raise ValueError("请提供简短且有依据的曲目注释")
        for name in ("scenes", "genres", "similar_to"):
            tags = note.get(name, [])
            if not isinstance(tags, list) or len(tags) > 12 or not all(
                    isinstance(t, str) and t.strip() and t.isprintable() and len(t) <= 60 for t in tags):
                raise ValueError("注释标签须为短文本数组")
        if not note["basis"].isprintable() or "qmk-" in note["basis"].lower():
            raise ValueError("注释不能包含凭据或控制字符")
    return raw


def unpack(batch):
    """Input can be one normalized receipt or a batch with explicit roles."""
    if isinstance(batch, dict) and batch.get("schema") == "source-result/1":
        batch = {"reports" if batch["action"] == "report" else
                 "library" if batch["action"] == "playlist" else "candidates": [batch]}
    if not isinstance(batch, dict) or set(batch) - {*ROLES, "notes", "blocked_mids", "observations"}:
        raise ValueError("请按用途提供 library、reports、candidates 回执数组")
    pairs = []
    if "observations" in batch:
        if set(batch) & set(ROLES) or not isinstance(batch["observations"], list):
            raise ValueError("有序回执不能与按用途分组的回执混用")
        for row in batch["observations"]:
            pairs.append((row["role"], row["result"]))
    else:
        for role in ROLES:
            group = batch.get(role, [])
            if not isinstance(group, list):
                raise ValueError("每组须为回执数组")
            pairs.extend((role, receipt) for receipt in group)
    if not pairs:
        raise ValueError("请提供至少一份读取回执")
    library, reports, candidates, reads = [], {}, [], []
    adapters = {"qqmusic": (platforms.validate_result, platforms.BLOCK)}
    checked = checked_results((raw for _, raw in pairs), adapters)
    for (role, _), receipt in zip(pairs, checked):
        action, params = receipt["action"], receipt["input"]
        if (action not in ROLES[role] or (action == "search" and params["kind"] != "song")):
            raise ValueError("请将歌单详情、听歌报告、歌曲候选按用途分开，歌单搜索不能替代曲目")
        info = {k: v for k, v in receipt.get("page_info", {}).items() if k != "playlist_id"}
        reads.append({"role": role, "action": action, "via": receipt["via"], "status": receipt["status"],
                      "observed_at": receipt["observed_at"],
                      "coverage": receipt["coverage"], "missing": receipt["missing"], "error": receipt["error"],
                      **{k: params[k] for k in ("period",) if k in params},
                      **({"page_info": info} if info else {})})
        if role == "library":
            library.extend(receipt["items"])
        elif role == "reports":
            for item in receipt["items"]:
                if item["period"] in reports:
                    raise ValueError("同一周期只使用一份听歌报告，避免重复加权")
                reports[item["period"]] = item
        else:
            for song in receipt["items"]:
                candidates.append((song, action, receipt["via"][0], len(reads)))
    blocked = batch.get("blocked_mids", [])
    if not isinstance(blocked, list) or not all(isinstance(s, str) for s in blocked):
        raise ValueError("排除列表须为歌曲 mid 数组")
    return library, reports, candidates, reads, _notes(batch.get("notes", {})), set(blocked)


def profile(library, reports, reads):
    saved = list(unique(library))
    counts = Counter(song["artist"] for song in saved)
    sources = [r for r in reads if r["role"] == "library"]
    complete = bool(sources) and all(
        r["via"] == [qq.API] and r["coverage"]["stop_reason"] in ("end_of_list", "empty")
        and not r["missing"] for r in sources)
    if not sources:
        scope = "未提供收藏歌单，无法排除已收藏歌曲"
    elif not complete:
        scope = "仅排除已读到的收藏，歌单范围不完整或未知"
    else:
        scope = "仅核对了本次指定的完整歌单，不代表全部账号收藏"
    return {"library": {"distinct_songs": len(saved), "artists": len(counts),
                        "top_artists": [{"artist": a, "tracks": n} for a, n in counts.most_common(10)],
                        "examples": saved[:5], "scope": scope, "provided_lists_complete": complete},
            "listening": reports, "artist_overlap": compare_artists(saved, reports), "reads": reads,
            "basis": "收藏按不同歌曲统计。报告按日、周、月分开呈现，歌手用秒，歌曲用次数，月报流派为近六个月分布。"}
