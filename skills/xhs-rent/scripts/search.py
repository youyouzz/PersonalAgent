"""Small offline CLI for a one-shot search or an explicitly selected local task."""

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import sys
from pathlib import Path
from urllib.parse import quote

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from batches import coverage_report, parse_batch
from rental import DEFAULT, report, short_text
from tracking import (ACTIONS, RELATIONS, conditions, criteria, feedback, link,
                      open_store, remove, track, view)
from transfer import restore
from task_log import records, snapshots
from sources.xiaohongshu.xhs_source import BLOCK, load_json


EXAMPLE = """
从标准输入读取 JSON 数组。以下为虚构的结构示例，勿当作实搜数据。
[{"url":"/explore/000000000000000000000001","community":"大冲新城花园",
  "detail":true,"status":"offer","role":"owner","contract":"unknown",
  "evidence":"作者自述本人出租","date":"2026-12-10","rent":5300,
  "fees":null,"layout":"两房","available":"2026-12-25"}]
url 为实际笔记路径或小红书网址。detail 仅在读过详情后填 true。
status 用 offer / gone / wanted / other / unknown。role 用 owner（明确本人自述）
/ tenant / relative / broker / operator / unknown。contract 指新合同，
用 owner（业主直接重签）/ takeover（接旧约）/ operator / unknown。
日期为 YYYY-MM-DD，date 为发帖或作者最近更新日期，available 为最早入住日。
rent 是月租，fees 是另收的固定月费总额。未知留空或 null，不能用 0 代替。
evidence 只写简短的脱敏事实。用原帖日期判断先后，不按材料到达顺序。也可输入 rent-batch/1 回执及事实。
可选 related 为本轮疑似重复组的编号（例如 A1），不使用作者名称或账号。
多小区持续发布不同房源等风险信号可设 caution 为 true，不据此断言是中介。
"""


PHRASES = ("房东直租", "业主自租", "出租", "中介勿扰")
REFERRAL_PHRASES = ("转租 房东重新签",)


def plan(community, referrals=False, aliases=()):
    """Alternative names broaden discovery only, never the address or owner filter."""
    phrases = PHRASES + (REFERRAL_PHRASES if referrals else ())
    names = dict.fromkeys(short_text(name, "小区名或别名") for name in (community, *aliases))
    if not all(names):
        raise ValueError("小区名和别名不能为空")
    queries = (f"{name} {suffix}" for name in names for suffix in phrases)
    return [
        {"query": q, "url": "https://www.xiaohongshu.com/search_result?keyword=" + quote(q)}
        for q in queries
    ]


def rank(items, **filters):
    rows, coverage = parse_batch(items)
    out = report(rows, **filters)
    out["覆盖"] = coverage_report(rows, coverage)
    return out


def parser():
    cli = argparse.ArgumentParser(description="生成检索计划、筛选已读材料或管理明确指定的本地跟踪任务")
    cmds = cli.add_subparsers(dest="command", required=True)
    query = cmds.add_parser("plan", help="只生成小红书检索词和链接")
    query.add_argument("--community", default=DEFAULT, type=str.strip)
    query.add_argument("--alias", action="append", default=[], help="已核对的同小区别名，仅供检索，可重复")
    query.add_argument("--brief", action="store_true", help="包含动作要求和阅读预算")
    query.add_argument("--limit", type=int, default=10, help="计划细读上限，默认 10")
    query.add_argument("--include-referrals", action="store_true",
                       help="用户明确接受原租客引荐时，补充转租检索词")

    task = argparse.ArgumentParser(add_help=False)
    task.add_argument("--task", required=True, help="本地任务代号，不要使用地址、姓名或联系方式")
    task.add_argument("--profile", default="default", help="个人工作区代号")
    time = argparse.ArgumentParser(add_help=False)
    time.add_argument("--today", type=date.fromisoformat, help="回放基准日，默认东八区今天")
    filters = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    filters.add_argument("--community", type=str.strip, help="小区全名")
    filters.add_argument("--budget", type=int, help="月总预算（元）")
    filters.add_argument("--layout", help="统一后的户型，例如 两房")
    filters.add_argument("--move-in", help="最晚入住日，YYYY-MM-DD")
    filters.add_argument("--days", type=int, help="近期天数，默认 30")
    scope = filters.add_mutually_exclusive_group()
    scope.add_argument("--include-referrals", dest="referrals", action="store_const", const=True,
                       help="用户明确接受原租客引荐时才用，默认只看业主本人")
    scope.add_argument("--owner-only", dest="referrals", action="store_const", const=False,
                       help="恢复只看业主本人，用于此前开启过引荐的跟踪任务")
    cmds.add_parser("rank", parents=[filters, time], help="一次性筛选，仅读标准输入，不写工作区",
                    epilog=EXAMPLE, formatter_class=argparse.RawDescriptionHelpFormatter)
    save = cmds.add_parser("track", parents=[task, filters, time], help="保存这一轮材料并报告变化")
    save.add_argument("--run", required=True, help="任务内唯一轮次代号，重试时保持不变")
    save.add_argument("--reset-filters", action="store_true", help="清除原有条件，再应用本次选项")
    show = cmds.add_parser("view", parents=[task, time], help="离线回放当前任务，按笔记查看历史")
    show.add_argument("--note", help="笔记 ID")
    act = cmds.add_parser("feedback", parents=[task, time], help="记录或恢复个人跟进决定")
    act.add_argument("--note", required=True)
    act.add_argument("--action", choices=ACTIONS, required=True)
    act.add_argument("--reason", default="", help="简短脱敏原因")
    pair = cmds.add_parser("link", parents=[task, time], help="用户确认两帖同房、不同房或取消关联")
    pair.add_argument("a")
    pair.add_argument("b")
    pair.add_argument("--relation", choices=RELATIONS, required=True)
    cmds.add_parser("export", parents=[task], help="向标准输出导出本地任务，含脱敏记录")
    cmds.add_parser("import", parents=[task], help="从标准输入恢复到空任务")
    forget = cmds.add_parser("forget", parents=[task], help="清除本地笔记、过期对象或整个任务")
    select = forget.add_mutually_exclusive_group(required=True)
    select.add_argument("--all", action="store_true")
    select.add_argument("--note", help="笔记 ID")
    select.add_argument("--before", type=date.fromisoformat, help="清除最后活动日早于该日的对象")
    return cli


