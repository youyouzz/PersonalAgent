"""Describe one source action before calling it: parameters, read paths and the evidence each returns.

Static only. Nothing here opens a connection, runs a tool, reads a file or checks this machine.
Numbers come from each adapter's own constants (ACTIONS, LIMITS, MAX_LIMIT, PARTS, FIELDS, SCOPE,
PREFERENCE …). Facts a constant cannot carry, such as whether a path needs a signed-in session or
spends quota, live in the adapter's `DESCRIBE` table. `login` states what a path needs, never
whether the user is signed in now.
"""

from importlib import import_module

from core import content, market, platforms, video
from core.coverage import DEFAULT_LIMIT

SCHEMA = "source-describe/1"
# Sources outside the shared adapter boundary keep their description next to their own code.
OWN_DESCRIPTION = {"xiaohongshu": "sources.xiaohongshu.description"}
SOURCES = (*OWN_DESCRIPTION, *platforms.SOURCES)
LOGIN = ("required", "may_wall", "none", "unknown")
ACCOUNT = ("browser", "credential", "none")
LOGIN_NOTE = ("login 是路径要求，不是当前登录状态。required 需已登录，may_wall 可能遇登录墙，"
              "none 不需登录，unknown 未核实。")
NOTE = "静态说明未检查本机工具、登录状态或额度。" + LOGIN_NOTE
_PATH_DEFAULTS = {
    "manual": {"login": "none", "account": "none"},
    "host.websearch": {"login": "none", "account": "none"},
    "host.browser": {"login": "may_wall", "account": "browser"},
    "host.vision": {"login": "may_wall", "account": "browser"},
}
_UNKNOWN_PATH = {"login": "unknown", "account": "browser"}
_LIMIT_MEANS = {"search": "最多返回的搜索结果条数", "answers": "最多返回的回答摘要条数",
                "reviews": "最多保留的评价条数", "read": "最多保留的评论摘录条数"}
_CAPTIONS_ONLY = "只读已有字幕，不读简介、评论或弹幕，不播放、下载或转写音视频。没有字幕时报告缺口，不当作视频无内容"


def actions(source):
    return tuple(_module(source).ACTIONS)


def describe(source, action):
    """Return a JSON-serializable description of one action of one registered source."""
    module = _module(source)
    if action not in module.ACTIONS:
        raise ValueError(f"{source} 只开放动作 {', '.join(module.ACTIONS)}")
    meta = module.DESCRIBE
    scope = _scope(module, action)
    parts = _parts(module, action, meta)
    out = {"schema": SCHEMA, "source": source, "action": action, "static": True, "note": NOTE,
           "params": _params(module, action, meta),
           "paths": _paths(source, module, action, meta, scope, parts),
           "evidence": {"scope": scope}}
    if parts:
        out["evidence"]["parts"] = parts
    fields = getattr(module, "FIELDS", {}).get(action)
    if fields:
        out["evidence"]["fields"] = {name: _field(rule) for name, rule in fields.items()}
    about = [text for text in (meta.get("about", {}).get(action),
                               _CAPTIONS_ONLY if _is_video(module) and action == "read" else None) if text]
    if _is_video(module) and action == "read":
        out["evidence"]["tracks"] = list(video.TRACKS)
    if about:
        out["about"] = about
    out["example"] = {"params": dict(meta["example"][action])}
    return out


def _module(source):
    if source in OWN_DESCRIPTION:
        return import_module(OWN_DESCRIPTION[source])
    if source in platforms.SOURCES:
        return platforms.adapter(source)
    raise ValueError("未登记的平台：" + "、".join(SOURCES))


def _is_video(module):
    return hasattr(module, "CAPTION_READER")


# ── parameters ────────────────────────────────────────────────────────────────

