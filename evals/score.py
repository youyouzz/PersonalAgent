"""汇总人工评审标记。和评审记录同目录的评分卡.md 定义本案的检查项。"""

import re
import sys
from pathlib import Path


def read_marks(path):
    marks = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^- \[([ xX-])\] ([A-DR][1-9][0-9]*)\s+", line)
        if match:
            mark, key = match.groups()
            if key in marks:
                raise ValueError(f"{path.name} 重复标记 {key}")
            marks[key] = mark.lower()
    return marks


def score(path):
    expected = read_marks(path.with_name("评分卡.md"))
    marks = read_marks(path)
    groups = {g: [k for k in expected if k.startswith(g)] for g in "ABCDR"}
    if not all(groups.values()) or len(expected) - len(groups["R"]) != 20:
        raise ValueError("评分卡应含 A–D 四组共 20 项，以及 R 组严重误导检查")
    if marks.keys() != expected.keys():
        raise ValueError("与评分卡不符，请核对编号 " + "、".join(sorted(expected.keys() ^ marks.keys())))
    pending = [k for k in expected if marks[k] == " "]
    if pending:
        raise ValueError("尚未评完 " + "、".join(pending))

    failures = [k for k in groups.pop("R") if marks[k] == "-"]
    points = 0
    weak = []
    for name, keys in groups.items():
        count = sum(marks[k] == "x" for k in keys)
        points += count * 5
        print(f"{name}  {count * 5}/{len(keys) * 5}")
        if count * 2 < len(keys):
            weak.append(name)

    print(f"总分 {points}/100")
    if points < 80:
        print("总分未达 80 分")
    if weak:
        print("得分不足一半的组别 " + "、".join(weak))
    if failures:
        print("严重误导 " + "、".join(failures))
    passed = points >= 80 and not weak and not failures
    print("通过" if passed else "未通过")
    return 0 if passed else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("用法 python3 evals/score.py <评审记录.md>", file=sys.stderr)
        sys.exit(2)
    try:
        sys.exit(score(Path(sys.argv[1])))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(2)
