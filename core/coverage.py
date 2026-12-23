"""Describe the observed window of one receipt, separately from field completeness."""

DEFAULT_LIMIT = 10
LIST_ACTIONS = {"search", "answers", "reviews", "cart", "playlist", "daily", "radio", "ai-playlists",
                "hotels", "flights", "trains", "statements"}
TERMINAL = {"empty", "blocked", "failed", "not_attempted"}
REASONS = {"unknown", "user_limit", "tool_limit", "host_cutoff", "end_of_list"}
HOST_READERS = {"manual", "host.browser", "host.websearch", "host.vision"}


def make_coverage(result, *, reason=None, limit=None):
    """Count normalized items only. An excerpt is not a whole post or a comment thread."""
    status = result["status"]
    if status in TERMINAL:
        reason = status
    count = len(result["items"])
    coverage = {"returned": count, "stop_reason": reason or "unknown"}
    if limit is not None:
        coverage["limit"] = limit
    return coverage


def validate_coverage(result, *, window=None, paged=False):
    """Allow legacy receipts without coverage. Never accept arbitrary upstream diagnostics."""
    if "coverage" not in result:
        return
    c = result["coverage"]
    if not isinstance(c, dict) or set(c) - {"returned", "stop_reason", "limit", "window"}:
        raise ValueError("读取范围字段不合法")
    returned, reason = c.get("returned"), c.get("stop_reason")
    if type(returned) is not int or returned != len(result["items"]):
        raise ValueError("读取范围与回执条数不符")
    if "limit" in c:
        limit = c["limit"]
        if (result["action"] not in LIST_ACTIONS or type(limit) is not int or limit <= 0
                or limit != result["input"].get("limit") or returned > limit):
            raise ValueError("读取上限与请求或回执条数不符")
    status = result["status"]
    if not isinstance(reason, str) or reason not in ({status} if status in TERMINAL else REASONS):
        raise ValueError("读取停止原因与状态不符")
    if reason == "user_limit" and (returned != c.get("limit") or result["error"]):
        raise ValueError("未达到请求条数上限")
    if reason == "host_cutoff" and (not result["attempts"] or result["attempts"][-1]["via"] not in HOST_READERS
                                    or result["error"] or not returned):
        raise ValueError("只有宿主或用户提供的材料能标明截断")
    if reason == "tool_limit" and not (window or paged and result["action"] in result["missing"]):
        raise ValueError("读取工具没有提供达到限制的依据")
    if reason == "end_of_list" and (not paged or result["action"] not in LIST_ACTIONS
                                    or window or not returned or status != "ok"):
        raise ValueError("没有足够依据确认已经到底")
    if "window" in c and (status in TERMINAL or not window or c["window"] != window):
        raise ValueError("读取范围与工具能力不符")
    if window and status not in TERMINAL and (c.get("window") != window
                                              or reason not in {"tool_limit", "user_limit"}):
        raise ValueError("回执须保留工具的读取范围限制")


def observed(result, via, data, module):
    """Use only explicit signals from the selected parser and trusted adapter declarations."""
    action = result["action"]
    limit = result["input"].get("limit") if action in LIST_ACTIONS else None
    if result["status"] in TERMINAL:
        return make_coverage(result, limit=limit)
    window = getattr(module, "READ_WINDOWS", {}).get((action, via))
    if window:
        # A caller can request fewer rows than the first page allows. Preserve both facts.
        cap = getattr(module, "LIMITS", {}).get(action)
        capped = limit is not None and cap and len(result["items"]) == limit < cap
        reason = "user_limit" if capped else "tool_limit"
        return dict(make_coverage(result, reason=reason, limit=limit), window=window)
    reason = None
    if isinstance(data, dict) and data.get("truncated") is True and via in HOST_READERS:
        reason = "host_cutoff"
    elif hasattr(module, "stop_reason"):
        reason = module.stop_reason(action, via, data, result)
    if not reason and limit is not None and len(result["items"]) == limit:
        reason = "user_limit"
    return make_coverage(result, reason=reason, limit=limit)
