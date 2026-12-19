"""Verify portable task logs without trusting filenames, derived results or inbound fields."""

from datetime import date

from sources.xiaohongshu.xhs_source import KEY_PREFIX, VIAS, validate_result
from core.receipts import fingerprint
from rental import iso_day, normalize
from tracking import feedback, link, stored, track


def _routes(via):
    if not isinstance(via, list) or len(via) > len(VIAS) or any(v not in VIAS for v in via):
        raise ValueError("未知来源路径")
    return via


def _observation(row):
    item = dict(row)
    item["url"] = "/explore/" + item.pop("id")
    via = _routes(item.pop("via"))
    clean = normalize(item)
    clean["via"] = via
    return clean


def _coverage(entries, rows):
    # Reuse the platform validator; search terms are deliberately absent from backups.
    by_id = {fingerprint(r): r for r in rows}
    if not isinstance(entries, list):
        raise ValueError("无效的覆盖信息")
    for c in entries:
        if set(c) - {"range"} != {"action", "via", "status", "missing", "code", "refs", "target", "attempts"}:
            raise ValueError("未知覆盖字段")
        target = c["target"]
        if (target is None) != (c["action"] == "search") or not isinstance(c["refs"], list):
            raise ValueError("无效的动作目标")
        selected = [by_id[key] for key in c["refs"]]
        if any(r["via"] != c["via"] for r in selected):
            raise ValueError("访问路径与观察不一致")
        items = [{"key": KEY_PREFIX + r["id"], "observed_at": r["observed_at"],
                  "source_time": r["date"], "scope": r["scope"], "excerpt": r["evidence"]}
                 for r in selected]
        receipt = {"schema": "source-result/1", "source": "xiaohongshu",
                   "action": c["action"], "status": c["status"], "via": c["via"],
                   "attempts": c["attempts"], "missing": c["missing"], "items": items,
                   "input": {"key": KEY_PREFIX + target} if target else {"query": "未留存"},
                   "error": {"code": c["code"]} if c["code"] is not None else None}
        if "range" in c:
            receipt["coverage"] = c["range"]
            if not target and "limit" in c["range"]:
                receipt["input"]["limit"] = c["range"]["limit"]
        validate_result(receipt)
    return entries


def restore(data):
    """Rebuild every event through the same constructors used by the local CLI."""
    if not (isinstance(data, dict) and set(data) == {"schema", "events"}
            and data["schema"] == "rent-export/1" and isinstance(data["events"], list)):
        raise ValueError("需要 rent-export/1 导出文件")
    events = []
    try:
        for entry in data["events"]:
            day = date.fromisoformat(iso_day(entry["day"]))
            kind = entry["type"]
            if kind == "run":
                rows = [_observation(r) for r in entry["rows"]]
                coverage = _coverage(entry["coverage"], rows)
                # Older exports omit the referral choice. Restore it as the rule they were judged by.
                entry = {**entry, "criteria": stored(entry["criteria"])}
                events, _ = track(events, rows, coverage, entry["criteria"], day, entry["run"])
            elif kind == "feedback":
                events = feedback(events, day, entry["note"], entry["action"], entry["reason"])
            elif kind == "link":
                events = link(events, day, entry["a"], entry["b"], entry["relation"])
            else:
                raise ValueError
            if fingerprint(events[-1]) != fingerprint(entry):
                raise ValueError
    except (TypeError, AttributeError, KeyError, IndexError, ValueError, OverflowError):
        raise ValueError("导出文件字段、规则版本或证据不一致，未导入") from None
    if not events or len(events) != len(data["events"]):
        raise ValueError("导出文件为空或包含重复事件")
    return events
