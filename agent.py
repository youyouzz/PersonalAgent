"""Local PersonalAgent entry point. The host supplies the model and authorized tools."""

import argparse
import json
import subprocess
import sys

from core.catalog import ROOT, bundle, load


def main():
    parser = argparse.ArgumentParser(description="PersonalAgent · 查看平台和技能，运行本地工具，构建独立技能包")
    try:
        catalog = load()
        commands = parser.add_subparsers(dest="command", required=True)
        commands.add_parser("list", help="列出可用的平台源、动作与技能")
        for command, title in (("source", "调用平台工具"), ("skill", "运行领域技能")):
            child = commands.add_parser(command, help=title)
            child.add_argument("name", choices=catalog[command + "s"])
            child.add_argument("args", nargs=argparse.REMAINDER)
        pack = commands.add_parser("pack", help="生成可独立安装的 dist/<技能名>.zip")
        pack.add_argument("name", choices=catalog["skills"])
        args = parser.parse_args()
        if args.command in ("source", "skill"):
            kind = args.command + "s"
            script = ROOT / kind / args.name / catalog[kind][args.name]["entry"]
            return subprocess.call([sys.executable, "-B", str(script), *args.args])
        output = catalog if args.command == "list" else bundle(catalog, args.name)
        print(json.dumps(output, indent=2, ensure_ascii=False))
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
