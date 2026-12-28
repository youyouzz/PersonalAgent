"""Project-private T3 summaries and per-thread cursors, committed together."""

import argparse
from datetime import datetime, timezone
from itertools import zip_longest
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from core.catalog import ROOT
from core.workspace import Store

SCHEMA = "thread-memory/1"
KINDS = ("preferences", "decisions", "ongoing", "lessons")
STARTUP_CHARS = 1200
SENSITIVE = re.compile(
    r"https?://|www\.|@|(?:\d[ -]?){7,}|(?:/Users/|/home/)|-----BEGIN|"
    r"(?i:bearer\s|sk-|gh[pousr]_|github_pat_|(?:password|token|secret|cookie|api[_ -]?key|密码|密钥|验证码)\s*[:：=])"
)


def require(condition, message="输入格式错误，未更新记忆"):
    if not condition:
        raise ValueError(message)


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value))
    return value


def instant(value):
    require(isinstance(value, str))
    try:
        moment = datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))
    except ValueError:
        raise ValueError("需要带时区的 ISO 时间") from None
    require(moment.tzinfo is not None, "时间缺少时区")
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def storage(root):
    # Linked worktrees of this checkout share the main checkout's private state.
    if (root / ".git").is_file():
        common = Path(subprocess.check_output(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=root, text=True
        ).strip())
        require(common.name == ".git" and common.is_absolute(), "无法定位主工作区")
        root = common.parent
    private = root / ".private"
    require(not private.is_symlink(), "不接受 .private 软链接")
    return Store("state", profile="memory", skill="t3", schema=SCHEMA, root=private)


def initialize(store, project, since):
    def create(rows):
        require(not rows, "已经初始化，不覆盖已有进度")
        return [dict(schema=SCHEMA, type="state", projectId=identifier(project),
                     since=instant(since), cursors={}, entries={})]
    store.update(create)


def state_of(rows):
    require(len(rows) == 1 and rows[0]["type"] == "state", "记忆未初始化或格式错误")
    return rows[0]


def validate_change(change, source, start, stop, since, updated):
    require(isinstance(change, dict))
    kind = change.get("kind")
    require(kind in (*KINDS, "retired"))
    fields = {"key", "kind", "position", "at"}
    if kind != "retired":
        fields.add("summary")
    require(set(change) == fields)
    key = change["key"]
    require(isinstance(key, str) and re.fullmatch(r"[a-z0-9_\u3400-\u9fff-]{1,48}", key))
    position = change["position"]
    require(type(position) is int and start < position <= stop, "来源位置不在本批消息范围")
    at = instant(change["at"])
    require(since <= at <= updated, "来源时间不在授权范围")
    summary = change.get("summary", "")
    require(isinstance(summary, str) and len(summary) <= 180 and summary.isprintable()
            and (kind == "retired" or summary.strip()), "摘要需为单行短文本")
    require(not SENSITIVE.search(key + " " + summary), "疑似敏感内容，请先脱敏")
    return dict(change, threadId=source, at=at)


def apply_batch(store, batch):
    """Commit one fully read thread. Keep a tombstone so late reads cannot restore old facts."""
    require(isinstance(batch, dict) and set(batch) == {
        "projectId", "threadId", "afterPosition", "throughPosition", "updatedAt", "complete", "changes"
    })
    require(batch["complete"] is True and isinstance(batch["changes"], list), "未完整读取，不更新进度")
    thread = identifier(batch["threadId"])
    start, stop = batch["afterPosition"], batch["throughPosition"]
    require(type(start) is int and type(stop) is int and -1 <= start < stop)
    updated = instant(batch["updatedAt"])
    changed = set()

    def update(rows):
        state = state_of(rows)
        require(batch["projectId"] == state["projectId"], "项目不匹配")
        cursor = state["cursors"].get(thread, {"position": -1, "updatedAt": state["since"]})
        require(cursor["position"] == start and updated >= cursor["updatedAt"], "进度已变化，请重新核对")
        for raw in batch["changes"]:
            item = validate_change(raw, thread, start, stop, state["since"], updated)
            key = item["key"]
            old = state["entries"].get(key)
            if old and (old["at"], old["position"]) >= (item["at"], item["position"]):
                continue
            state["entries"][key] = item
            changed.add(key)
        state["cursors"][thread] = {"position": stop, "updatedAt": updated}
        return rows

    store.update(update)
    return {"changed": len(changed), "throughPosition": stop}


def query(state, terms, kind=None):
    words = [word.casefold() for word in terms]
    results = []
    for item in state["entries"].values():
        if item["kind"] == "retired" or (kind and item["kind"] != kind):
            continue
        if not words or any(w in (item["key"] + " " + item["summary"]).casefold() for w in words):
            results.append(item)
    return sorted(results, key=lambda item: item["at"], reverse=True)


def startup_index(state, project):
    """Show only topic names. Share the prompt budget across the four categories."""
    require(identifier(project) == state["projectId"], "项目不匹配，跳过启动索引")
    groups = {kind: [] for kind in KINDS}
    for item in query(state, []):
        groups[item["kind"]].append(item["key"])
    topics = {kind: [] for kind in KINDS}
    result = {"total": sum(map(len, groups.values())), "truncated": False, "topics": topics}
    # Account for the compact JSON envelope, quotes, and commas. Keys are validated on write.
    remaining = STARTUP_CHARS - len(json.dumps(result, separators=(",", ":"))) - 1
    for row in zip_longest(*groups.values()):
        for kind, key in zip(KINDS, row):
            if key is None:
                continue
            cost = len(json.dumps(key, ensure_ascii=False)) + bool(topics[kind])
            if cost > remaining:
                result["truncated"] = True
                return result
            topics[kind].append(key)
            remaining -= cost
    return result


def main():
    parser = argparse.ArgumentParser(description="本项目 T3 对话的脱敏记忆，默认只读")
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init", help="仅在首次明确授权时绑定项目和起始时间")
    init.add_argument("--project", required=True)
    init.add_argument("--since", required=True)
    commands.add_parser("status", help="查看项目、授权时间、各线程进度")
    commands.add_parser("index", help="列出有效主题与分类")
    startup = commands.add_parser("startup", help="新线程只读本项目的精简主题索引")
    startup.add_argument("--project", required=True, help="当前 T3 项目 ID")
    search = commands.add_parser("search", help="任一词命中，省略检索词列出全部有效摘要")
    search.add_argument("terms", nargs="*")
    search.add_argument("--kind", choices=KINDS)
    commands.add_parser("apply", help="从标准输入提交一个已完整核对的线程批次")
    args = parser.parse_args()
    try:
        store = storage(ROOT)
        if args.action == "init":
            initialize(store, args.project, args.since)
        if args.action == "apply":
            output = apply_batch(store, json.load(sys.stdin))
        else:
            rows = store.read()
            if not rows:
                output = {"initialized": False}
            else:
                state = state_of(rows)
                if args.action == "startup":
                    output = startup_index(state, args.project)
                elif args.action == "search":
                    output = {"projectId": state["projectId"], "items": query(state, args.terms, args.kind)}
                elif args.action == "index":
                    output = {"projectId": state["projectId"], "items": [
                        {k: item[k] for k in ("key", "kind", "at")} for item in query(state, [])
                    ]}
                else:
                    output = {k: state[k] for k in ("projectId", "since", "cursors")}
                    output.update(initialized=True, active=len(query(state, [])))
        if args.action == "startup":
            print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(output, ensure_ascii=False, indent=2))
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError) as error:
        parser.error(str(error) if isinstance(error, ValueError) else "请检查记忆目录、锁和数据结构")


if __name__ == "__main__":
    main()
