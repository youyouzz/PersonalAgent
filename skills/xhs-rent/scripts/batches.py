"""Adapt material or host receipts to small, typed rental observations."""

from core.receipts import checked_results, fingerprint
from rental import FACTS, normalize
from sources.xiaohongshu.xhs_source import BLOCK, KEY_PREFIX, PART_FIELDS, parse_time, validate_result


def _row(item, via):
    row = normalize(item)
    row["via"] = via
    return row


def receipt_items(rows, *, archived=False):
    """Compare instants without altering saved offsets, references or historical counts."""
    items, seen = [], set()
    for row in rows:
        key = (row["id"], parse_time(row["observed_at"]), row["date"], row["scope"], row["evidence"])
        if key in seen and not archived:
            raise ValueError("同一回执的摘录在时间规范化后重复，请合并对应事实")
        seen.add(key)
        items.append({"key": KEY_PREFIX + row["id"], "observed_at": row["observed_at"],
                      "source_time": row["date"], "scope": row["scope"], "excerpt": row["evidence"]})
    return items


def parse_batch(data):
    """Never persist URLs, transport payloads, command strings or upstream messages."""
    if isinstance(data, list) and data and all(
            isinstance(item, dict) and item.get("schema") == "source-result/1" for item in data):
        data = {"schema": "rent-batch/1", "results": data}
    if isinstance(data, list):
        return [_row(item, ["manual"]) for item in data], []
    if not isinstance(data, dict):
        raise ValueError("请传入脱敏事实数组、来源回执或 rent-batch/1")
    if data.get("schema") == "source-result/1":
        data = {"schema": "rent-batch/1", "results": [data]}
    if (data.get("schema") != "rent-batch/1" or set(data) - {"schema", "results", "facts"}
            or not isinstance(data.get("results"), list) or not data["results"]
            or not isinstance(data.get("facts", []), list)):
        raise ValueError("无效的 rent-batch/1")
    facts = {}
    for fact in data.get("facts", []):
        if (not isinstance(fact, dict) or set(fact) - set(FACTS) -
                {"ref", "currency", "period", "caution", "episode", "related", "correction"}):
            raise ValueError("租房事实字段有误，来源与时间只能从回执引用")
        ref = fact.get("ref")
        if not isinstance(ref, list) or len(ref) != 2 or any(type(i) is not int or i < 0 for i in ref):
            raise ValueError("ref 必须是从零开始的 [回执序号, 条目序号]")
        if tuple(ref) in facts:
            raise ValueError("重复的事实引用")
        facts[tuple(ref)] = {k: v for k, v in fact.items() if k != "ref"}

    rows, coverage = [], []
    adapters = {"xiaohongshu": (validate_result, BLOCK)}
    for i, result in enumerate(checked_results(data["results"], adapters)):
        code = (result["error"] or {}).get("code")
        observations = []
        for j, item in enumerate(result["items"]):
            ident = item["key"].split(":")[-1]
            fields = facts.pop((i, j), {})
            fields.update(url="/explore/" + ident, scope=item["scope"], evidence=item["excerpt"],
                          date=item["source_time"], observed_at=item["observed_at"])
            observations.append(_row(fields, result["via"]))
        receipt_items(observations)
        rows.extend(observations)
        ids = {fingerprint(row) for row in observations}
        target = result["input"].get("key")
        coverage.append({"action": result["action"], "via": result["via"], "status": result["status"],
                         "missing": result["missing"], "code": code, "attempts": result["attempts"],
                         "target": target.split(":")[-1] if target else None, "refs": sorted(ids)})
        coverage[-1].update({k: result[k] for k in PART_FIELDS if k in result})
        if "coverage" in result:
            coverage[-1]["range"] = result["coverage"]
    if facts:
        raise ValueError("事实引用的来源条目不存在")
    return rows, coverage


def coverage_report(rows, coverage):
    by_status = {entry["status"] for entry in coverage}
    details = {r["id"] for r in rows if r["detail"]}
    if not coverage:
        message = "仅整理提供的材料，未执行站内搜索"
    elif "blocked" in by_status or any(entry["code"] in BLOCK for entry in coverage):
        message = "来源受阻，未完成核实"
    elif by_status & {"failed", "partial", "not_attempted"}:
        message = "读取不完整，请查看缺项和失败原因"
    elif not rows and by_status == {"empty"} and any(c["action"] == "search" for c in coverage):
        message = "此次搜索明确返回零条匹配"
    elif not details:
        message = "未读到详情，无法判断符合条件的房源数"
    else:
        message = "仅代表这轮读到的材料"
    return {"说明": message, "已见笔记数": len({r["id"] for r in rows}),
            "已读详情数": len(details), "动作": coverage}
