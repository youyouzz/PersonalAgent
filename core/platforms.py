"""Public source API and CLI. Route and normalize never execute a tool."""

import argparse
import json
import sys

from core.adapters import SOURCES, SELF_ROUTED, SourceAdapter, adapter, get_adapter
from core.errors import BLOCK, FAIL, SKIP, EXECUTABLES
from core.execution import execute
from core.preflight import describe_action, doctor, local_availability, local_check
from core.receipts import read_json, timestamp
from core.routing import capabilities, routes


def plan(source, action, params, have, *, local=False):
    return get_adapter(source).plan(action, params, have, local=local)


def normalize(source, action, params, via, data, *, observed_at=None, exit_code=0):
    return get_adapter(source).normalize(action, params, via, data, observed_at=observed_at,
                                         exit_code=exit_code)


def validate_result(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("source"), str):
        raise ValueError("回执须标明已登记的来源")
    return get_adapter(raw["source"]).validate_result(raw)


def _print_digest_pages(digest):
    """Let a host with a bounded tool window consume one read without a file or a refetch."""
    for block in digest["blocks"]:
        if block["number"] > 1 and not sys.stdin.readline():
            print("字幕尚未全部交付，不能当作全文总结", file=sys.stderr)
            return 1
        print(json.dumps({**digest, "blocks": [block]}, ensure_ascii=False, allow_nan=False), flush=True)
    return 0


def source_main(source, argv):
    cli = argparse.ArgumentParser(prog=f"source {source}", description="生成只读路径、整理回执或显式执行一次查询")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="检查本地命令、清单和可选依赖，不登录或联网")
    info = commands.add_parser("describe", help="查看动作参数、读取范围、登录与额度要求和本机依赖")
    info.add_argument("--action", choices=adapter(source).ACTIONS, required=True)
    extra = getattr(adapter(source), "EXTRA_PARAMS", {})
    for cmd in ("route", "normalize", "run", "check-call"):
        op = commands.add_parser(cmd, allow_abbrev=False)
        op.add_argument("--action", choices=adapter(source).ACTIONS, required=True)
        op.add_argument("--query")
        op.add_argument("--target")
        op.add_argument("--city")
        op.add_argument("--limit", type=int, help="默认值和单位见 describe")
        for name, choices in extra.items():
            op.add_argument("--" + name, choices=choices)
        if cmd == "route":
            op.add_argument("--have", action="append", default=[], help="已获准的读取路径，可重复")
            op.add_argument("--local", action="store_true", help="排除本机确定缺少的工具和子命令")
        if cmd in ("normalize", "run"):
            op.add_argument("--via", required=True)
            if getattr(adapter(source), "CAPTION_READER", None):
                output = op.add_mutually_exclusive_group()
                output.add_argument("--for-digest", nargs="?", const="all",
                                    choices=("all", "paged") if cmd == "run" else ("all",),
                                    help="将完整字幕分块交给宿主 AI。run 可选 paged，每输入一行取下一块")
                if cmd == "run":
                    output.add_argument("--copy", choices=("plain", "timed"), nargs="?", const="plain",
                                        help="macOS 复制整条字幕到剪贴板，plain 为纯文本，timed 带起止时间")
        if cmd == "normalize":
            op.add_argument("--observed-at")
            op.add_argument("--exit-code", type=int, default=0)
        if cmd == "run":
            op.add_argument("--allow-metered", action="store_true", help="已确认可使用该路径额度")
            if getattr(adapter(source), "REQUIRES_MEDIA_BLOCK", ()):
                op.add_argument("--media-blocked", action="store_true",
                                help="宿主已阻止音视频网络请求。此参数仅声明现状，不会配置浏览器")
    a = cli.parse_args(argv)
    for_digest = getattr(a, "for_digest", None)
    if for_digest and a.action != "read":
        cli.error("--for-digest 只接受已有字幕，不能用搜索结果生成视频总结")
    try:
        params = {k: v for k, v in vars(a).items()
                  if k in ("query", "target", "city", "limit", *extra) and v is not None}
        if a.command == "doctor":
            out = doctor(source)
        elif a.command == "describe":
            out = describe_action(source, a.action)
        elif a.command == "route":
            out = plan(source, a.action, params, a.have, local=a.local)
        elif a.command == "check-call":
            call = read_json(sys.stdin)
            if call not in routes(source, a.action, params):
                raise ValueError("调用和已登记的只读路径不一致")
            out = {"allowed": True}
        elif a.command == "normalize":
            out = normalize(source, a.action, params, a.via, read_json(sys.stdin),
                            observed_at=a.observed_at, exit_code=a.exit_code)
        else:
            out = execute(source, a.action, params, a.via, allow_metered=a.allow_metered,
                          media_blocked=getattr(a, "media_blocked", False), copy_mode=getattr(a, "copy", None))
        if for_digest and out["items"]:
            from core.video import digest_input
            out = digest_input(out)
            if for_digest == "paged":
                return _print_digest_pages(out)
        print(json.dumps(out, ensure_ascii=False, allow_nan=False))
        if getattr(a, "copy", None) and not out.get("copied"):
            return 1
    except ValueError as exc:
        cli.error(str(exc))
    except (TypeError, KeyError, IndexError, OverflowError):
        cli.error("请检查工具返回的字段和类型")
    return 0
