"""Cross-source batch rules. Each adapter owns its receipt format and error codes."""

from hashlib import sha256
import json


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
        if ((result["error"] or {}).get("code") in blocked
                or (isinstance(result.get("page_info"), dict)
                    and result["page_info"].get("interruption") in blocked)):
            stopped.add(source)
        yield result
