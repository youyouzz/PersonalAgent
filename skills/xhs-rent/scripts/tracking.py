"""Local, explicit tracking. Recompute the view from evidence and user actions."""

from datetime import date, datetime
import re

from batches import coverage_report
from core.receipts import fingerprint
from rental import DEFAULT, FACTS, iso_day, observed_day, short_text, summarize

EVENT = "rent-event/1"
RULES = "xhs-rent/2"
# A persisted rule name always selects the evaluator used for that historical judgment.
RULE_VERSIONS = {"xhs-rent/1": {"legacy": True}, "xhs-rent/2": {"legacy": False}}
ACTIONS = ("contacted", "scheduled", "viewed", "rejected", "restore")
RELATIONS = ("same", "different", "clear")
DEFAULTS = {"community": DEFAULT, "budget": None, "layout": None, "move_in": None, "days": 30,
            "referrals": False}
# Runs saved before owner-only became the default were judged with tenant referrals included.
LEGACY = {"referrals": True}
LABELS = {"role": "发布方", "status": "招租状态", "contract": "签约关系", "payee": "收款方",
          "community": "小区", "layout": "户型", "rent": "月租", "fees": "每月固定费",
          "available": "最早入住日"}


def open_store(task, profile="default"):
    """Import filesystem locks only when a task is actually tracked."""
    from core.workspace import Store

    return Store(task, profile, skill="xhs-rent", schema=EVENT)


def conditions(values):
    if not isinstance(values, dict) or set(values) - set(DEFAULTS):
        raise ValueError("未知的筛选条件")
    out = {**DEFAULTS, **values}
    for name in ("community", "layout"):
        out[name] = short_text(out[name], name) or None
    if not out["community"]:
        raise ValueError("请填写小区名")
    for key, minimum in (("budget", 1), ("days", 0)):
        if key == "budget" and out[key] is None:
            continue
        if type(out[key]) is not int or out[key] < minimum:
            raise ValueError(key + " 数值不合法")
    if type(out["referrals"]) is not bool:
        raise ValueError("referrals 必须为布尔值")
    out["move_in"] = iso_day(out["move_in"])
    return out


def stored(values):
    """Read saved criteria without changing the judgment an older run was recorded with."""
    if not isinstance(values, dict):
        raise ValueError("未知的筛选条件")
    return conditions({**LEGACY, **values})


def criteria(saved, today):
    return {**saved, "today": today,
            "move_in": date.fromisoformat(saved["move_in"]) if saved["move_in"] else None}


