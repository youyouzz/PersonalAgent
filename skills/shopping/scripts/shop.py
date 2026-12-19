"""Shopping CLI. The host provides authorized reading and resolves product facts."""

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core import market, platforms
from sources.xiaohongshu import xhs_tools
from comparison import DEFAULT_MARKETS, WHOLESALE, compare
from evidence import prepare
from history import ACTIONS, feedback, task_store, track, view


def plan(query, city, limit, have, *, include_xianyu=False, include_1688=False, overseas=False, local=False):
    if not 1 <= limit <= 10:
        raise ValueError("首轮每个平台限 1 到 10 项")
    query = market.check_query(query)
    if city is not None:
        market.check_city(city)
    have = platforms.capabilities(have)
    # Each optional market has its own switch. Second-hand never turns on wholesale.
    markets = (*DEFAULT_MARKETS, *(("xianyu",) if include_xianyu or city else ()),
               *((WHOLESALE,) if include_1688 else ()))
    reports = ("reddit", "x") if overseas else ()
    reads = {}
    for name in (*markets, "zhihu", *reports):
        params = {"query": query, "limit": limit}
        if city and name == "xianyu":
            params["city"] = city
        try:
            reads[name] = platforms.plan(name, "search", params, have, local=local)
        except ValueError as exc:
            reads[name] = {"source": name, "action": "search", "steps": [],
                           "unavailable": "BAD_INPUT", "reason": str(exc)}
    try:
        xhs = xhs_tools.route("search", [v for v in have if v in xhs_tools.VIAS],
                              query=query, limit=limit, sort="comprehensive", local=local)
    except ValueError as exc:
        xhs = {"action": "search", "steps": [], "unavailable": "BAD_INPUT", "reason": str(exc)}
    return {"schema": "shopping-plan/1", "executed": False,
            "products": [reads[n] for n in markets],
            "experience": [reads["zhihu"], dict(xhs, source="xiaohongshu"), *(reads[s] for s in reports)],
            "next": "先核对具体商品，再按型号查长期反馈。仅执行获准的路径，知乎需确认额度。"
                    + ("1688 卡片是单价，按采购量核实起批量、阶梯价、运费和税费后才算整单。" if include_1688 else "")}


def main():
    cli = argparse.ArgumentParser(description="同款核验、到手价比较和按需跟踪", allow_abbrev=False)
    commands = cli.add_subparsers(dest="command", required=True)
    search = commands.add_parser("plan", help="只生成候选检索步骤，不联网")
    search.add_argument("--query", required=True)
    search.add_argument("--include-xianyu", action="store_true", help="在淘宝／天猫和拼多多之外加查闲鱼")
    search.add_argument("--city", help="加查闲鱼并限定城市，仅传给闲鱼")
    search.add_argument("--include-1688", action="store_true", help="按需加查 1688 批发价，不随闲鱼选项启用")
    search.add_argument("--overseas", action="store_true", help="将 Reddit 和 X 列为使用反馈来源，不参与报价")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--have", action="append", default=[], help="可用且获准的读取路径，可重复")
    search.add_argument("--local", action="store_true", help="排除本机确定缺少的工具和子命令")
    commands.add_parser("prepare", help="由回执数组生成 shopping-batch/1 草稿")
    commands.add_parser("compare", help="比较标准输入的 shopping-batch/1 或回执数组")
    for name, help_text in (("track", "只保存核实过的报价"), ("view", "离线回顾"),
                            ("feedback", "记录或撤销用户对已跟踪报价的决定"), ("forget", "删除指定任务")):
        task = commands.add_parser(name, help=help_text, allow_abbrev=False)
        task.add_argument("--task", required=True)
        task.add_argument("--profile", default="default")
        if name == "track":
            task.add_argument("--run", required=True)
        if name == "feedback":
            task.add_argument("--series", required=True, help="view 返回的价格序列编号")
            task.add_argument("--action", choices=ACTIONS, required=True)
            task.add_argument("--reason", default="", help="可选的简短脱敏理由，至多 40 字")
        if name == "forget":
            task.add_argument("--all", action="store_true", required=True, help="确认清除该任务全部历史")
    args = cli.parse_args()
    try:
        if args.command == "plan":
            out = plan(args.query, args.city, args.limit, args.have, include_xianyu=args.include_xianyu,
                       include_1688=args.include_1688, overseas=args.overseas, local=args.local)
        elif args.command in ("view", "feedback", "forget"):
            store = task_store(args.task, args.profile)
            if args.command == "view":
                out = view(store)
            elif args.command == "feedback":
                out = feedback(store, args.series, args.action, args.reason)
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
