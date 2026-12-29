"""Local project directory and personal follow-ups. The host reads approved sources."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core.receipts import read_json
from core.workspace import Store
from skills.chief.scripts.activity import inspect_project, location, project_entries

SCHEMA = "chief/1"
FIELDS = {
    "project": {"name", "root", "purpose", "aliases", "paths", "sources"},
    "item": {"title", "project", "status", "review_on", "due"},
}
META = {"schema", "type", "id", "rev"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def key(text):
    return unicodedata.normalize("NFKC", text).casefold()


def line(text, limit=160):
    require(isinstance(text, str) and 0 < len(text) <= limit and text == text.strip()
            and all(c.isprintable() or unicodedata.category(c) == "Zs" for c in text),
            "请使用简短单行文字，不带首尾空白")


def day(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def check_path(text, absolute=False):
    line(text, 1024)
    p = Path(text)
    require(p.is_absolute() == absolute and bool(p.name) and ".." not in p.parts
            and str(p) == text and not text.startswith("//"),
            "根目录须用绝对路径，入口须用根目录下的相对路径，不能包含 ..")


def validate_board(rows):
    """Validate the whole board and index the projects used for lookups and scans."""
    ids, names, projects = set(), {}, {}
    for row in rows:
        kind, uid, rev = row.get("type"), row.get("id"), row.get("rev")
        require(kind in FIELDS and set(row) <= META | FIELDS[kind], "未知记录类型或字段")
        require(isinstance(uid, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", uid)
                and uid not in ids, "id 须为唯一的短小写英文或数字代号，可含横线、下划线")
        ids.add(uid)
        require(type(rev) is int and rev > 0, "记录版本无效")
        if kind == "project":
            projects[uid] = row
            check_path(row.get("root"), absolute=True)
            line(row.get("purpose"))
            aliases, paths, sources = row.get("aliases", []), row.get("paths", {}), row.get("sources", [])
            require(isinstance(aliases, list) and isinstance(paths, dict) and isinstance(sources, list),
                    "aliases 和 sources 应为数组，paths 应为路径到说明的映射")
            for name in [uid, row.get("name"), *aliases]:
                line(name, 80)
                require(names.setdefault(key(name), uid) == uid, "项目名或别名与其他项目冲突")
            for relative, label in paths.items():
                check_path(relative)
                line(label)
            for source in sources:
                check_path(source)
        else:
            line(row.get("title"))
            require(row.get("status") in ("open", "waiting", "done"), "未知事项状态")
            for field in ("review_on", "due"):
                require(row.get(field) is None or day(row[field]), "日期须用 YYYY-MM-DD")
    for row in rows:
        if row["type"] == "item" and row.get("project") is not None:
            require(isinstance(row["project"], str) and row["project"] in projects,
                    "找不到关联项目，请使用登记的项目 id")
    return projects


def apply_patch(old, patch):
    kind = patch.get("type", old and old["type"])
    require(isinstance(kind, str) and kind in FIELDS and
            set(patch) <= FIELDS[kind] | {"id", "type", "rev"}, "类型或字段无效")
    require(old is None or kind == old["type"], "id 已用于另一类型")

    # A create without a revision can only be retried with the same full record.
    if "rev" not in patch:
        row = dict(patch, schema=SCHEMA, rev=old["rev"] if old else 1)
        if kind == "item":
            row.setdefault("status", "open")
        require(old is None or row == old, "id 已存在，更新请带当前 rev")
        return old or row

    require(old is not None, "找不到待更新记录")
    require(type(patch["rev"]) is int and patch["rev"] > 0, "版本无效")
    updated = {**old, **patch, "rev": old["rev"]}
    if updated != old:
        require(patch["rev"] == old["rev"], "版本冲突，请重新查看，整批未保存")
        updated["rev"] += 1
    return updated


def save(store, data, init):
    patches = data if isinstance(data, list) else [data]
    require(patches and all(isinstance(p, dict) and isinstance(p.get("id"), str) for p in patches),
            "请提供含 id 的记录或非空记录数组")
    affected = {p["id"] for p in patches}
    require(len(affected) == len(patches), "一批内每个 id 只改一次")
    require(init or store.read(), "未找到总管记录，请核对工作区，首次保存用 --init")

    def merge(rows):
        validate_board(rows)
        require(init or rows, "工作区已改变，请重新查看")
        current = {r["id"]: r for r in rows}
        for patch in patches:
            uid = patch["id"]
            current[uid] = apply_patch(current.get(uid), patch)
        result = list(current.values())
        validate_board(result)
        if result == rows:
            raise Unchanged
        return result

    try:
        rows = store.update(merge)
    except Unchanged:
        return {"changed": False}
    return {"changed": True, "revisions": {r["id"]: r["rev"] for r in rows if r["id"] in affected}}


class Unchanged(Exception):
    """Skip the Store replacement for a successful retry."""


def find(projects, text):
    line(text, 1024)
    target = Path(text)
    absolute = target.is_absolute()
    require(".." not in target.parts, "请提供不含 .. 的路径")
    q = key(text)
    if absolute:
        # The deepest registered root owns a path inside a nested checkout.
        projects = [r for r in projects if target.is_relative_to(r["root"])]
        depth = max((len(Path(r["root"]).parts) for r in projects), default=0)
        projects = [r for r in projects if len(Path(r["root"]).parts) == depth]

    def names(r):
        return [key(n) for n in [r["id"], r["name"], *r.get("aliases", [])]]

    for row in sorted(projects, key=lambda r: q not in names(r)):
        root, paths = Path(row["root"]), row.get("paths", {})
        entries = project_entries(row)
        if absolute:
            hits = [p for p in entries if target.is_relative_to(root / p)]
            hits = sorted(hits, key=len, reverse=True)[:1]
        else:
            hits = [p for p in entries if q in key(p) or q in key(paths.get(p, ""))]
            fields = names(row) + [key(row["purpose"]), key(root.name)]
            if not hits and not any(q in field for field in fields):
                continue
        result = dict(row, root_status=location(root), matches=hits,
                      locations={p: location(root / p) for p in entries})
        if absolute:
            result["query_status"] = location(target)
        yield result


def timing(row, today):
    if row["status"] == "done":
        return "done"
    if row.get("due") and row["due"] <= today:
        return "due"
    if row.get("review_on"):
        return "review" if row["review_on"] <= today else "later"
    return row["status"]


def view(store, args):
    rows = store.read()
    projects = list(validate_board(rows).values())
    today = args.today or datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    require(day(today), "日期须用 YYYY-MM-DD")
    items = []
    if args.find is not None:
        projects = list(find(projects, args.find))
    else:
        if not args.all:
            projects = [{k: v for k, v in r.items() if k != "paths"} for r in projects]
        items = [dict(r, timing=timing(r, today)) for r in rows if r["type"] == "item"
                 and (args.all or r["status"] != "done")]
        order = ["due", "review", "open", "waiting", "later", "done"]
        items.sort(key=lambda r: (order.index(r["timing"]), r.get("due") or "9999",
                                  r.get("review_on") or "9999", r["id"]))
    return {"profile": store.profile, "board": str(store.path), "exists": bool(rows), "today": today,
            "projects": projects, "items": items, "progress_checked": False}


def scan(store, args):
    projects = validate_board(store.read())
    selected = projects if args.all else dict.fromkeys(args.project)
    require(projects, "未找到登记项目，请核对工作区")
    require(selected.keys() <= projects.keys(), "找不到指定项目，请使用登记的项目 id")
    roots = {Path(p["root"]) for p in projects.values()}
    return {"profile": store.profile, "checked_at": datetime.now(timezone.utc).isoformat(),
            "projects": [inspect_project(projects[uid], roots) for uid in selected]}


def main():
    parser = argparse.ArgumentParser(description="项目目录和个人跟进。进度原文由宿主按授权核对。")
    commands = parser.add_subparsers(dest="action", required=True)
    read = commands.add_parser("view", help="只读总览或查找项目")
    read.add_argument("--find", help="按项目、别名、用途、目录名或路径定位，不返回个人事项")
    read.add_argument("--all", action="store_true", help="包括详细路径和已完成事项")
    read.add_argument("--today", help="按指定日期回放，默认北京时间")
    check = commands.add_parser("scan", help="只读巡查本机 Git 或文件夹活动")
    scope = check.add_mutually_exclusive_group(required=True)
    scope.add_argument("--project", action="append", help="已登记的项目 id，可重复")
    scope.add_argument("--all", action="store_true", help="巡查所有已登记项目")
    write = commands.add_parser("save", help="从 stdin 保存 JSON 记录或数组，修改须带 rev")
    write.add_argument("--init", action="store_true", help="允许首次建立个人记录")
    for command in (read, check, write):
        command.add_argument("--profile", default="default")
    args = parser.parse_args()
    try:
        store = Store("board", profile=args.profile, skill="chief", schema=SCHEMA)
        if args.action == "view":
            out = view(store, args)
        elif args.action == "scan":
            out = scan(store, args)
        else:
            out = save(store, read_json(sys.stdin), args.init)
        print(json.dumps(out, ensure_ascii=False))
    except BlockingIOError:
        parser.error("工作区忙，请稍后重试")
    except OSError:
        parser.error("工作区不可访问，请检查路径和权限")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
