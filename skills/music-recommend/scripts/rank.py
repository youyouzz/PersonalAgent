"""Deterministic filtering and ranking over QQ Music evidence. No network or storage."""

from collections import Counter
import re

from sources.qqmusic.adapter import API
from taste import artists, identity, norm, profile, unique

WEIGHTS = {"library": 25, "recent": 25, "scene": 20, "similarity": 15, "discovery": 10}
SOURCES = {"daily": "每日推荐", "radio": "猜你喜欢", "search": "歌曲搜索", "playlist": "候选歌单"}
VERSIONS = {"live": r"\blive\b|现场", "remix": r"remix|混音", "cover": r"\bcover\b|翻唱",
            "instrumental": r"伴奏|纯音乐|instrumental"}


def _signals(library, reports):
    counts, recent, genres, evidence = Counter(), Counter(), Counter(), {}
    for song in unique(library):
        counts.update(artists(song["artist"]))
    for period, report in reports.items():
        # Reports overlap. Use the strongest individual signal, never add listening times.
        weight = {"month": 0.7, "week": 0.9, "day": 1.0}[period]
        for rows, unit in ((report["artists"], "seconds"), (report["songs"], "plays")):
            peak = max((r[unit] for r in rows), default=0) or 1
            for row in rows:
                for artist in artists(row["artist"]):
                    strength = weight * row[unit] / peak
                    if strength > recent[artist]:
                        recent[artist] = strength
                        label = {"day": "日报", "week": "周报", "month": "月报"}[period]
                        fact = (f"《{row['title']}》播放 {row[unit]} 次" if unit == "plays"
                                else f"{row['artist']} 累计收听 {row[unit]} 秒")
                        evidence[artist] = label + "中" + fact
        for row in report["genres"]:
            genres[norm(row["name"])] = row["count"]
    return counts, recent, genres, evidence


def _evaluate(candidate, note, signals, seeds, scene):
    counts, recent, genres, evidence = signals
    song = candidate["song"]
    names = artists(song["artist"])
    known = max((counts[a] for a in names), default=0)
    played = max((recent[a] for a in names), default=0)
    scores, reasons = {}, []
    if counts:
        scores["library"] = known / max(counts.values())
    if recent:
        scores["recent"] = played / max(recent.values())
    if known:
        reasons.append(f"已读收藏中有该歌手的 {known} 首作品")
    if played:
        reasons.append("同一歌手，" + evidence[max(names, key=lambda a: recent[a])])
    if counts or recent:
        scores["discovery"] = float(not (known or played))
    matched = next((seeds[m] for m in note.get("similar_to", []) if m in seeds), None)
    genre = next((g for g in note.get("genres", []) if genres[norm(g)]), None)
    scene_match = bool(scene and norm(scene) in {norm(s) for s in note.get("scenes", [])})
    if scene:
        scores["scene"] = float(scene_match)
    if scene_match:
        reasons.append("场景匹配（推断）：" + scene)
    if matched:
        reasons.append("与《" + matched["title"] + "》相似（推断）")
    if genre:
        reasons.append("曲风注释与月报中的 " + genre + " 相符")
    if genre or matched:
        scores["similarity"] = 1.0 if matched else 0.8
    if scene_match or genre or matched:
        reasons.append(note["basis"])
    origins = list(dict.fromkeys(s["action"] for s in candidate["sources"]))
    reasons.append("候选来自" + "、".join(SOURCES[a] for a in origins))
    if known or played:
        group = "熟悉歌手"
    elif matched or genre or scene_match or "daily" in origins or "radio" in origins:
        group = "平台或主题推荐"
    else:
        group = "探索"
    score = sum(WEIGHTS[k] * v for k, v in scores.items()) / (sum(WEIGHTS[k] for k in scores) or 1)
    return dict(candidate, group=group, score=round(score, 4), reasons=reasons, scene_match=scene_match)


def rank(data, *, count=30, scene=None, max_per_artist=2, exclude_artist=(), exclude_version=(),
         new_artists=False, strict_scene=False):
    library, reports, candidates, reads, notes, blocked = data
    result = profile(library, reports, reads)
    signals = _signals(library, reports)
    familiar = set(signals[0]) | set(signals[1])
    saved_ids = {s["mid"] for s in library if s.get("mid")}
    saved_names = {identity(s) for s in library}
    seeds = {s["mid"]: s for s in library + [s for r in reports.values() for s in r["songs"]] if s.get("mid")}
    excluded = {norm(a) for a in exclude_artist}
    stats, pool, pending, rejected = Counter(), {}, [], set()
    for song, action, via, order in candidates:
        mid, names = song.get("mid"), artists(song["artist"])
        if not names or mid in blocked or excluded.intersection(names) or norm(song["artist"]) in excluded:
            stats["excluded"] += 1
        elif mid in saved_ids or identity(song) in saved_names:
            stats["saved"] += 1
        elif new_artists and familiar.intersection(names):
            stats["known_artist"] += 1
        elif any(re.search(VERSIONS[v], song["title"], re.I) for v in exclude_version):
            stats["version"] += 1
        elif via not in (API, "host.browser") or not mid:
            stats["unverified"] += 1
            pending.append({"title": song["title"], "artist": song["artist"]})
        else:
            origin = {"action": action, "read": order}
            if mid in pool:
                if identity(pool[mid]["song"]) != identity(song):
                    rejected.add(mid)
                pool[mid]["sources"].append(origin)
                stats["duplicate"] += 1
            else:
                pool[mid] = {"song": song, "sources": [origin]}
    for mid in rejected:
        del pool[mid]
        stats["conflicting_id"] += 1
    ranked = [_evaluate(row, notes.get(mid, {}), signals, seeds, scene) for mid, row in pool.items()]
    ranked.sort(key=lambda item: (item["scene_match"], item["score"], len(item["sources"])), reverse=True)
    selected, seen, used = [], set(), Counter()
    # Soft quotas keep the default 15/10/5 mix when supported by the observations.
    targets = {"熟悉歌手": (count + 1) // 2, "探索": count // 6}
    targets["平台或主题推荐"] = count - targets["熟悉歌手"] - targets["探索"]
    groups = Counter()
    for row in ranked:
        if strict_scene and not row["scene_match"]:
            stats["scene_missing"] += 1
            continue
        song = row["song"]
        key, names = identity(song), artists(song["artist"])
        if key in seen:
            stats["same_work"] += 1
            continue
        if any(used[a] >= max_per_artist for a in names):
            stats["artist_cap"] += 1
            continue
        seen.add(key)
        used.update(names)
        selected.append(row)
    # Within the same scene tier, first fill each group, then redistribute unfilled slots.
    chosen = []
    for matched in (True, False):
        reserve = []
        for row in selected:
            if row["scene_match"] != matched or len(chosen) == count:
                continue
            group = row["group"]
            if groups[group] < targets[group]:
                chosen.append(row)
                groups[group] += 1
            else:
                reserve.append(row)
        chosen.extend(reserve[:count - len(chosen)])
    warnings = []
    if not familiar:
        warnings.append("缺少可用的收藏或听歌偏好，只能依据候选来源和本轮注释筛选")
    if scene and any(not item["scene_match"] for item in chosen):
        warnings.append("部分候选缺少场景依据，已排在后面，不能视作已确认匹配")
    if len(chosen) < count:
        warnings.append("符合条件的可核实曲目不足，未用重复或未核实曲目补齐")
    return {"requested": count, "returned": len(chosen), "scene": scene, "songs": chosen,
            "groups": dict(Counter(s["group"] for s in chosen)), "filtered": dict(stats),
            "pending": pending, "warnings": warnings, "profile": result}
