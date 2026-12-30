"""Local project directory and personal follow-ups. The host reads approved sources."""
import argparse
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import unicodedata
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core.receipts import read_json
from core.workspace import Store, write_private_json
from skills.chief.scripts.activity import inspect_project, location, project_entries

SCHEMA = "chief/1"
ID = r"[a-z0-9][a-z0-9_-]{0,63}"
DESK = Path(__file__).resolve().parents[3] / "工作台摘要"
BEIJING = timezone(timedelta(hours=8))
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
        require(isinstance(uid, str) and re.fullmatch(ID, uid)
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
    today = args.today or datetime.now(BEIJING).date().isoformat()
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


def activity_summary(project, roots):
    result = inspect_project(project, roots)
    if result["coverage"] == "blocked":
        return [], "blocked", result["missing"]
    changes = result.get("changes", {})
    counts = {k: changes.get(k) for k in ("staged", "unstaged", "untracked", "conflicts")}
    if result["kind"] == "git":
        recent = [entry["date"] for entry in result["commits"]]
        areas = None
    else:
        recent = [entry["modified"] for entry in result["recent"]]
        areas = len(result["areas"])
    return [dict(kind=result["kind"], areas=areas, recent=recent, **counts)], result["coverage"], result["missing"]


def sensitive_title(title):
    text = unicodedata.normalize("NFKC", title)
    # Preserve common labels, but keep matching paths and chained domains.
    text = re.sub(r"(?<![a-z0-9])(?:A/B|I/O|UI/UX|CI/CD|API/SDK)(?![a-z0-9])|中/英|英/中",
                  "", text, flags=re.I)
    text = re.sub(r"(?<![a-z0-9_.-])(?:node|vue|next|nuxt|react|express|three|angular|d3)\.js"
                  r"(?![a-z0-9_.-]|:\d)", "javascript", text, flags=re.I)
    if re.search(
        r"[/\\@]|www\.|(?:https?|ftp|mailto|tel|data):|\w\.(?:[a-z]{2,}|中国|公司|网络)"
        r"|(?:\d{1,3}\.){3}\d{1,3}|\d{8,}"
        r"|(?:微信|扣扣|电话|手机|座机|联系方式|联系我|v信|(?<![a-z])(?:vx|wx|qq|wechat|weixin|phone))"
        r"\s*(?:(?:id|群(?:号|聊)?|号码?|账号|帐号|码)\s*)?:?\s*\+?[a-z0-9_-]{3,}", text, re.I):
        return True
    # An adjacent clock time can make a calendar date look like a phone number.
    numbers = re.sub(r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)", "#", text)
    return bool(re.search(r"\d(?:[ .()\-]*\d){9}", numbers))


HIDDEN_TITLE = "标题已隐藏"


def desk_item(row, today):
    title = HIDDEN_TITLE if sensitive_title(row["title"]) else row["title"]
    return dict(id=row["id"], rev=row["rev"], title=title, status=row["status"],
                due=row.get("due"), review_on=row.get("review_on"), timing=timing(row, today))


def desk_snapshot(store, project_id, kind):
    checked = datetime.now(timezone.utc)
    rows = store.read()
    projects = validate_board(rows)
    require(project_id in projects, "请核对工作区、profile 和登记项目 id")
    project = projects[project_id]
    root = Path(project["root"])
    require(location(root) == "directory" and root.resolve(strict=True) == root,
            "项目根目录不可用或含链接，未导出")
    require(sum(key(p["root"]) == key(str(root)) for p in projects.values()) == 1,
            "多个项目登记了同一根目录，请先核对")
    if kind == "items":
        local = checked.astimezone(BEIJING)
        today = local.date().isoformat()
        items = [desk_item(r, today) for r in rows if r["type"] == "item"
                 and r.get("project") == project_id and r["status"] != "done"]
        missing = ["title_redacted"] if any(item["title"] == HIDDEN_TITLE for item in items) else []
        coverage = "partial" if missing else "complete"
        expires = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    else:
        require(kind == "activity", "请指定一类摘要")
        items, coverage, missing = activity_summary(project, {Path(p["root"]) for p in projects.values()})
        expires = checked + timedelta(minutes=30)
    generated = datetime.now(timezone.utc)
    require(checked <= generated < expires, "核验时间异常或摘要已过期，请重新导出")
    return dict(schema=1, source="chief-" + kind, profile=store.profile, projectID=project_id,
                scopeID=sha256(str(root).encode("utf-8")).hexdigest(), snapshotID=uuid4().hex,
                checkedAt=checked.isoformat(), generatedAt=generated.isoformat(),
                validUntil=expires.isoformat(), coverage=coverage, missing=missing, items=items)


def export(store, project_id, kind):
    require(re.fullmatch(ID, project_id), "请使用登记的项目 id")
    name = f"chief-{kind}.{store.profile}.{project_id}.json"
    require(len(name.encode("utf-8")) <= 255, "profile 和项目 id 组合过长，无法命名摘要")
    snapshot = write_private_json(DESK, name, lambda: desk_snapshot(store, project_id, kind),
                                  max_bytes=2 * 1024 * 1024)
    return {"file": DESK.name + "/" + name, "coverage": snapshot["coverage"],
            "missing": snapshot["missing"], "validUntil": snapshot["validUntil"]}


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
    desk = commands.add_parser("export", allow_abbrev=False, help="授权一个项目的一类 ProjectDesk 本机摘要")
    desk.add_argument("--project", required=True, action="append", help="一个已登记的项目 id")
    desk.add_argument("--kind", required=True, action="append", choices=("items", "activity"))
    desk.add_argument("--profile", action="append", help="仅限一个 profile，默认 default")
    for command in (read, check, write):
        command.add_argument("--profile", default="default")
    args = parser.parse_args()
    try:
        if args.action == "export":
            require(len(args.project) == len(args.kind) == 1 and len(args.profile or []) <= 1,
                    "每次只导出一个 profile 下一个项目的一类摘要")
            args.profile = args.profile[0] if args.profile else "default"
        store = Store("board", profile=args.profile, skill="chief", schema=SCHEMA)
        if args.action == "view":
            out = view(store, args)
        elif args.action == "scan":
            out = scan(store, args)
        elif args.action == "export":
            out = export(store, args.project[0], args.kind[0])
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
