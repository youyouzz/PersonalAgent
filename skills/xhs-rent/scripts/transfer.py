"""Verify portable task logs without trusting filenames, derived results or inbound fields."""

from datetime import date

from batches import receipt_items
from core.receipts import checked_results, fingerprint
from rental import iso_day, normalize
from sources.xiaohongshu import xhs_source as xhs
from tracking import DEFAULTS, feedback, link, project_run, stored, unique_rows


def _observation(row, legacy):
    item = dict(row)
    item["url"] = "/explore/" + item.pop("id")
    via = item.pop("via")
    allowed = xhs.ARCHIVE_VIAS if legacy else xhs.VIAS
    if not isinstance(via, list) or len(via) > len(allowed) or any(v not in allowed for v in via):
        raise ValueError("未知来源路径")
    clean = normalize(item)
    clean["via"] = via
    return clean


def _coverage(entries, rows, legacy):
    # Reuse the platform validator; search terms are deliberately absent from backups.
    if not isinstance(entries, list):
        raise ValueError("无效的覆盖信息")
    if not entries:
        if any(r["via"] != ["manual"] for r in rows):
            raise ValueError("非手工观察缺少来源回执")
        return entries
    by_id = {fingerprint(r): r for r in rows}
    receipts, referenced = [], set()
    required = {"action", "via", "status", "missing", "code", "refs", "target", "attempts"}
    for c in entries:
        if set(c) - {"range", *xhs.PART_FIELDS} != required:
            raise ValueError("未知覆盖字段")
        target = c["target"]
        if (not isinstance(c["refs"], list) or len(set(c["refs"])) != len(c["refs"])
                or ("range" in c and not isinstance(c["range"], dict))):
            raise ValueError("无效的动作目标")
        selected = [by_id[key] for key in c["refs"]]
        referenced.update(c["refs"])
        if any(r["via"] != c["via"] for r in selected):
            raise ValueError("访问路径与观察不一致")
        # Old runs count separate annotations even when timestamp normalization
        # made their excerpts identical. Keep one item per distinct reference.
        items = receipt_items(selected, archived=legacy and not set(xhs.PART_FIELDS).intersection(c))
        receipts.append(xhs.rebuild_receipt(
            c, items, target=xhs.KEY_PREFIX + target if target is not None else None,
            error={"code": c["code"]} if c["code"] is not None else None, coverage=c.get("range")))
    if referenced != by_id.keys():
        raise ValueError("有观察缺少对应回执")
    validate = xhs.validate_archived_result if legacy else xhs.validate_result
    list(checked_results(receipts, {xhs.SOURCE: (validate, xhs.BLOCK)}))
    return entries


def restore(data):
    """Rebuild every event through the same constructors used by the local CLI."""
    if not (isinstance(data, dict) and set(data) == {"schema", "events"}
            and data["schema"] == "rent-export/1" and isinstance(data["events"], list)):
        raise ValueError("需要 rent-export/1 导出文件")
    events, previous, runs = [], [], set()
    try:
        for entry in data["events"]:
            day = date.fromisoformat(iso_day(entry["day"]))
            kind = entry["type"]
            if kind == "run":
                if entry["run"] in runs:
                    raise ValueError
                runs.add(entry["run"])
                legacy = entry["rules"] == "xhs-rent/1"
                rows = unique_rows(_observation(r, legacy) for r in entry["rows"])
                coverage = _coverage(entry["coverage"], rows, legacy)
                # Older exports omit the referral choice. Restore it as the rule they were judged by.
                keys = entry["criteria"].keys()
                if keys != DEFAULTS.keys() and not (legacy and keys == DEFAULTS.keys() - {"referrals"}):
                    raise ValueError("筛选条件字段不完整")
                entry = {**entry, "criteria": stored(entry["criteria"])}
                event, _ = project_run(previous, rows, coverage, entry["criteria"], day,
                                       entry["run"], entry["rules"])
                events.append(event)
                previous.extend(rows)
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
