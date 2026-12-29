"""Translate known diagnostics without retaining upstream messages or page text."""

import re

EXECUTABLES = ("opencli", "zhihu-cli")
BLOCK = {"NEED_LOGIN", "CAPTCHA", "RATE_LIMITED", "ACCESS_RESTRICTED", "QUOTA_EXCEEDED"}
FAIL = {"TIMEOUT", "TOOL_ERROR", "TOOL_UNAVAILABLE", "NO_CONTENT", "NOT_FOUND", "BAD_INPUT"}
SKIP = {"NO_ROUTE", "SOURCE_STOPPED", "SKIPPED", "POLICY_DENIED"}
ERRORS = {
    "LOGIN_WALL": "NEED_LOGIN", "AUTH_INVALID": "NEED_LOGIN", "AUTH_REQUIRED": "NEED_LOGIN", "SECURITY_BLOCK": "ACCESS_RESTRICTED",
    "PLATFORM_BLOCKED": "ACCESS_RESTRICTED", "EMPTY_RESULT": "NO_CONTENT",
    "BROWSER_CONNECT": "TOOL_UNAVAILABLE", "ADAPTER_LOAD": "TOOL_UNAVAILABLE",
    "ARGUMENT": "BAD_INPUT",
}
EXITS = {2: "BAD_INPUT", 66: "NO_CONTENT", 69: "TOOL_UNAVAILABLE", 75: "TIMEOUT",
         77: "NEED_LOGIN", 78: "TOOL_UNAVAILABLE"}
_SUCCESS_CODES = ("0", "200")


def _codes(data, mapping):
    raw = data.get("error") if isinstance(data, dict) else None
    code = raw.get("code") if isinstance(raw, dict) else raw
    codes = [code]
    if isinstance(data, dict):
        codes.extend((data.get("Code"), data.get("code")))
    for value in codes:
        if value is not None and str(value) not in _SUCCESS_CODES:
            yield mapping.get(str(value), ERRORS.get(str(value), str(value)))


def refusal(data, mapping, *, http_error=False):
    """A nested diagnostic must never mask a refusal in the response envelope."""
    if not isinstance(data, dict):
        return None
    for name in _codes(data, mapping):
        if name in BLOCK:
            return name
    raw = data.get("error")
    failed = http_error or raw or data.get("ok") is False or data.get("isError") is True
    if not failed and not any(data.get(k) and str(data[k]) not in _SUCCESS_CODES for k in ("code", "Code")):
        return None
    # Some upstream adapters report a challenge as EMPTY_RESULT / COMMAND_EXEC.
    # Inspect error metadata only, never page or review text. Never return the raw message.
    details = [data.get("message"), data.get("hint")]
    if isinstance(raw, str):
        details.append(raw)
    if isinstance(raw, dict):
        details.extend(raw.get(k) for k in ("message", "hint"))
    detail = " ".join(value for value in details if isinstance(value, str))
    if re.search(r"captcha|安全验证|验证码|blocked by verification|verification page", detail, re.I):
        return "CAPTCHA"
    if re.search(r"请(?:先|重新)?登[录陆]|需要登[录陆]|登录(?:失效|已过期)|未登[录陆]|"
                 r"(?:log[ -]?in|sign[ -]?in|authentication)[ _-]required|please (?:log|sign) in|unauthorized",
                 detail, re.I):
        return "NEED_LOGIN"
    if re.search(r"blocked this search|risk control|access (?:denied|restricted)|forbidden|"
                 r"访问受限|拒绝访问|禁止访问|无权访问|风控", detail, re.I):
        return "ACCESS_RESTRICTED"
    if re.search(r"(?:额度|配额)(?:已)?(?:不足|耗尽|用完|超限)|quota[ _-]?(?:exceeded|exhausted)|insufficient credits",
                 detail, re.I):
        return "QUOTA_EXCEEDED"
    if re.search(r"限流|(?:请求|访问)(?:过于|太)?频繁|rate[ _-]?limit|too many requests", detail, re.I):
        return "RATE_LIMITED"
    return None


def error_code(module, data, exit_code, via):
    mapping = getattr(module, "ERROR_CODES", {})
    blocked = refusal(data, mapping)
    if blocked:
        return blocked
    raw = data.get("error") if isinstance(data, dict) else None
    mapped = next(_codes(data, mapping), None)
    if via == "opencli" and hasattr(module, "error_code"):
        refined = module.error_code(data, exit_code)
        if refined in BLOCK | FAIL:
            return refined
    if via in EXECUTABLES and exit_code in getattr(module, "EXIT_CODES", {}):
        return module.EXIT_CODES[exit_code]
    if exit_code == 77:
        return "NEED_LOGIN"
    if mapped in FAIL | SKIP:
        return mapped
    if exit_code or raw or (isinstance(data, dict) and (data.get("ok") is False or
            data.get("isError") is True or (mapped and "Code" in data))):
        return EXITS.get(exit_code, "TOOL_ERROR")
    return None
