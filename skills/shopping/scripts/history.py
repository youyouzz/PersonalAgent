"""Minimal opt-in shopping history. Store no query, article, seller or review text."""

from collections import defaultdict
from datetime import datetime
import re

from core.receipts import fingerprint
from core.workspace import Store
from comparison import fen, yuan

SCHEMA = "shopping-prices/1"


def task_store(task, profile):
    return Store(task, profile=profile, skill="shopping", schema=SCHEMA)


def _snapshots(report):
    for group in report["groups"]:
        for row in group["offers"]:
            yield {"key": row["key"], "match_id": fingerprint(row["match"]), "condition": row["condition"],
                   "observed_at": row["observed_at"], "total": row["total"], "conditions": row["conditions"]}


def _history(events):
    series = defaultdict(dict)
    for event in events:
        if event["type"] != "prices":
            raise ValueError("无法识别的购物历史")
        for row in event["prices"]:
            identity = (row["key"], row["match_id"], row["condition"], tuple(row["conditions"]))
            series_id = fingerprint(identity)
            when = datetime.fromisoformat(row["observed_at"])
            old = series[series_id].get(when)
            if old and old != row:
                raise ValueError("同一时间出现不同价格，未覆盖原记录")
            series[series_id][when] = row
    result = []
    for series_id, history in sorted(series.items()):
        points = [history[k] for k in sorted(history)]
        latest = points[-1]
        previous = points[-2]["total"] if len(points) > 1 else None
        delta = None if previous is None else fen(latest["total"]) - fen(previous)
        result.append({**latest, "series": series_id, "previous": previous,
                       "change": None if delta is None else ("-" if delta < 0 else "") + yuan(abs(delta)),
                       "history": [{k: p[k] for k in ("observed_at", "total")} for p in points]})
    return result


def view(store):
    events = store.read()
    return {"runs": [e["run"] for e in events], "prices": _history(events)}


def track(store, run, report):
    if not re.fullmatch(r"[a-z0-9_\u3400-\u9fff][a-z0-9_\u3400-\u9fff-]{0,63}", run):
        raise ValueError("轮次请使用简短代号")
    prices = sorted(_snapshots(report), key=lambda p: p["key"])
    if not prices:
        raise ValueError("没有已核实的可比价，未写入。不能由缺失推断下架")
    event = {"schema": SCHEMA, "type": "prices", "run": run, "prices": prices}

    def change(events):
        old = next((e for e in events if e["run"] == run), None)
        if old and event != old:
            raise ValueError("同名轮次已记录不同内容，请使用新代号")
        updated = events if old else events + [event]
        _history(updated)  # Reject conflicts before the atomic replacement.
        return updated

    events = store.update(change)
    current = _history(events)
    return {"run": run, "saved": len(prices), "pending": len(report["pending"]), "prices": current,
            "notice": "变化按观察时间计算。历史中未复查的报价仍保留原日期，不代表现在可买。"}
