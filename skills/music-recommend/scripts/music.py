"""CLI for offline profiling/ranking and explicit read-only QQ Music sessions."""

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core import platforms
from sources.qqmusic import adapter as qq
from rank import VERSIONS, rank
from taste import profile, unpack


def requests(args):
    steps = []
    for target in args.playlist:
        steps.append(("library", "playlist", {"target": target, "limit": args.library_limit}))
    for period in dict.fromkeys(args.period):
        steps.append(("reports", "report", {"period": period}))
    for action in ("daily", "radio"):
        if getattr(args, action):
            steps.append(("candidates", action, {}))
    for query in args.query:
        steps.append(("candidates", "search", {"query": query}))
    for target in args.candidate_playlist:
        steps.append(("candidates", "playlist", {"target": target, "limit": 100}))
    if getattr(args, "scene_playlist", None):
        if not args.scene:
            raise ValueError("请用 --scene 指定该歌单对应的场景")
        steps.append(("candidates", "playlist", {"target": args.scene_playlist, "limit": 100}))
    if not 1 <= len(steps) <= 12:
        raise ValueError("请明确指定本轮要读取的 1 至 12 个歌单、报告或候选来源")
    return steps


def session(args):
    plans, observations = [], []
    via = qq.API
    steps = requests(args)
    for role, action, params in steps:
        if params.get("target") == "manual" and args.command != "plan":
            raise ValueError("离线材料请使用 normalize 后交给 profile 或 rank")
        local = args.command != "plan" or args.local
        paths = args.have if args.command == "plan" else [args.via]
        plan = platforms.plan("qqmusic", action, params, paths, local=local)
        plans.append(dict(plan, role=role))
    if args.command == "plan":
        return {"executed": False, "reads": plans}
    if args.command == "recommend" and not any(p["role"] == "candidates" for p in plans):
        raise ValueError("请指定候选来源，例如 --daily、--radio、--query 或 --candidate-playlist")
    stopped = False
    for (role, action, params), plan in zip(steps, plans):
        if stopped or not plan["steps"]:
            result = platforms.normalize("qqmusic", action, params, via,
                                         {"error": "SOURCE_STOPPED" if stopped else "NO_ROUTE"})
        else:
            result = platforms.execute("qqmusic", action, params, via)
        platforms.validate_result(result)
        observations.append({"role": role, "result": result})
        if result["status"] == "blocked" or result.get("page_info", {}).get("interruption") in platforms.BLOCK:
            stopped = True
    out = {"observations": observations}
    if getattr(args, "scene_playlist", None):
        out["notes"] = {song["mid"]: {"scenes": [args.scene], "basis": "来自为该场景指定的歌单"}
                        for song in observations[-1]["result"]["items"]}
    return out


def positive(value):
    number = int(value)
    if not 1 <= number <= 100:
        raise argparse.ArgumentTypeError("请输入 1 到 100 之间的整数")
    return number


def main():
    parser = argparse.ArgumentParser(description="QQ 音乐偏好分析与推荐，默认不保存个人数据", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("profile", "从标准输入的回执分析偏好，离线"),
                            ("rank", "从标准输入的回执筛选并排序，离线"),
                            ("plan", "只生成读取计划，不调用接口"),
                            ("collect", "只读指定来源并把回执交给下一步，不保存"),
                            ("recommend", "读取指定来源并直接推荐")):
        cmd = commands.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        if name in ("plan", "collect", "recommend"):
            if name == "plan":
                cmd.add_argument("--local", action="store_true")
                cmd.add_argument("--have", action="append", default=[])
            else:
                cmd.add_argument("--via", required=True, choices=[qq.API])
            cmd.add_argument("--playlist", action="append", default=[], help="作为收藏样本的歌单 ID 或链接，可重复")
            cmd.add_argument("--library-limit", type=int, default=qq.DEFAULTS["playlist"])
            cmd.add_argument("--period", action="append", choices=tuple(qq.api.PERIODS), default=[])
            cmd.add_argument("--daily", action="store_true", help="读取每日推荐")
            cmd.add_argument("--radio", action="store_true", help="读取猜你喜欢")
            cmd.add_argument("--query", action="append", default=[], help="搜索歌曲补充候选，可重复")
            cmd.add_argument("--candidate-playlist", action="append", default=[], help="仅作候选，不当作个人收藏")
            cmd.add_argument("--scene-playlist", help="为本次场景指定的候选歌单 ID 或链接")
            cmd.add_argument("--scene", help="在本机匹配曲目注释，不将场景文字提交给平台")
        if name in ("rank", "recommend"):
            cmd.add_argument("--count", type=positive, default=30)
            cmd.add_argument("--max-per-artist", type=positive, default=2)
            cmd.add_argument("--exclude-artist", action="append", default=[])
            cmd.add_argument("--exclude-version", action="append", choices=tuple(VERSIONS), default=[])
            cmd.add_argument("--new-artists", action="store_true", help="排除已知收藏和榜单中的歌手")
            if name == "rank":
                cmd.add_argument("--scene", help="在本机匹配曲目注释")
            cmd.add_argument("--strict-scene", action="store_true", help="仅保留有场景依据的候选")
    args = parser.parse_args()
    try:
        if getattr(args, "strict_scene", False) and not args.scene:
            raise ValueError("--strict-scene 需要 --scene")
        if getattr(args, "scene", None) is not None and (
                not args.scene.strip() or not args.scene.isprintable() or len(args.scene) > 60):
            raise ValueError("请用 1 至 60 字描述场景")
        if args.command in ("profile", "rank"):
            data = platforms.read_json(sys.stdin)
        else:
            data = session(args)
        if args.command in ("plan", "collect"):
            out = data
        else:
            batch = unpack(data)
            if args.command == "profile":
                out = profile(batch[0], batch[1], batch[3])
            else:
                out = rank(batch, count=args.count, scene=args.scene, max_per_artist=args.max_per_artist,
                           exclude_artist=args.exclude_artist, exclude_version=args.exclude_version,
                           new_artists=args.new_artists, strict_scene=args.strict_scene)
        print(json.dumps(out, ensure_ascii=False, allow_nan=False))
    except ValueError as exc:
        parser.error(str(exc))
    except (TypeError, KeyError, IndexError, AttributeError, OverflowError):
        parser.error("请检查音乐回执的用途、字段和类型")


if __name__ == "__main__":
    main()