def _params(module, action, meta):
    if hasattr(module, "describe_params"):
        return module.describe_params(action)
    if hasattr(module, "LIMITS"):  # core.market adapters
        names = market.param_names(action)
        query_len, cap = (1, market.MAX_QUERY), module.LIMITS[action]
    else:
        names = getattr(module, "PARAMS", video.PARAMS)[action]
        query_len = content.QUERY_LENGTH
        cap = getattr(module, "MAX_LIMIT", video.MAX_LIMIT)
        cap = cap.get(action) if isinstance(cap, dict) else cap
    out = {}
    for name in names:
        if name == "query":
            out["query"] = {"required": True, "type": "string", "min_length": query_len[0],
                            "max_length": query_len[1], "means": "单行关键词，不含链接、联系方式或账号提及"}
        elif name == "target":
            out["target"] = {"required": True, "type": "string", "means": meta["target"]}
        elif name == "limit":
            means = meta.get("limit", {}).get(action) or _LIMIT_MEANS.get(action)
            if cap:
                out["limit"] = {"required": False, "type": "integer", "default": DEFAULT_LIMIT, "min": 1,
                                "max": cap, "means": means}
            else:  # A single-item action range-checks a passed limit and ignores it.
                out["limit"] = {"required": False, "type": "integer", "min": 1, "max": market.MAX_ITEMS,
                                "ignored": True, "means": "单品动作不用 limit，传了只做范围检查"}
    out.update(meta.get("params", {}).get(action, {}))
    return out


# ── paths and evidence ───────────────────────────────────────────────────────

def _scope(module, action):
    scope = getattr(module, "SCOPE", None)
    if isinstance(scope, dict):
        return scope[action]
    return "body" if action == "read" else "summary"


def _parts(module, action, meta):
    declared = getattr(module, "PARTS", None)
    if isinstance(declared, dict) and action in declared:
        return list(declared[action])
    return list(meta.get("parts", {}).get(action, ()))


def _order(module, action, meta):
    """Path names in priority order, taken from the adapter's own routes for the example call."""
    vias = [step["via"] for step in module.routes(action, dict(meta["example"][action]))]
    return list(dict.fromkeys(vias + ["manual"]))  # normalize always accepts user material


def _paths(source, module, action, meta, scope, parts):
    own = module.path_parts(action) if hasattr(module, "path_parts") else None
    gaps = meta.get("gaps", {}).get(action, {})
    notes = meta.get("notes", {}).get(action, {})
    readers = getattr(module, "OPTIONAL_READERS", {})
    out = {}
    for order, via in enumerate(own if own is not None else _order(module, action, meta), 1):
        spec = {**_PATH_DEFAULTS.get(via, _UNKNOWN_PATH), **meta.get("paths", {}).get(via, {})}
        spec.update(meta.get("action_paths", {}).get(action, {}).get(via, {}))
        quota = spec.pop("quota", None)
        quota = quota.get(action) if isinstance(quota, dict) else quota
        if source in platforms.SOURCES and (via in platforms.EXECUTABLES or via in readers):
            runner = "agent"
        else:
            runner = "user" if via == "manual" else "host"
        path = {"order": order, "runner": runner, "login": spec["login"], "account": spec["account"],
                "metered": bool(quota)}
        if quota:
            path["quota"] = quota
        window = getattr(module, "READ_WINDOWS", {}).get((action, via))
        if window:
            path["window"] = window
        flags = []
        if runner == "agent" and quota:
            flags.append("--allow-metered")
        if via in getattr(module, "REQUIRES_MEDIA_BLOCK", ()):
            flags.append("--media-blocked")
        if flags:
            path["run_flags"] = flags
        got = own[via] if own is not None else [p for p in parts if p not in gaps.get(via, ())]
        mapping = getattr(module, "SCOPES", {}).get(action)  # scope -> part, when a read spans several
        own_scope = [s for s, part in mapping.items() if part in got] if mapping else scope
        path["evidence"] = {"scope": own_scope, **({"parts": got} if parts else {})}
        missing = [p for p in parts if p not in got]
        if missing:
            path["never"] = missing
        limits = [n for n in (spec.get("note"), notes.get(via)) if n]
        if via == "opencli" and action in getattr(module, "OPTIONAL_OPENCLI", ()):
            limits.append("部分 OpenCLI 版本没有这个命令，先用 doctor 查看")
        if limits:
            path["limits"] = limits
        out[via] = path
    return out


def _field(rule):
    if isinstance(rule, tuple):
        return {"kind": rule[0], "max_length": rule[1]}
    return {"kind": rule}
