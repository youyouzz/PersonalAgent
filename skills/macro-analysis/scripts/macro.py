"""PersonalAgent entry point for a local, release-aware Chinese macro monitor."""
import argparse
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
import fcntl
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from sources.macro import customs, mof, nbs, pbc, safe, web
import models
import report
import storage

ZONE = timezone(timedelta(hours=8))
DEFAULT_DIR = ROOT / "data" / "macro"
FEEDS = {k: dict(spec, fetch=source.fetch) for source in (safe, mof, pbc, nbs, customs)
         for k, spec in source.FEEDS.items()}
MODULES = sorted({field[2] for spec in FEEDS.values() for field in spec["fields"].values()})


def parse(argv):
    parser = argparse.ArgumentParser(description="中国宏观分析 · 增量采集、离线复算和换汇测算")
    actions = parser.add_subparsers(dest="action", required=True)
    for name, desc in (("run", "检查并更新，再生成报告"), ("update", "只更新数据"),
                       ("analysis", "只用本地数据生成报告"), ("status", "查看覆盖与缺口"),
                       ("backtest", "用首次取得的公布值复核预测"), ("fx", "以人民币计价的外币回报测算")):
        child = actions.add_parser(name, help=desc)
        child.add_argument("--data-dir", type=Path, default=DEFAULT_DIR, help="本地数据库和报告目录")
        if name in ("run", "update", "analysis", "status"):
            child.add_argument("--module", help="逗号分隔。按整份公报更新，可选 " + ", ".join(MODULES))
        if name in ("run", "update"):
            controls = child.add_mutually_exclusive_group()
            controls.add_argument("--force", action="store_true", help="重查选中来源的全部默认历史窗口")
            controls.add_argument("--retry", action="store_true", help="立即重试未完成的缺口，保留成功期次")
        if name in ("run", "analysis"):
            child.add_argument("--offline", action="store_true", help="禁用网络，analysis 默认离线")
        if name != "update":
            child.add_argument("--as-of", type=date.fromisoformat, help="本地历史快照 YYYY-MM-DD，自动离线")
        if name == "fx":
            child.add_argument("--currency", choices=("USD", "HKD"), default="USD")
            child.add_argument("--entry", action="append", type=float, help="人民币买入价，可重复，等额人民币分批")
            child.add_argument("--exit", type=float, help="期末人民币卖出价，买卖价缺省取最新中间价")
            child.add_argument("--capital", type=float, default=10000, help="人民币本金，默认 10000")
            child.add_argument("--foreign-return", type=float, default=0, help="外币持有期收益率百分数")
            child.add_argument("--cny-return", type=float, default=0, help="同期间人民币收益率百分数")
            child.add_argument("--cost", type=float, default=0, help="往返综合成本百分数，不重复计已含价差")
    args = parser.parse_args(argv)
    if ((getattr(args, "force", False) or getattr(args, "retry", False))
            and (getattr(args, "offline", False) or getattr(args, "as_of", None))):
        parser.error("强制联网检查不能与离线或历史模式同时使用")
    return args


def select(names):
    if names is None:
        return FEEDS
    wanted = set(names.split(","))
    if wanted - set(MODULES):
        raise ValueError("未知模块，可选 " + ", ".join(MODULES))
    return {k: spec for k, spec in FEEDS.items() if any(f[2] in wanted for f in spec["fields"].values())}


def calculate_fx(args, data):
    latest = data.get("safe_fx", {})
    use_quote = not args.entry or args.exit is None
    if use_quote and not latest:
        raise ValueError("本地无中间价，请先运行 update --module forex，或同时指定 --entry 与 --exit")
    p = max(latest) if use_quote else None
    ref = latest[p]["values"][args.currency.lower() + "_cny"] if p else None
    result = models.fx_return(args.entry or [ref], ref if args.exit is None else args.exit, args.foreign_return,
                              args.cny_return, args.cost, args.capital)
    return {"currency": args.currency, "reference_date": p, "return_unit": "%", "capital_cny": args.capital,
            "foreign_return": args.foreign_return, "domestic_return": args.cny_return, "cost": args.cost,
            **{k: round(v, 8) for k, v in result.items()}}


def execute(args, now):
    folder = args.data_dir.expanduser().absolute()
    feeds = select(getattr(args, "module", None))
    cutoff = getattr(args, "as_of", None)
    if cutoff and cutoff > now.date():
        raise ValueError("历史快照不能选未来日期")
    online = args.action in ("run", "update") and not (getattr(args, "offline", False) or cutoff)
    writing = args.action in ("run", "update", "analysis")
    if cutoff:
        now = datetime.combine(cutoff, time.max, tzinfo=ZONE)
    if writing:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(storage.connect(folder, readonly=not writing or bool(cutoff))) as db:
        if args.action == "backtest":
            scores = models.backtest(db, now.date().isoformat())
            return {"scored": sum("actual" in r for r in scores), "forecasts": scores}
        if args.action == "fx":
            return calculate_fx(args, storage.snapshot(db, cutoff))
        result = {"online": online, "requests": 0}
        if online:
            result.update(storage.update(db, feeds, now, web.Client(), args.force, args.retry))
        data = {k: rows for k, rows in storage.snapshot(db, cutoff).items() if k in feeds}
        errors = {} if cutoff else {r["feed"]: r["detail"] for r in db.execute("SELECT * FROM failures")
                                     if r["feed"] in feeds}
        coverage = storage.coverage(feeds, data, now, errors)
        missing = {k: c["missing"] for k, c in coverage.items() if c["missing"] or not c["latest"]}
        if args.action != "status":
            for c in coverage.values():
                c.pop("unconfirmed_dates", None)
        result.update(coverage=coverage, missing=missing, errors=errors,
                      observations=sum(c["observations"] for c in coverage.values()),
                      indicators=len(report.flatten(data)), as_of=now.date().isoformat())
        if args.action in ("analysis", "run"):
            result["report"] = report.make_report(db, folder, feeds, data, coverage, now, historical=bool(cutoff),
                                                  selected=len(feeds) != len(FEEDS))
        return result


def main(argv=None):
    args = parse(argv)
    try:
        if args.action in ("run", "update", "analysis"):
            path = args.data_dir.expanduser()
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            with (path / ".run.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = execute(args, datetime.now(ZONE))
        else:
            result = execute(args, datetime.now(ZONE))
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return int(bool(result.get("errors")))
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"宏观分析未完成，{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