def _id(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{24}", value):
        raise ValueError("请使用 24 位小写笔记 ID")
    return value


def _event(kind, today, **data):
    return {"schema": EVENT, "type": kind, "day": today.isoformat(), **data}


def _valid_run(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w-]{1,64}", value):
        raise ValueError("轮次 ID 仅允许字母、汉字、数字、横线、下划线，最长 64 字")
    return short_text(value, "轮次 ID")


def _last(events):
    return next((e for e in reversed(events) if e["type"] == "run"), None)


def _rows(events):
    return [r for e in events if e["type"] == "run" for r in e["rows"]]


def _observed_day(event, row):
    if not row["observed_at"]:
        return event["day"]
    return observed_day(datetime.fromisoformat(row["observed_at"]))


def _actions(events):
    actions, relations = {}, {}
    for e in events:
        if e["type"] == "feedback":
            key = (e["note"], e["episode"])
            if e["action"] == "restore":
                actions.pop(key, None)
            else:
                actions[key] = e
        if e["type"] == "link":
            pair = (e["a"], e["b"])
            if e["relation"] == "clear":
                relations.pop(pair, None)
            else:
                relations[pair] = e
    return actions, relations


def _decorate(decisions, events):
    actions, links = _actions(events)
    for ident, row in decisions.items():
        action = actions.get((ident, row["episode"]))
        if action:
            row["follow_up"] = action["action"]
            row["reason"] = action["reason"]
    return list(links.values())


def _delta(old, new):
    if old is None:
        return ["首次发现"]
    if old["episode"] != new["episode"]:
        return ["新招租期"]
    changes = []
    for field in (*FACTS, "group", "reasons"):
        a, b = old[field], new[field]
        if a == b:
            continue
        if field == "rent" and a is not None and b is not None:
            changes.append(("降价" if b < a else "涨价") + f" {a} → {b}")
        elif field == "contract" and b == "owner":
            changes.append("新增业主可另签的说法，待本人确认")
        elif field == "fees" and a is not None and b is not None:
            changes.append(f"每月固定费 {a} → {b}")
        elif field == "status" and b == "gone":
            changes.append("已租出")
        elif field == "group":
            changes.append(f"{a} → {b}")
        elif field == "reasons":
            if old["group"] == new["group"]:
                changes.append("核对依据变化")
        else:
            changes.append(LABELS[field] + "变化")
    return changes


def unique_rows(rows):
    by_id = {fingerprint(r): r for r in rows}
    return [by_id[k] for k in sorted(by_id)]


def project_run(previous, rows, coverage, saved, today, run, rules):
    """Construct and verify a snapshot without applying today's policy to historical facts."""
    if rules not in RULE_VERSIONS:
        raise ValueError("不支持此租房判断规则版本")
    after = summarize(previous + rows, **criteria(saved, today), **RULE_VERSIONS[rules])
    decisions = {k: [v["group"], v["reasons"]] for k, v in after.items()}
    event = _event("run", today, run=_valid_run(run), rules=rules, criteria=saved,
                   rows=rows, coverage=coverage, decisions=decisions)
    return event, after


def track(events, rows, coverage, options, today, run):
    """Return the updated event log and a delta. Transport order cannot decide the price."""
    prior = _last(events)
    old_criteria = stored(prior["criteria"]) if prior else None
    saved = conditions({**(old_criteria or {}), **options})
    rows = unique_rows(rows)
    for old in events:
        if old["type"] == "run" and old["run"] == run:
            if (old["rows"] != rows or old["coverage"] != coverage or
                    any(stored(old["criteria"])[k] != saved[k] for k in options)):
                raise ValueError("轮次 ID 已用于不同材料或条件，请换一个 ID")
            return events, {"轮次": run, "重复导入": True, "变化": []}
    previous = _rows(events)
    params = criteria(saved, today)
    before = summarize(previous, **params)
    event, after = project_run(previous, rows, coverage, saved, today, run, RULES)
    changed_filters = prior is not None and saved != old_criteria
    baseline = summarize(previous, **criteria(old_criteria, today)) if changed_filters else before
    last_view = (summarize(previous, **criteria(old_criteria, date.fromisoformat(prior["day"])))
                 if prior and prior["day"] != event["day"] else baseline)
    links = _decorate(after, events)
    changes, withheld = [], []
    seen = {r["id"] for r in rows}
    for ident, item in after.items():
        delta = _delta(before.get(ident), item)
        if ident in baseline and baseline[ident]["group"] != before[ident]["group"]:
            delta.insert(0, "筛选条件变化")
        if ident in last_view and last_view[ident]["group"] != baseline[ident]["group"]:
            delta.insert(0, "证据时效变化")
        if not delta:
            continue
        if item.get("follow_up") == "rejected":
            withheld.append(ident)
            continue
        changes.append({"id": ident, "变化": delta, "本轮见到": ident in seen, **item})
    return events + [event], {"轮次": run, "条件": saved, "覆盖": coverage_report(rows, coverage),
                              "条件调整": {k: [old_criteria[k], v] for k, v in saved.items()
                                        if changed_filters and old_criteria[k] != v},
                              "变化": changes, "已按用户决定隐藏": withheld,
                              "本轮未见": sorted(set(before) - seen), "关联": links}


def view(events, today, *, note=None):
    if not events:
        raise ValueError("此任务没有本地记录")
    latest = _last(events)
    rows = _rows(events)
    saved = stored(latest["criteria"])
    decisions = summarize(rows, **criteria(saved, today))
    links = _decorate(decisions, events)
    if note is not None and _id(note) not in decisions:
        raise ValueError("该笔记不在此任务中")
    coverage = coverage_report(latest["rows"], latest["coverage"])
    if not latest["rows"] and not latest["coverage"]:
        # A criteria-only snapshot may also be the result of an erasure.
        coverage["说明"] = "上轮未保留材料或读取回执，无法核对搜索范围"
    elif not latest["rows"] and all(c["status"] == "empty" for c in latest["coverage"]) and any(
            c["action"] == "search" for c in latest["coverage"]):
        coverage["说明"] = "留存的搜索回执显示零条匹配，无法确认整轮结果"
    output = {"说明": "离线回放，未联网核实当前状态", "最近轮次": latest["run"],
              "最近记录日": latest["day"], "条件": saved,
              "上轮覆盖": coverage,
              "候选": {}, "用户排除": {}, "关联": links}
    for ident, decision in decisions.items():
        if note and note != ident:
            continue
        bucket = ("用户排除" if decision.get("follow_up") == "rejected" else
                  "规则排除" if decision["group"] == "排除" else "候选")
        sightings = [(_observed_day(e, r), r) for e in events if e["type"] == "run"
                     for r in e["rows"] if r["id"] == ident]
        decision["最近见到"] = max(day for day, _ in sightings)
        decision["最近详情记录日"] = max((day for day, r in sightings if r["detail"]), default=None)
        output.setdefault(bucket, {})[ident] = decision
        if note:
            output["观察"] = {fingerprint(r): r for _, r in sightings}
            output["历史"] = [{"轮次": e["run"], "日期": e["day"], "规则版本": e["rules"],
                             "判断": e["decisions"][ident],
                             "引用": [fingerprint(r) for r in e["rows"] if r["id"] == ident]}
                            for e in events if ident in e.get("decisions", {})]
            output["跟进"] = [e for e in events if e.get("note") == ident]
    return output


def feedback(events, today, note, action, reason=""):
    if action not in ACTIONS:
        raise ValueError("不支持的跟进状态")
    rows = [r for r in _rows(events) if r["id"] == _id(note)]
    if not rows:
        raise ValueError("该笔记不在此任务中")
    episode = max(r["episode"] or "" for r in rows) or None
    event = _event("feedback", today, note=note, episode=episode, action=action,
                   reason=short_text(reason, "跟进原因"))
    return events + [event]


def link(events, today, a, b, relation):
    pair = sorted((_id(a), _id(b)))
    if a == b or relation not in RELATIONS or not set(pair) <= {r["id"] for r in _rows(events)}:
        raise ValueError("需指定此任务中两篇不同的笔记及有效关联")
    return events + [_event("link", today, a=pair[0], b=pair[1], relation=relation)]


def remove(events, *, note=None, before=None):
    """Purge all traces of an object, including projections and cross-references."""
    active = set()
    if note is not None:
        forgotten = {_id(note)}
    elif before is not None:
        # Expire objects by their last activity, retaining the full context for active ones.
        for e in events:
            active.update(r["id"] for r in e.get("rows", []) if _observed_day(e, r) >= before)
            if e["day"] >= before:
                active.update(e[k] for k in ("note", "a", "b") if k in e)
        forgotten = {r["id"] for r in _rows(events)} - active
    else:
        return []
    kept = []
    known = set()
    for e in events:
        if e["type"] != "run":
            if not any(e.get(k) in forgotten for k in ("note", "a", "b")):
                kept.append(e)
            continue
        rows = [r for r in e["rows"] if r["id"] not in forgotten]
        expired = before is not None and e["day"] < before
        refs = {fingerprint(r) for r in rows}
        coverage = []
        for entry in e["coverage"]:
            # A failed or skipped read can leave a target with no observation.
            # It expires with the round and cannot extend a note's lifetime.
            target = entry["target"]
            if target in forgotten or (expired and target and target not in active):
                continue
            remaining = [k for k in entry["refs"] if k in refs]
            if remaining or not entry["refs"]:
                kept_entry = {**entry, "refs": remaining}
                if len(remaining) != len(entry["refs"]):
                    kept_entry.pop("range", None)  # The original count no longer describes the retained sample.
                coverage.append(kept_entry)
        # Expire only a leading sequence of inactive rounds. Later writes can
        # have earlier dates, yet still supersede every retained filter snapshot.
        if expired and not rows and not kept and not any(c["target"] for c in coverage):
            continue
        # Each run carries an independent snapshot of the user's filters. Erasing
        # its last observation leaves a valid empty run, just like track([]).
        known.update(r["id"] for r in rows)
        decisions = {k: v for k, v in e["decisions"].items() if k in known}
        kept.append({**e, "rows": rows, "coverage": coverage, "decisions": decisions})
    return kept
