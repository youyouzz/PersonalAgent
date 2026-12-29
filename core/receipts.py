"""Normalize actual reads and revalidate receipts before combining sources."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

from core import coverage
from core.errors import BLOCK, FAIL, SKIP, error_code
from core.routing import routes

EXPLICIT_EMPTY_VIAS = {"manual", "host.browser", "host.websearch"}
EXPLICIT_EMPTY_ACTIONS = {"search", "reviews", "cart"}
MAX_INPUT = 4_000_000


@dataclass(frozen=True)
class ReadAttempts:
    """Actual responses from a registered reader, never constructed from stdin."""
    responses: tuple


def validate_attempts(raw, module, blocked, failed):
    """Validate either a single read or one declared retry / supplementary read."""
    status, attempts, via = raw["status"], raw["attempts"], raw["via"]
    error = raw["error"]
    if status == "not_attempted":
        if via or attempts != []:
            raise ValueError("未执行的动作没有读取路径")
        return
    if len(via) != 1 or not isinstance(attempts, list):
        raise ValueError("请为每次实际读取提供一份回执")
    single = {"via": via[0], "result": status, **(error or {})}
    if attempts == [single] and not (error and status == "partial"):
        return
    path = raw["action"], via[0]
    if len(attempts) != 2 or path not in getattr(module, "RETRY_PATHS", ()):
        raise ValueError("路径与尝试记录不一致")
    for attempt in attempts:
        if not isinstance(attempt, dict) or attempt.get("via") != via[0]:
            raise ValueError("尝试路径不一致")
        result = attempt.get("result")
        if result in ("blocked", "failed"):
            if (attempt.keys() != {"via", "result", "code"}
                    or attempt["code"] not in (blocked if result == "blocked" else failed)):
                raise ValueError("尝试结果与错误码不一致")
        elif (result not in ("ok", "partial", "empty") or attempt.keys() != {"via", "result"}
              or result == "empty" and path not in module.EMPTY_PATHS):
            raise ValueError("无效的尝试结果")
    first, last = attempts
    if first.get("code") in module.RETRY_CODES:
        if last != single:
            raise ValueError("重试回执须与最后一次尝试一致")
        return
    if (path not in module.FOLLOWUP_PATHS or first["result"] == "blocked"
            or first.get("code") not in (None, "NO_CONTENT")):
        raise ValueError("该尝试之后不能补查")
    if first["result"] in ("ok", "partial"):
        if last["result"] == "empty":
            if single != first:
                raise ValueError("补查为空须保留首查结果")
        elif "code" in last:
            if (status != "partial" or error != {"code": last["code"]}
                    or raw["action"] not in raw["missing"]):
                raise ValueError("须保留补查失败原因与已取得的部分结果")
        elif (status not in ("ok", "partial") or error
              or "partial" in (first["result"], last["result"]) and status != "partial"):
            raise ValueError("补查合并结果与尝试记录不一致")
    elif first.get("code") == "NO_CONTENT" and last["result"] == "empty":
        if single != first:
            raise ValueError("补查为空不能把首次无法解析的结果变成零匹配")
    elif last != single:
        raise ValueError("补查回执与尝试记录不一致")


def combine_reads(module, action, responses, normalize):
    """Retain both outcomes. No response body is copied into the attempt log."""
    first, second = responses
    previous, current = normalize(first), normalize(second)
    if previous["items"]:
        if current["error"]:
            result = previous.copy()
            missing = list(dict.fromkeys([*previous["missing"], action]))
            result.update(status="partial", error=current["error"], missing=missing,
                          coverage=dict(previous["coverage"], stop_reason="unknown"))
        else:
            result = normalize(module.merge_reads(first, second))
    elif previous["error"] == {"code": "NO_CONTENT"} and current["status"] == "empty":
        result = previous
    else:
        result = current
    return dict(result, attempts=previous["attempts"] + current["attempts"])


def fingerprint(value):
    """Stable observation reference, compatible with the first version of the skill."""
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()[:24]


def checked_results(results, adapters):
    """Validate a batch in action order. A block stops automatic access to that source only.

    adapters maps each source name to its validator and terminal platform error codes.
    No adapter or module is loaded from data supplied by a page.
    """
    stopped = set()
    for raw in results:
        source = raw.get("source") if isinstance(raw, dict) else None
        if not isinstance(source, str) or source not in adapters:
            raise ValueError("未注册的来源")
        validate, blocked = adapters[source]
        result = validate(raw)
        if result["source"] != source:
            raise ValueError("回执校验前后来源不一致")
        if source in stopped and result["status"] != "not_attempted" and result["via"] != ["manual"]:
            raise ValueError("同一来源受阻后应停止本轮访问")
        if (result["error"] or {}).get("code") in blocked:
            stopped.add(source)
        yield result


def read_json(stream):
    def invalid(_):
        raise ValueError
    try:
        raw = stream.read(MAX_INPUT + 1)
        if len(raw) <= MAX_INPUT:
            return json.loads(raw, parse_constant=invalid)
    except (ValueError, RecursionError):
        pass
    raise ValueError("请提供有效的 JSON，最多 400 万字符")


def timestamp(value=None):
    now = datetime.now(timezone.utc)
    if value is None:
        return now.isoformat(timespec="seconds")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo and dt <= now + timedelta(minutes=10):
            return dt.astimezone(timezone.utc).isoformat()
    except (ValueError, AttributeError, OverflowError, TypeError):
        pass
    raise ValueError("观察时间须为带时区的 ISO 时间，不能在未来")


def normalize(source, action, params, via, data, *, observed_at=None, exit_code=0):
    options = routes(source, action, params)
    if via not in {"manual", *(s["via"] for s in options)}:
        raise ValueError("该动作没有此读取路径")
    from core.adapters import adapter
    module = adapter(source)
    if isinstance(data, ReadAttempts):
        if (action, via) not in getattr(module, "RETRY_PATHS", ()):
            raise ValueError("该读取路径未声明重试")
        seen = timestamp(observed_at)

        def one(response):
            try:
                result = normalize(source, action, params, via, response, observed_at=seen)
                if result["attempts"]:
                    return result
            except (ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError):
                pass
            # A real response cannot retroactively turn a request into a skipped action.
            return normalize(source, action, params, via, {"error": "TOOL_ERROR"}, observed_at=seen)

        if len(data.responses) == 1:
            return one(data.responses[0])
        return combine_reads(module, action, data.responses, one)
    code = error_code(module, data, exit_code, via)
    if (via in getattr(module, "WRAPPED_RESULTS", ()) and isinstance(data, dict)
            and isinstance(data.get("result"), dict)):
        data = data["result"]
        inner = error_code(module, data, exit_code, via)
        if not code or (code not in BLOCK and inner in BLOCK):
            code = inner
    if code == "TOOL_ERROR" and hasattr(module, "failure"):
        code = module.failure(data) or code
    if not code and hasattr(module, "prepare_read"):
        data = module.prepare_read(action, params, data, via)
        code = error_code(module, data, exit_code, via)
    items, missing = [], []
    if code in SKIP:
        status = "not_attempted"
    elif code:
        status = "blocked" if code in BLOCK else "failed"
    elif ((via in EXPLICIT_EMPTY_VIAS and action in EXPLICIT_EMPTY_ACTIONS and data == {"empty": True})
          or ((action, via) in getattr(module, "EMPTY_PATHS", ())
              and isinstance(data, dict) and data.get("empty") is True)):
        status = "empty"
    else:
        if isinstance(data, dict) and data.get("ok") is True and "data" in data:
            data = data["data"]
        if data not in (None, [], {}):
            items, missing = module.parse(action, params, data, via)
        if not items:
            code, status = "NO_CONTENT", "failed"
        else:
            status = "partial" if missing else "ok"
    attempt = {"via": via, "result": status}
    if code:
        attempt["code"] = code
        missing = missing or [action]
    # Keep a canonical target only. Raw input URLs can contain tracking and session tokens.
    target = next((s["open"] for s in options if s.get("open")), None)
    if hasattr(module, "canonical_input"):
        inputs = module.canonical_input(action, params)
    elif action == "search":
        inputs = dict(params)
    elif action == "cart":
        inputs = {"limit": int(params.get("limit") or coverage.DEFAULT_LIMIT)}
    else:
        inputs = {"target": target, **({"limit": params["limit"]} if "limit" in params else {})}
    if action in coverage.LIST_ACTIONS:
        inputs.setdefault("limit", coverage.DEFAULT_LIMIT)
    skipped = status == "not_attempted"
    result = {"schema": "source-result/1", "source": source, "action": action, "input": inputs,
              "observed_at": timestamp(observed_at), "via": [] if skipped else [via], "status": status,
              "attempts": [] if skipped else [attempt], "items": items, "missing": missing,
              "error": {"code": code} if code else None}
    result["coverage"] = coverage.observed(result, via, data, module)
    if hasattr(module, "read_metadata") and not code:
        result.update(module.read_metadata(data))
    return result


SCOPE = {"search": {"summary", "card"}, "read": {"body"}, "answers": {"summary"}, "cart": {"cart"},
         "sku": {"sku"}, "reviews": {"review"}, "detail": {"detail"}}


def _validate_items(module, action, items, inputs):
    for item in items:
        if item["scope"] not in SCOPE[action]:
            raise ValueError("平台动作与证据范围不一致")
        if action == "cart":
            module.validate_cart_item(item)
        elif hasattr(module, "item_id"):
            if (item["scope"] != module.SCOPE[action] or module.item_id(item["url"]) != item["item_id"]
                    or (action != "search" and module.item_id(inputs["target"]) != item["item_id"])):
                raise ValueError("商品回执与读取目标不一致")
        else:
            resolve = module.resolve
            ref = resolve(item["url"])
            if (ref["key"] != item["key"] or ref["url"] != item["url"]
                    or item["scope"] == "card" or (action == "read" and
                    resolve(inputs["target"])["key"] != item["key"])):
                raise ValueError("内容回执与原文链接不一致")
            for field in ("origin", "cites"):
                if field in item and resolve(item[field])["url"] != item[field]:
                    raise ValueError("引用和上文须使用同一平台的规范链接")


def validate_result(raw):
    """Check a normalized receipt again when a host assembles multiple actions."""
    from core.adapters import adapter
    source, action, status = raw["source"], raw["action"], raw["status"]
    items, via, missing = raw["items"], raw["via"], raw["missing"]
    if (raw["schema"] != "source-result/1" or action not in adapter(source).ACTIONS
            or not all(isinstance(v, list) for v in (items, via, missing))
            or not all(isinstance(m, str) for m in missing)
            or not raw.get("observed_at")):
        raise ValueError("请先通过平台 normalize 整理回执")
    timestamp(raw["observed_at"])
    options = routes(source, action, raw["input"])
    permitted = {s["via"] for s in options} | {"manual"}
    if any(v not in permitted for v in via):
        raise ValueError("回执路径不属于该动作")
    module = adapter(source)
    if hasattr(module, "canonical_input"):
        if raw["input"] != module.canonical_input(action, raw["input"]):
            raise ValueError("回执参数未经规范化")
    elif action not in ("search", "cart") and raw["input"].get("target") not in [s.get("open") for s in options]:
        raise ValueError("回执目标不是规范链接")
    if any(not isinstance(i, dict) for i in items):
        raise ValueError("回执条目须为对象")
    if hasattr(module, "validate_receipt"):
        module.validate_receipt(raw)
    else:
        _validate_items(module, action, items, raw["input"])
    error = raw["error"]
    if error is not None and (not isinstance(error, dict) or error.keys() != {"code"}):
        raise ValueError("错误字段只能保留错误码")
    if status in ("blocked", "failed", "not_attempted"):
        if items or not error or error["code"] not in {"blocked": BLOCK, "failed": FAIL, "not_attempted": SKIP}[status]:
            raise ValueError("失败或受阻回执不应夹带结果")
    elif status == "empty":
        if (items or error or len(via) != 1 or not (
                (action in EXPLICIT_EMPTY_ACTIONS and via[0] in EXPLICIT_EMPTY_VIAS)
                or (action, via[0]) in getattr(module, "EMPTY_PATHS", ()))):
            raise ValueError("只有来源明确显示列表为空时可标空")
    elif (status not in ("ok", "partial") or not items or bool(missing) != (status == "partial")
          or error and status != "partial"):
        raise ValueError("结果状态与缺项不一致")
    validate_attempts(raw, module, BLOCK, FAIL)
    path = (action, via[0] if via else None)
    if action == "cart" and items and (not isinstance(raw.get("coverage"), dict) or "limit" not in raw["coverage"]):
        raise ValueError("购物车回执须保留读取范围和上限")
    if status in ("ok", "partial") and "coverage" in raw:
        gaps = module.DESCRIBE.get("gaps", {}).get(action, {}).get(via[0], ())
        if not set(gaps).issubset(missing):
            raise ValueError("该路径无法核实的部分须保留在缺项中")
    coverage.validate_coverage(raw, window=getattr(module, "READ_WINDOWS", {}).get(path),
                               paged=path in getattr(module, "PAGED_PATHS", ()))
    return raw