def _options(args):
    keys = ("community", "layout", "budget", "days", "move_in", "referrals")
    return {k: vars(args)[k] for k in keys if k in vars(args)}


def execute(args):
    cmd = args.command
    today = getattr(args, "today", None) or datetime.now(timezone(timedelta(hours=8))).date()
    if cmd == "plan":
        if not args.community or args.limit <= 0:
            raise ValueError("小区名不能为空，细读上限须为正数")
        queries = plan(args.community, args.include_referrals, args.alias)
        if not args.brief:
            return queries
        return {"schema": "rent-plan/1", "source": "xiaohongshu", "queries": queries,
                "referrals": args.include_referrals,
                "actions": ["search", "read"], "max_details": args.limit,
                "check": ["body", "author_replies", "images", "share_link"],
                "stop": sorted(BLOCK)}
    if cmd in ("rank", "track"):
        data = load_json(sys.stdin.read(1_000_001))
        options = _options(args)
        if cmd == "rank":
            return rank(data, **criteria(conditions(options), today))
        rows, coverage = parse_batch(data)

    # One-shot commands never open or create a workspace, even on import-limited hosts.
    store = open_store(args.task, args.profile)
    if cmd == "forget" and args.all:
        store.delete()
        return {"操作": cmd, "事件数": 0, "结果": "已完成"}
    if cmd == "view":
        return view(snapshots(store.read()), today, note=args.note)
    if cmd == "export":
        events = snapshots(store.read())
        if not events:
            raise ValueError("此任务没有本地记录")
        return {"schema": "rent-export/1", "events": events}
    if cmd == "import":
        incoming = restore(json.load(sys.stdin))

    result = {}

    def change(events):
        if cmd == "track":
            changes = conditions(options) if args.reset_filters else options
            updated, report_data = track(events, rows, coverage, changes, today, args.run)
            result.update(report_data)
            return updated
        if cmd == "import":
            if events:
                raise ValueError("只能导入到空任务，原任务未改变")
            return incoming
        if cmd == "feedback":
            return feedback(events, today, args.note, args.action, args.reason)
        if cmd == "link":
            return link(events, today, args.a, args.b, args.relation)
        if cmd == "forget":
            return remove(events, note=args.note, before=args.before.isoformat() if args.before else None)
        raise ValueError("未知操作")

    def update(log):
        events = snapshots(log)
        changed = change(events)
        if cmd != "track":
            result["事件数"] = len(changed)
        if changed is events:  # Duplicate run. Keep the original local format.
            return log
        updated = list(records(changed))
        snapshots(updated)  # Verify replay before the atomic replacement, under the same lock.
        return updated

    store.update(update)
    if cmd == "track":
        return {"schema": "rent-changes/1", **result}
    return {"操作": cmd, **result, "结果": "已完成"}


def main():
    cli = parser()
    try:
        result = execute(cli.parse_args())
    except (KeyError, TypeError, AttributeError, IndexError, RecursionError):
        cli.error("输入或本地记录结构损坏，请检查数据版本")
    except (ValueError, OSError, OverflowError) as exc:
        cli.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
