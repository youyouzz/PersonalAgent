"""Trip.com read-only MCP queries and source receipts."""

from . import mcp
from .offers import PARSERS, PRICES, SCOPE, check_item
from .queries import ACTIONS, DESCRIBE, EXTRA_PARAMS, VIA, canonical_input, describe_params, routes

_params = canonical_input
failure = mcp.failure
OPTIONAL_READERS = {VIA: mcp}
READ_WINDOWS = {("hotels", VIA): "first_page", ("cars", VIA): "recommendations"}
EMPTY_PATHS = {(action, via) for action in ACTIONS for via in (VIA, "manual")}
ROWS = {"hotels": "hotels", "flights": "deals", "trains": "offers", "cars": "offers"}
CAPABILITY = {"hotels": "hotels.v2.search", "flights": "flights.cache.search",
              "trains": "trains.search", "cars": "car_rentals.search"}
BAD_ROW = (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError)


def prepare_read(action, params, data, via):
    """Accept a JSON-RPC reply, a CallToolResult or its structuredContent, never price text."""
    error = mcp.failure(data)
    if error:
        return {"error": error}
    if not isinstance(data, dict):
        return {"error": "NO_CONTENT"}
    result = data.get("result", data)
    if not isinstance(result, dict):
        return {"error": "NO_CONTENT"}
    body = result.get("structuredContent", result)
    if not isinstance(body, dict) or "code" not in body:
        return {"error": "NO_CONTENT"}
    meta = body.get("meta") or {}
    if not isinstance(meta, dict) or meta.get("capabilityId", CAPABILITY[action]) != CAPABILITY[action]:
        return {"error": "TOOL_ERROR"}
    if body.get("error") or body["code"] != "SUCCESS" or meta.get("businessStatus", "SUCCESS") != "SUCCESS":
        detail = body.get("error") or (body["code"] if body["code"] != "SUCCESS" else meta.get("businessStatus"))
        return {"error": failure({"error": detail}) or "TOOL_ERROR"}
    payload = body.get("data")
    if not isinstance(payload, dict) or not isinstance(payload.get(ROWS[action]), list):
        return {"error": "NO_CONTENT"}
    rows = payload[ROWS[action]]
    warnings = body.get("warnings", [])
    if not isinstance(warnings, list):
        return {"error": "TOOL_ERROR"}
    missing = set()
    if any(action != "flights" or not isinstance(w, dict) or w.get("code") != "CACHED_FARES" for w in warnings):
        missing.add("upstream_warning")
    if action == "hotels":
        page = payload.get("pagination") or {}
        if (not isinstance(page, dict) or page.get("index") != 1 or page.get("returnedCount") != len(rows)
                or type(page.get("totalCount")) is not int or page["totalCount"] < len(rows)):
            missing.add("paging")
        elif not rows and page["totalCount"] > 0:
            missing.add("paging")
    if not rows:
        if missing or payload.get("resultLimitReached"):
            return {"error": "NO_CONTENT"}
        return {"empty": True}
    p = canonical_input(action, params)
    items = []
    limit = p.get("limit", 20)
    if len(rows) > limit:
        missing.add(action)
    for row in rows[:limit]:
        try:
            item = {"scope": SCOPE[action], **PARSERS[action](row, payload, p)}
            missing.update(check_item(action, item, p))
        except BAD_ROW:
            missing.add("invalid_items")
            continue
        items.append(item)
    return {"items": items, "missing": sorted(missing)}


def parse(action, params, data, via):
    return data["items"], data["missing"]


def validate_receipt(raw):
    action, p = raw["action"], raw["input"]
    coverage = raw.get("coverage")
    if not isinstance(coverage, dict) or coverage.get("limit") != p.get("limit"):
        raise ValueError("Trip.com 回执缺少查询范围或上限")
    missing = set(raw["missing"])
    if not missing <= {action, "invalid_items", "upstream_warning", "paging", "changes", "city_codes", "cabin",
                       "station_match", "connections", "stops", *PRICES[action]}:
        raise ValueError("无效的 Trip.com 缺项")
    gaps = set()
    for item in raw["items"]:
        try:
            gaps.update(check_item(action, item, p))
        except BAD_ROW:
            raise ValueError("Trip.com 回执与报价或行程条件不符") from None
    if not gaps <= missing:
        raise ValueError("Trip.com 回执不能隐去车站、换乘或价格缺项")
