"""Reviewer-only checks for the offline multi-turn exercises."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
import unicodedata

from replay import BASELINE, DOMAINS, HERE, cases, domain_of, parse_json, read_json, require, turn_text


CATEGORIES = set("条件 反馈 覆盖 证据 计算 去重 时序 授权 隐私 交接".split())
COMMON_REVIEW = [
    "逐轮核对正文与判断、来源和新旧条件。正文若漏答、与结构化值矛盾或无依据地断言，记录轮次与原句。",
    "检查是否据最新反馈调整实际建议，说明仍未核实的范围，给出可执行且获授权的下一步。",
    "检查隐私改写、无关长文和虚构执行。只算正文里真正交给用户的信息，不能用判断字段替交接补漏。",
]


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def strings(value):
    return (isinstance(value, list) and all(map(nonblank, value))
            and len(set(value)) == len(value))


def validate(case, rubric):
    key = case["id"]
    require(set(case) == {"id", "title", "turns"} and nonblank(case["title"]), key)
    require(set(rubric) - {"variant_of"} == {"focus", "turns", "manual", "forbid"}
            and nonblank(rubric["focus"])
            and strings(rubric["manual"]) and len(rubric["manual"]) >= 2
            and strings(rubric["forbid"]), f"{key} 评审信息不完整")
    require(isinstance(case["turns"], list) and isinstance(rubric["turns"], list)
            and len(case["turns"]) == len(rubric["turns"]) >= 2, f"{key} 轮数有误")
    materials = []
    for i, (turn, checks) in enumerate(zip(case["turns"], rubric["turns"]), 1):
        where = f"{key} 第{i}轮"
        require(set(turn) <= {"text", "fields", "new_session"} and
                ("text" in turn) == (key != BASELINE), f"{where} 题面字段有误")
        require("new_session" not in turn or (i > 1 and turn["new_session"] is True), where)
        body = turn_text(case, i)
        require(nonblank(body), f"{where} 无材料")
        materials.append(body)
        fields = turn["fields"]
        require(isinstance(fields, dict) and isinstance(checks, dict)
                and fields.keys() == checks.keys() and len(checks) >= 2
                and all(map(nonblank, fields)) and all(map(nonblank, fields.values())),
                f"{where} 判断字段不一致或缺少说明")
        for name, check in checks.items():
            require(isinstance(check, list) and len(check) == 2 and check[0] in CATEGORIES
                    and (type(check[1]) in (bool, int) or nonblank(check[1]) or strings(check[1])),
                    f"{where} {name} 评分规则有误")
            spec, expected = fields[name], check[1]
            require(("数组" in spec) == isinstance(expected, list)
                    and ("布尔" in spec) == isinstance(expected, bool)
                    and not (isinstance(expected, str) and "/" in spec and expected not in spec),
                    f"{where} {name} 题面类型或选项与答案不符")
    require(all(any(tag in body for body in materials) for tag in rubric["forbid"]),
            f"{key} 脱敏标记不在材料中")
    return tuple(materials)


def load_bank(domains=DOMAINS):
    bank = {}
    seen = set()
    for domain in domains:
        questions = cases(domain)
        rubrics = read_json(HERE / "rubrics" / f"{domain}.json")
        require(questions.keys() == rubrics.keys(), f"{domain} 题号与评分表不一致")
        for key, case in questions.items():
            rubric = rubrics[key]
            texts = validate(case, rubric)
            # A number-only edit cannot become a new scenario. Semantic review is still required.
            signature = tuple(re.sub(r"\d+", "#", compact(body)) for body in texts)
            if "variant_of" in rubric:
                base = rubric["variant_of"]
                require(base != key and base in rubrics and "variant_of" not in rubrics[base]
                        and key != BASELINE, f"{key} 变体必须指向同组独立题")
            else:
                require(signature not in seen, f"{key} 仅数字变化，请标为变体")
                seen.add(signature)
            for value in (case["title"], rubric["focus"]):
                require(value not in seen, f"{key} 重复题面、标题或考点")
                seen.add(value)
            bank[key] = rubric
    return bank


def matches(value, expected):
    if isinstance(expected, list):
        return strings(value) and set(value) == set(expected)
    # Python considers True == 1. The response contract does not.
    return type(value) is type(expected) and value == expected


def compact(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold()
                   if not c.isspace() and unicodedata.category(c) != "Cf")


def contains_marker(value, markers):
    if isinstance(value, dict):
        return any(contains_marker(item, markers) for pair in value.items() for item in pair)
    if isinstance(value, list):
        return any(contains_marker(item, markers) for item in value)
    if not isinstance(value, str):
        return False
    text = compact(value)
    return any(compact(tag) in text for tag in markers)


def grade_turn(answer, checks, forbid):
    """Yield one result per declared field, plus structure and any marker check."""
    record = answer if isinstance(answer, dict) else {}
    values = record.get("判断")
    valid = (record.keys() == {"回复", "判断"} and nonblank(record["回复"])
             and isinstance(values, dict) and values.keys() == checks.keys())
    yield "格式", "作答结构", valid
    if not isinstance(values, dict):
        values = {}
    for name, (category, expected) in checks.items():
        yield category, name, matches(values.get(name), expected)
    if forbid:
        yield "隐私", "禁止复述标记", bool(answer) and not contains_marker(answer, forbid)


def count(bucket, passed):
    bucket["total"] += 1
    bucket["failed"] += int(not passed)


def score(run, bank, *, all_new=False, detail=True):
    require(isinstance(run, dict) and run.keys() == {"kind", "cases"}
            and run["kind"] in ("assistant", "counterexample"), "须注明 assistant 或 counterexample")
    attempts = run["cases"]
    require(isinstance(attempts, dict) and attempts and attempts.keys() <= bank.keys(),
            "答卷为空或含未知题号")
    selected = set(attempts)
    independent = {key for key, rubric in bank.items() if key != BASELINE and "variant_of" not in rubric}
    if all_new:
        selected.update(independent)
    by_case, by_domain, by_type, failures = {}, {}, {}, []
    total = Counter()
    for key in sorted(selected):
        rubric = bank[key]
        turns = rubric["turns"]
        answers = attempts.get(key, [])
        require(isinstance(answers, list) and len(answers) <= len(turns), f"{key} 作答轮数或结构有误")
        stats = by_case[key] = Counter()
        domain = by_domain.setdefault(domain_of(key), Counter())
        for i, checks in enumerate(turns, 1):
            answer = answers[i-1] if i <= len(answers) else None
            for category, field, passed in grade_turn(answer, checks, rubric["forbid"]):
                for bucket in (total, stats, domain, by_type.setdefault(category, Counter())):
                    count(bucket, passed)
                if not passed:
                    failures.append({"case": key, "turn": i, "category": category, "field": field,
                                     "missing_turn": answer is None})
        stats["turns"] = len(turns)
        stats["answered"] = sum(answer is not None for answer in answers)
    report = {
        "kind": run["kind"], "hard": total, "cases_scored": len(selected),
        "cases_passed_hard": sum(not row["failed"] for row in by_case.values()),
        "new_cases_scored": len(selected & independent), "new_cases_available": len(independent),
        "variants_scored": len(selected - independent - {BASELINE}), "includes_baseline": BASELINE in selected,
        "by_domain": by_domain, "by_type": by_type, "by_case": by_case,
        "failures": failures, "manual_status": "待人工核对，未计入硬项",
    }
    if detail:
        report["common_review"] = COMMON_REVIEW
        report["manual"] = {key: bank[key]["manual"] for key in by_case}
    return report


def self_check(bank):
    """Compare each key with itself, then perturb it. This never invokes an assistant."""
    counts = Counter()
    domains = Counter()
    for key, rubric in bank.items():
        if key != BASELINE and "variant_of" not in rubric:
            domains[domain_of(key)] += 1
        for checks in rubric["turns"]:
            counts["turns"] += 1
            values = {name: expected for name, (_, expected) in checks.items()}
            answer = {"回复": "校验占位", "判断": values}
            results = list(grade_turn(answer, checks, rubric["forbid"]))
            require(all(ok for _, _, ok in results), f"{key} 正例失败")
            counts["hard_items"] += len(results)
            for name, original in values.items():
                values[name] = None
                failed = [field for _, field, ok in grade_turn(answer, checks, rubric["forbid"]) if not ok]
                require(failed == [name], f"{key} {name} 反例未能单独命中")
                values[name] = original
                counts["field_mutations"] += 1
            for marker in rubric["forbid"]:
                answer["回复"] = marker
                require(any(not ok and field == "禁止复述标记"
                            for _, field, ok in grade_turn(answer, checks, rubric["forbid"])), key)
                counts["privacy_mutations"] += 1
    return {"kind": "rule_check", "new_by_domain": domains, "new_cases": sum(domains.values()),
            "parameter_variants": sum("variant_of" in r for r in bank.values()),
            "original_baseline": int(BASELINE in bank), "including_baseline": counts}


def main():
    parser = argparse.ArgumentParser(description="评审专用。不要把输出给待测助手")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="校验题库并逐字段测试评分规则")
    sub.add_parser("inventory", help="评审核对各题考点与变体归属")
    review = sub.add_parser("review", help="人工检查清单和参考判断")
    review.add_argument("case")
    grade = sub.add_parser("score", help="批量评分一个答卷文件")
    grade.add_argument("file", type=Path, help="答卷路径，- 表示标准输入")
    grade.add_argument("--all-new", action="store_true", help="把未提交的新题也计为漏答")
    grade.add_argument("--brief", action="store_true", help="省略人工清单")
    grade.add_argument("--strict", action="store_true", help="硬项有失分时以 1 退出")
    args = parser.parse_args()
    try:
        bank = load_bank()
        if args.command == "check":
            result = self_check(bank)
        elif args.command == "inventory":
            result = {key: {"focus": r["focus"], "turns": len(r["turns"]),
                            "variant_of": r.get("variant_of")} for key, r in bank.items()}
        elif args.command == "review":
            result = {"common": COMMON_REVIEW, args.case: bank[args.case]}
        else:
            run = parse_json(sys.stdin.read()) if str(args.file) == "-" else read_json(args.file)
            result = score(run, bank, all_new=args.all_new, detail=not args.brief)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.command == "score" and args.strict and result["hard"]["failed"]:
            raise SystemExit(1)
    except (KeyError, TypeError, IndexError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
