"""Shopping CLI. The host provides authorized reading and resolves product facts."""

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core import market, platforms
from sources.xiaohongshu import xhs_tools
from comparison import DEFAULT_MARKETS, MARKETS, compare
from evidence import prepare
from history import task_store, track, view


def plan(query, city, limit, have, *, include_xianyu=False):
    if not 1 <= limit <= 10:
        raise ValueError("首轮每个平台限 1 到 10 项")
    query = market.check_query(query)
    if city is not None:
        market.check_city(city)
    have = platforms.capabilities(have)
    markets = MARKETS if include_xianyu or city else DEFAULT_MARKETS
    reads = {}
    for name in (*markets, "zhihu"):
        params = {"query": query, "limit": limit}
        if city and name == "xianyu":
            params["city"] = city
        try:
            reads[name] = platforms.plan(name, "search", params, have)
        except ValueError as exc:
            reads[name] = {"source": name, "action": "search", "steps": [],
                           "unavailable": "BAD_INPUT", "reason": str(exc)}
    try:
        xhs = xhs_tools.route("search", [v for v in have if v in xhs_tools.VIAS],
                              query=query, limit=limit, sort="comprehensive")
    except ValueError as exc:
        xhs = {"action": "search", "steps": [], "unavailable": "BAD_INPUT", "reason": str(exc)}
    return {"schema": "shopping-plan/1", "executed": False,
            "products": [reads[n] for n in markets],
            "experience": [reads["zhihu"], dict(xhs, source="xiaohongshu")],
            "next": "先核对具体商品，再按型号查长期反馈。仅执行获准的路径，知乎需确认额度。"}


def main():
    cli = argparse.ArgumentParser(description="同款核验、到手价比较和按需跟踪", allow_abbrev=False)
    commands = cli.add_subparsers(dest="command", required=True)
    search = commands.add_parser("plan", help="只生成候选检索步骤，不联网")
    search.add_argument("--query", required=True)
    search.add_argument("--include-xianyu", action="store_true", help="在淘宝／天猫和拼多多之外加查闲鱼")
    search.add_argument("--city", help="加查闲鱼并限定城市，仅传给闲鱼")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--have", action="append", default=[], help="可用且获准的读取路径，可重复")
    commands.add_parser("prepare", help="由回执数组生成 shopping-batch/1 草稿")
    commands.add_parser("compare", help="比较标准输入的 shopping-batch/1 或回执数组")
    for name, help_text in (("track", "只保存核实过的报价"), ("view", "离线回顾"), ("forget", "删除指定任务")):
        task = commands.add_parser(name, help=help_text, allow_abbrev=False)
        task.add_argument("--task", required=True)
        task.add_argument("--profile", default="default")
        if name == "track":
            task.add_argument("--run", required=True)
        if name == "forget":
            task.add_argument("--all", action="store_true", required=True, help="确认清除该任务全部历史")
    args = cli.parse_args()
    try:
        if args.command == "plan":
            out = plan(args.query, args.city, args.limit, args.have, include_xianyu=args.include_xianyu)
        elif args.command in ("view", "forget"):
            store = task_store(args.task, args.profile)
            if args.command == "view":
                out = view(store)
            else:
                store.delete()
                out = {"forgotten": args.task}
        else:
            data = platforms.read_json(sys.stdin)
            if args.command == "prepare" and not isinstance(data, list):
                raise ValueError("prepare 需要按动作顺序排列的回执数组")
            batch = prepare(data) if isinstance(data, list) else data
            out = batch if args.command == "prepare" else compare(batch)
            if args.command == "track":
                out = track(task_store(args.task, args.profile), args.run, out)
        print(json.dumps(out, ensure_ascii=False, allow_nan=False))
    except ValueError as exc:
        cli.error(str(exc))
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError):
        cli.error("请输入完整的脱敏回执或商品事实，检查必填字段和类型")
    except OSError:
        cli.error("任务忙或本地工作区不可用")
    return 0


if __name__ == "__main__":
    sys.exit(main())
