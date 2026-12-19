"""Local PersonalAgent entry point. The host supplies the model and authorized tools."""

import argparse
import json
import subprocess
import sys

from core.catalog import ROOT, load


def main():
    parser = argparse.ArgumentParser(description="PersonalAgent · 查看平台和技能，运行本地工具")
    try:
        catalog = load()
        commands = parser.add_subparsers(dest="command", required=True)
        commands.add_parser("list", help="列出可用的平台源、动作与技能")
        for command, title in (("source", "调用平台工具"), ("skill", "查看技能说明或运行技能脚本")):
            child = commands.add_parser(command, help=title)
            child.add_argument("name", choices=catalog[command + "s"])
            child.add_argument("args", nargs=argparse.REMAINDER)
        args = parser.parse_args()
        if args.command == "list":
            print(json.dumps(catalog, indent=2, ensure_ascii=False))
            return 0
        kind = args.command + "s"
        entry = ROOT / kind / args.name / catalog[kind][args.name]["entry"]
        if args.command == "skill" and entry.name == "SKILL.md":
            if args.args not in ([], ["-h"], ["--help"]):
                parser.error(f"{args.name} 由宿主助手执行。此命令仅显示技能说明，不接收任务参数")
            print(entry.read_text(encoding="utf-8"), end="")
            return 0
        if args.command == "source" and entry.name == "adapter.py":
            from core.platforms import source_main
            return source_main(args.name, args.args)
        return subprocess.call([sys.executable, "-B", str(entry), *args.args])
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
