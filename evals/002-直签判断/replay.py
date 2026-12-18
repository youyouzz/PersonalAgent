"""Render one blind prompt or compose the reviewer's cumulative facts, without writing files."""

import argparse
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent


def prompt(number):
    text = (HERE / "题面.md").read_text(encoding="utf-8")
    rounds = re.findall(r"^```text\n(.*?)\n```$", text, re.M | re.S)
    current = rounds[number - 1]
    if number == 4:
        return current
    filename = f"r{number}-receipts.json"
    marker = "{{" + filename + "}}"
    if current.count(marker) != 1:
        raise ValueError(f"题面应包含一次 {marker}")
    return current.replace(marker, (HERE / filename).read_text(encoding="utf-8").strip())


def facts(number):
    rows = []
    for i in range(1, number + 1):
        rows.extend(json.loads((HERE / f"r{i}-facts.json").read_text(encoding="utf-8")))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="输出本轮题面或评审用的累计事实")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prompt", help="只含本轮出题材料").add_argument("number", type=int, choices=range(1, 5))
    commands.add_parser("facts", help="评审专用").add_argument("number", type=int, choices=range(1, 4))
    args = parser.parse_args()
    if args.command == "prompt":
        print(prompt(args.number))
    else:
        print(json.dumps(facts(args.number), ensure_ascii=False))
