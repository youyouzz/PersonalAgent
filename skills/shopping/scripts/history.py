"""Minimal opt-in shopping history. Store no query, article, seller or review text.

A price series is one product key, verified match, condition and set of promotion conditions.
A decision is the user's own shortlist, reject or restore for one series already tracked in the
same task, with at most one short sanitized reason. Decisions are appended, never move to another
series and never change prices, changes or ranking.
"""

from collections import defaultdict
from datetime import datetime
import re
import unicodedata

from core import market
from core.receipts import fingerprint
from core.workspace import Store
from comparison import fen, yuan

SCHEMA = "shopping-prices/1"
ACTIONS = ("shortlist", "reject", "restore")
REASON_LIMIT = 40
_SERIES = re.compile(r"[0-9a-f]{24}")
_HIDDEN = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}
# Checked on the NFKC form, so full-width digits and letters cannot slip past.
_REASON_RULES = (
    (re.compile(r"(?i)cookie|token|session|passw(?:or)?d|secret|bearer|authorization|api[ _-]?key"
                r"|密码|口令|验证码|校验码|动态码|授权码|凭证|凭据|登录态"), "凭据"),
    (re.compile(r"[A-Za-z0-9_+/=-]{16,}"), "疑似凭据"),
    (re.compile(r"\d{7,}|\d{3,}(?:[\s.-]\d{3,}){2,}|[零〇一二三四五六七八九幺两]{7,}"), "长号码"),
    (re.compile(r"(?i)[a-z][a-z0-9+.-]*:/|(?<![a-z0-9.-])[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?![a-z])"
                r"|[¥$€][a-z0-9]{8,}[¥$€]"), "链接"),
    (re.compile(r"门牌|(?:路|街|大道|巷|弄|胡同)\s*[\d一二三四五六七八九十百零〇两]+\s*号"
                r"|\d+\s*(?:号楼|栋|幢|单元)|\d{3,4}\s*室|(?<!\d)\d{1,3}-\d{1,3}-\d{3,4}(?!\d)"), "门牌"),
)


def task_store(task, profile):
    return Store(task, profile=profile, skill="shopping", schema=SCHEMA)


def _snapshots(report):
    for group in report["groups"]:
        for row in group["offers"]:
            yield {"key": row["key"], "match_id": fingerprint(row["match"]), "condition": row["condition"],
                   "observed_at": row["observed_at"], "total": row["total"], "conditions": row["conditions"]}


def _reason(value):
    """One short sanitized Chinese sentence, or '' when omitted. Errors never quote the text."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise ValueError("原因须为一句简短中文")
    if any(unicodedata.category(ch) in _HIDDEN for ch in value):
        raise ValueError("原因须为单行文字，不能含控制或隐藏字符")
    flat = " ".join(value.split())
    if not flat:
        return ""
    if len(flat) > REASON_LIMIT or not re.search("[\u3400-\u4dbf\u4e00-\u9fff]", flat):
        raise ValueError(f"原因须为一句 {REASON_LIMIT} 字以内的简短中文")
    plain = unicodedata.normalize("NFKC", flat)
    label = market.sensitive_reason(plain, excerpt=True) or next(
        (name for pattern, name in _REASON_RULES if pattern.search(plain)), None)
    if label:
        raise ValueError(f"原因含{label}，请只写不含个人信息的简短理由")
    return flat.replace("<", "＜").replace(">", "＞")


def _decision(event):
    series, action, reason = event.get("series"), event.get("action"), event.get("reason")
    if not (isinstance(series, str) and _SERIES.fullmatch(series) and action in ACTIONS
            and isinstance(reason, str)):
        raise ValueError("无法识别的购物决定")
    return {"series": series, "action": action, "reason": reason}


def _history(events):
    """Return (prices, decisions). Each price row carries its latest decision or None."""
    series = defaultdict(dict)
    decisions = []
    for event in events:
        if event["type"] == "decision":
            decisions.append(_decision(event))
            continue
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
    latest = {d["series"]: i for i, d in enumerate(decisions)}
    result = []
    for series_id, history in sorted(series.items()):
        points = [history[k] for k in sorted(history)]
        last = points[-1]
        previous = points[-2]["total"] if len(points) > 1 else None
        delta = None if previous is None else fen(last["total"]) - fen(previous)
        decided = latest.get(series_id)
        result.append({**last, "series": series_id, "previous": previous,
                       "change": None if delta is None else ("-" if delta < 0 else "") + yuan(abs(delta)),
                       "history": [{k: p[k] for k in ("observed_at", "total")} for p in points],
                       "decision": None if decided is None else _brief(decisions[decided])})
    keys = {row["series"]: row["key"] for row in result}
    # Superseded decisions, and any left by a hand-edited series, stay visible with effective false.
    log = [dict(d, key=keys.get(d["series"]), effective=d["series"] in keys and latest[d["series"]] == i)
           for i, d in enumerate(decisions)]
    return result, log


def _brief(decision):
    return {"action": decision["action"], "reason": decision["reason"]}


def view(store):
    events = store.read()
    prices, decisions = _history(events)
    return {"runs": [e["run"] for e in events if e["type"] == "prices"], "prices": prices,
            "decisions": decisions}


def track(store, run, report):
    if not re.fullmatch(r"[a-z0-9_\u3400-\u9fff][a-z0-9_\u3400-\u9fff-]{0,63}", run):
        raise ValueError("轮次请使用简短代号")
    prices = sorted(_snapshots(report), key=lambda p: p["key"])
    if not prices:
        raise ValueError("没有已核实的可比价，未写入。不能由缺失推断下架")
    event = {"schema": SCHEMA, "type": "prices", "run": run, "prices": prices}

    def change(events):
        old = next((e for e in events if e["type"] == "prices" and e["run"] == run), None)
        if old and event != old:
            raise ValueError("同名轮次已记录不同内容，请使用新代号")
        updated = events if old else events + [event]
        _history(updated)  # Reject conflicts before the atomic replacement.
        return updated

    events = store.update(change)
    current, _ = _history(events)
    return {"run": run, "saved": len(prices), "pending": len(report["pending"]), "prices": current,
            "notice": "变化按观察时间计算。历史中未复查的报价仍保留原日期，不代表现在可买。"}


def feedback(store, series, action, reason=""):
    """Record the user's explicit decision on one series that view lists for this task."""
    if not (isinstance(series, str) and _SERIES.fullmatch(series)):
        raise ValueError("series 须为 view 中 24 位的价格序列标识")
    if not (isinstance(action, str) and action in ACTIONS):
        raise ValueError("action 只能是 shortlist、reject 或 restore，须为用户明确的决定")
    reason = _reason(reason)
    event = {"schema": SCHEMA, "type": "decision", "series": series, "action": action, "reason": reason}
    outcome = {}

    def decide(events):
        prices, log = _history(events)
        row = next((r for r in prices if r["series"] == series), None)
        if row is None:
            raise ValueError("本任务没有这个价格序列，未保存决定。请先用 view 核对 series")
        current = next((d for d in reversed(log) if d["series"] == series), None)
        same = current is not None and (current["action"], current["reason"]) == (action, reason)
        if not same and action == "restore" and (current is None or current["action"] == "restore"):
            raise ValueError("该序列没有生效的入围或排除决定，无需恢复")
        outcome.update(key=row["key"], previous=current and _brief(current), changed=not same)
        return events if same else events + [event]

    decide(store.read())  # Fail or skip a repeat without creating a workspace or rewriting the file.
    if outcome["changed"]:
        store.update(decide)  # Check again under the task lock before appending.
    return {"series": series, "key": outcome["key"], "decision": {"action": action, "reason": reason},
            "previous": outcome["previous"], "changed": outcome["changed"],
            "notice": "决定只对本任务的这个价格序列有效。降价不会改变决定，排除也不影响价格计算。"}
