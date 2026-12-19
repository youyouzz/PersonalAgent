"""Read-only tool routes for the Xiaohongshu source: path choice, allowlist and OpenCLI output.

Commands were checked against OpenCLI f0a9f7d, Agent Reach 3bf3f00 and xiaohongshu-mcp 9aa8366.
This module only builds and checks calls. The host runs them.
"""

import json
import re
from urllib.parse import quote, urlsplit

from core.routing import select_paths
from sources.xiaohongshu.xhs_source import (BLOCK, DEFAULT_LIMIT, FALLBACK, FINAL, GROUP, MAX_COMMENT_LIMIT,
                        MAX_ITEMS, PARTS, SORTS, VIAS,
                        _action, _code, _DAY, _excerpt, _fields, _query, _string_list,
                        _TOKEN, note_id, note_key, page_date, parse_time, redact,
                        sensitive_reason, signed_url)


STOP_REASON = {
    "block": "平台要求登录、验证或限流。停止此来源的自动操作，请用户本人在官方页面处理，不换工具、账户、截图或镜像",
    "final": "输入有误、内容不存在或动作不被允许，换路径也无济于事",
    "spent": "本次动作已用掉唯一一次替代路径",
    "only": "用户指定了唯一工具，失败后不擅自切换",
}
PREFERENCE = {
    "results": ("mcp", "opencli", "agent-reach", "host.browser", "host.vision"),
    "body": ("mcp", "opencli", "agent-reach", "host.browser", "host.vision"),
    "author_replies": ("mcp", "opencli", "agent-reach", "host.browser", "host.vision"),
    "images": ("host.vision",),
    "share_link": ("host.browser",),
}
STRUCTURED = ("mcp", "opencli", "agent-reach")
ALLOWLIST = {
    "opencli": ("xiaohongshu search", "xiaohongshu note", "xiaohongshu comments"),
    "agent-reach": ("xiaohongshu search", "xiaohongshu read", "xiaohongshu comments"),
    "mcp": ("search_feeds", "get_feed_detail"),
    "host.browser": ("open https://www.xiaohongshu.com/search_result?keyword=…",
                     "open 已打开笔记的站内链接"),
}
OPENCLI_OPTIONS = {
    "search": {"--limit": "limit", "--sort": ("comprehensive", "latest", "most-liked",
                                              "most-commented", "most-collected"),
               "--note-type": ("all", "video", "image"),
               "--publish-time": ("anytime", "day", "week", "half-year")},
    "note": {},
    "comments": {"--limit": "limit", "--with-replies": ("true", "false")},
}
AGENT_REACH_OPTIONS = {"search": {"--limit": "limit", "--timeout": "seconds",
                                  "--backend": ("opencli",)},
                       "read": {"--timeout": "seconds", "--backend": ("opencli",)},
                       "comments": {"--limit": "limit", "--timeout": "seconds",
                                    "--backend": ("opencli",)}}
MCP_ARGUMENTS = {"search_feeds": ("keyword", "filters"),
                 "get_feed_detail": ("feed_id", "xsec_token", "load_all_comments", "limit",
                                     "click_more_replies", "reply_limit", "scroll_speed")}
MCP_FILTERS = {"sort_by": ("综合", "最新", "最多点赞", "最多评论", "最多收藏"),
               "note_type": ("不限", "视频", "图文"),
               "publish_time": ("不限", "一天内", "一周内", "半年内")}


def _calls(via, parts, action, query, sort, limit, url, comment_limit):
    """Exact read-only invocations. The host runs them and keeps output out of saved files."""
    if action == "search":
        if via == "opencli":
            return [{"argv": ["opencli", "xiaohongshu", "search", query, "--limit", str(limit),
                              "--sort", sort, "-f", "json"]}]
        if via == "agent-reach":
            return [{"argv": ["agent-reach", "xiaohongshu", "search", query,
                              "--limit", str(limit)]}]
        if via == "mcp":
            return [{"tool": "search_feeds", "arguments": {
                "keyword": query, "filters": {"sort_by": "最新" if sort == "latest" else "综合"}}}]
        if via == "host.browser":
            return [{"open": "https://www.xiaohongshu.com/search_result?keyword="
                     + quote(query, safe="")}]
        return []
    calls = []
    if via == "opencli":
        if "body" in parts:
            calls.append({"argv": ["opencli", "xiaohongshu", "note", url, "-f", "json"]})
        if "author_replies" in parts:
            calls.append({"argv": ["opencli", "xiaohongshu", "comments", url, "--limit",
                                   str(comment_limit), "--with-replies", "true", "-f", "json"]})
    elif via == "agent-reach":
        if "body" in parts:
            calls.append({"argv": ["agent-reach", "xiaohongshu", "read", url]})
        if "author_replies" in parts:
            calls.append({"argv": ["agent-reach", "xiaohongshu", "comments", url,
                                   "--limit", str(comment_limit)]})
    elif via == "mcp":
        query_part = urlsplit(url).query
        token = dict(p.partition("=")[::2] for p in query_part.split("&"))["xsec_token"]
        arguments = {"feed_id": note_id(url), "xsec_token": token}
        if "author_replies" in parts:
            arguments.update(load_all_comments=True, click_more_replies=True, limit=comment_limit)
        calls.append({"tool": "get_feed_detail", "arguments": arguments})
    elif via == "host.browser":
        calls.append({"open": url})
    return calls


def check_parts(action, via, parts):
    """Check each required subcommand without passing a URL, token or search text to diagnostics."""
    from core.platforms import local_check

    if via not in ("opencli", "agent-reach"):
        return [dict(local_check("xiaohongshu", action, via), parts=parts)]
    if via == "agent-reach":
        wrapper = local_check("xiaohongshu", action, via, argv=[via])
        if wrapper["local"] is False:
            return [dict(wrapper, parts=parts)]
    checks = []
    for part in parts:
        call, = _calls("opencli", [part], action, "", "latest", 1, "", 1)
        check = local_check("xiaohongshu", action, "opencli", argv=call["argv"])
        if via == "agent-reach" and check["local"] is not False:
            check.update(local=None, reason=wrapper["reason"] + "。" + check["reason"])
        checks.append(dict(check, via=via, parts=[part]))
    return checks


def route(action, have, *, need=None, only=None, tried=(), query=None, sort="latest",
          limit=DEFAULT_LIMIT, url=None, comment_limit=DEFAULT_LIMIT, local=False):
    """Choose a permitted path for each needed part and print the read-only calls.

    `have` lists the paths the host can use now, `tried` holds (via, code) failures already
    seen in this action. Blocks and final errors stop the source. A transient failure allows
    one replacement from an independent path, never when the user fixed a single tool.
    """
    action = _action(action)
    have = _string_list(list(have), VIAS, "have")
    need = _string_list(list(need or PARTS[action]), PARTS[action], "need", empty=False)
    if only is not None and only not in have:
        raise ValueError("指定的唯一工具不在可用路径中")
    failures = []
    for via, code in tried:
        if via not in VIAS:
            raise ValueError("tried 的路径不认识")
        failures.append((via, _code(code, "tried 的 code")))
    if action == "search":
        query = _query(query)
        if sort not in SORTS:
            raise ValueError("sort 只能是 latest 或 comprehensive")
        if type(limit) is not int or not 1 <= limit <= MAX_ITEMS["search"]:
            raise ValueError(f"limit 须为 1 到 {MAX_ITEMS['search']}")
        signed, inputs = None, {"query": query, "sort": sort, "limit": limit}
    else:
        if type(comment_limit) is not int or not 1 <= comment_limit <= MAX_COMMENT_LIMIT:
            raise ValueError(f"comment_limit 须为 1 到 {MAX_COMMENT_LIMIT}")
        signed, inputs = signed_url(url), {"key": note_key(url)}
    retryable = [code for _, code in failures if code in FALLBACK]
    stop = next(((c, "block") for _, c in failures if c in BLOCK), None) or \
        next(((c, "final") for _, c in failures if c in FINAL), None)
    if not stop and retryable and only:
        stop = (retryable[-1], "only")
    if not stop and len(retryable) > 1:
        stop = (retryable[-1], "spent")
    if stop:
        return {"action": action, "input": inputs, "stop": {"code": stop[0],
                "reason": STOP_REASON[stop[1]]}, "steps": [], "unavailable": need,
                "replacements_left": 0, **({"access_checked": False, "preflight": []} if local else {})}
    usable = have
    if action == "read" and not signed:
        usable = [v for v in have if v not in STRUCTURED]
    left = 0 if only else 1 - len(retryable)
    preference = PREFERENCE
    checks = []
    if local:
        preference = {part: list(PREFERENCE[part]) for part in need}
        for via in usable:
            parts = [part for part in need if via in preference[part]]
            if parts and only in (None, via):
                checks.extend(check_parts(action, via, parts))
        for check in checks:
            if check["local"] is False:
                for part in check["parts"]:
                    preference[part].remove(check["via"])
    paths, unavailable = select_paths(need, usable, preference, GROUP, only=only,
                                      failed=[v for v, _ in failures], allow_fallback=bool(left))
    steps = []
    for via, parts, backup in sorted(paths, key=lambda p: -1 if p[0] in STRUCTURED else VIAS.index(p[0])):
        target = None if action == "search" else \
            signed or "https://www.xiaohongshu.com/explore/" + note_id(url)
        steps.append({"via": via, "parts": parts, "calls": _calls(
            via, parts, action, query, sort, limit, target, comment_limit), "fallback": backup})
    result = {"action": action, "input": inputs, "stop": None, "steps": steps,
              "unavailable": unavailable, "replacements_left": left}
    if local:
        result.update(access_checked=False, preflight=checks)
    if action == "read" and not signed and set(have) & set(STRUCTURED):
        result["hint"] = "命令行和 MCP 读帖需要搜索结果给出的带 xsec_token 的完整链接"
    return result


def _parse_argv(argv, options, formatted):
    positional, values, i = [], {}, 0
    while i < len(argv):
        arg = argv[i]
        if arg.startswith("-"):
            name, eq, value = arg.partition("=")
            if name == "--format":
                name = "-f"
            if not eq:
                if i + 1 >= len(argv):
                    raise ValueError(f"{name} 缺少取值")
                value, i = argv[i + 1], i + 1
            if name == "-f":
                if not formatted:
                    raise ValueError("该工具不接受 -f")
                if value != "json":
                    raise ValueError("只接受 -f json 输出")
            elif name not in options:
                raise ValueError(f"不允许的参数 {name}")
            elif name in values:
                raise ValueError(f"参数 {name} 重复")
            else:
                rule = options[name]
                if rule == "limit":
                    if not re.fullmatch(r"[1-9]\d?", value) or int(value) > 50:
                        raise ValueError(f"{name} 须为 1 到 50")
                elif rule == "seconds":
                    if not re.fullmatch(r"\d{1,3}(?:\.\d+)?", value):
                        raise ValueError(f"{name} 须为秒数")
                elif value not in rule:
                    raise ValueError(f"{name} 只能取 {'/'.join(rule)}")
            values[name] = value
        else:
            positional.append(arg)
        i += 1
    return positional, values


def check_call(call):
    """Raise ValueError unless a planned tool call is one of the read-only operations.

    `call` is {"via": ..., "argv": [...]}, {"via": "mcp", "tool": ..., "arguments": {...}} or
    {"via": "host.browser", "open": url}. Use it before running a command and to filter the
    tool list a host shows the model.
    """
    if not isinstance(call, dict) or call.get("via") not in VIAS:
        raise ValueError("请给出 via 与调用内容")
    via = call["via"]
    if via in ("opencli", "agent-reach"):
        _fields(call, ("via", "argv"), ("via", "argv"), "调用")
        argv = call["argv"]
        if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
            raise ValueError("argv 须为字符串数组")
        if len(argv) < 4:
            raise ValueError("argv 不完整")
        if argv[0] != via or argv[1] != "xiaohongshu":
            raise ValueError(f"只允许 {via} xiaohongshu 的只读命令")
        command = argv[2]
        options = (OPENCLI_OPTIONS if via == "opencli" else AGENT_REACH_OPTIONS).get(command)
        if options is None:
            raise ValueError(f"{via} xiaohongshu {command} 不在只读名单 "
                             f"{', '.join(ALLOWLIST[via])} 中")
        positional, values = _parse_argv(argv[3:], options, via == "opencli")
        if command == "search":
            if via == "opencli" and len(positional) != 1:
                raise ValueError("search 只接受一个检索词")
            _query(" ".join(positional))
        else:
            if len(positional) != 1 or not signed_url(positional[0]):
                raise ValueError(f"{command} 需要带 xsec_token 的完整笔记链接")
        if via == "opencli" and values.get("-f") != "json":
            raise ValueError("opencli 须加 -f json")
        return True
    if via == "mcp":
        _fields(call, ("via", "tool", "arguments"), ("via", "tool", "arguments"), "调用")
        tool, arguments = call["tool"], call["arguments"]
        if not isinstance(tool, str) or tool not in MCP_ARGUMENTS:
            raise ValueError(f"MCP 工具 {tool} 不在只读名单 {', '.join(ALLOWLIST['mcp'])} 中")
        _fields(arguments, MCP_ARGUMENTS[tool],
                ("keyword",) if tool == "search_feeds" else ("feed_id", "xsec_token"), "MCP 参数")
        if tool == "search_feeds":
            _query(arguments["keyword"])
            filters = arguments.get("filters", {})
            _fields(filters, MCP_FILTERS, (), "MCP 筛选")
            if any(filters[k] not in MCP_FILTERS[k] for k in filters):
                raise ValueError("MCP 筛选取值不认识")
        else:
            if not isinstance(arguments["feed_id"], str) or not re.fullmatch(
                    r"[0-9a-f]{24}", arguments["feed_id"]):
                raise ValueError("feed_id 须为 24 位小写十六进制")
            if not isinstance(arguments["xsec_token"], str) or not _TOKEN.fullmatch(
                    arguments["xsec_token"]):
                raise ValueError("xsec_token 格式异常")
            for name in ("load_all_comments", "click_more_replies"):
                if not isinstance(arguments.get(name, False), bool):
                    raise ValueError(name + " 须为布尔值")
            for name in ("limit", "reply_limit"):
                value = arguments.get(name, 1)
                if type(value) is not int or not 1 <= value <= 50:
                    raise ValueError(name + " 须为 1 到 50")
            if arguments.get("scroll_speed", "normal") not in ("slow", "normal", "fast"):
                raise ValueError("scroll_speed 只能是 slow/normal/fast")
        return True
    if via == "host.browser":
        _fields(call, ("via", "open"), ("via", "open"), "调用")
        target = call["open"]
        if isinstance(target, str) and target.startswith(
                "https://www.xiaohongshu.com/search_result?keyword="):
            if not re.fullmatch(r"[\x21-\x7e]+", target) or "&" in target or "#" in target:
                raise ValueError("搜索页链接只能带 keyword")
            return True
        if not isinstance(target, str) or target.startswith("/"):
            raise ValueError("浏览器只打开小红书搜索页或笔记的完整链接")
        note_id(target)
        return True
    raise ValueError(f"{via} 没有可检查的调用，由宿主按用户授权执行")


def filter_tools(via, names):
    """Keep only allowlisted tool names, e.g. an MCP server's tools/list."""
    allowed = set(MCP_ARGUMENTS) if via == "mcp" else set(ALLOWLIST.get(via, ()))
    return [name for name in names if name in allowed]


# ── OpenCLI output to material ────────────────────────────────────────────────

OPENCLI_CODES = {
    **{code: code for code in BLOCK}, "PLATFORM_BLOCKED": "ACCESS_RESTRICTED",
    "AUTH_REQUIRED": "NEED_LOGIN", "LOGIN_WALL": "NEED_LOGIN",
    "SECURITY_BLOCK": "ACCESS_RESTRICTED", "TIMEOUT": "TIMEOUT", "SESSION_BUSY": "BUSY",
    "EMPTY_RESULT": "NO_CONTENT", "BROWSER_CONNECT": "TOOL_UNAVAILABLE",
    "ADAPTER_LOAD": "TOOL_UNAVAILABLE", "CONFIG": "TOOL_UNAVAILABLE",
    "ARGUMENT": "BAD_INPUT", "usage_error": "BAD_INPUT",
}
OPENCLI_EXIT = {2: "BAD_INPUT", 66: "NO_CONTENT", 69: "TOOL_UNAVAILABLE", 75: "TIMEOUT",
                77: "NEED_LOGIN", 78: "TOOL_UNAVAILABLE"}


def _flat(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _quoted(excerpts, texts):
    found = []
    for excerpt in excerpts:
        _excerpt(excerpt)
        source = next((t for t in texts if _flat(excerpt) in _flat(t[0])), None)
        if source is None:
            raise ValueError("摘录与可核实的工具输出不符，请检查出处")
        found.append((excerpt, source[1]))
    return found


def opencli_attempt(command, stdout, exit_code, *, observed_at, excerpts=(), author_id=None,
                    limit=DEFAULT_LIMIT):
    """Convert one OpenCLI xiaohongshu run into a material attempt for `normalize`.

    Search titles are masked and clipped automatically. Note and comment excerpts are chosen
    by the model and must appear in the tool output. EMPTY_RESULT is never a confirmed zero.
    A comments run keeps the author's verified excerpts but never marks `author_replies` as
    read: completion needs a later browser or manual attempt that saw the whole thread.
    `limit` is still checked for the command line but no longer implies completion.
    """
    if command not in OPENCLI_OPTIONS:
        raise ValueError("只转换 search、note、comments 的输出")
    if type(exit_code) is not int:
        raise ValueError("exit_code 须为整数")
    parse_time(observed_at)
    try:
        payload = json.loads(stdout) if stdout.strip() else None
    except ValueError:
        payload = None
    failure = isinstance(payload, dict) and (payload.get("ok") is False or
                                             isinstance(payload.get("error"), dict))
    if exit_code or failure:
        upstream = payload.get("error", {}).get("code") if failure and isinstance(
            payload.get("error"), dict) else None
        code = OPENCLI_CODES.get(upstream) if isinstance(upstream, str) else None
        if code not in BLOCK and exit_code == 77:
            code = "NEED_LOGIN"
        code = code or OPENCLI_EXIT.get(exit_code) or "TOOL_ERROR"
        return {"via": "opencli", "result": "blocked" if code in BLOCK else "failed",
                "code": code, "parts": [], "items": []}
    if isinstance(payload, dict) and payload.get("ok") is True:
        payload = payload.get("data")
    if not isinstance(payload, list) or not all(isinstance(r, dict) for r in payload):
        return {"via": "opencli", "result": "failed", "code": "TOOL_ERROR", "parts": [],
                "items": []}
    if command == "search":
        items, skipped = [], 0
        for row in payload:
            try:
                key = note_key(str(row.get("url", "")))
            except ValueError:
                skipped += 1
                continue
            text = redact(row.get("title", ""))
            day = row.get("published_at")
            if any(i["key"] == key for i in items):
                continue
            if not text or sensitive_reason(text):
                skipped += 1
                continue
            items.append({"key": key, "scope": "card", "excerpt": text,
                          "source_time": day if isinstance(day, str) and _DAY.fullmatch(day)
                          and page_date(day, observed_at) == day else None})
        if not items:
            return {"via": "opencli", "result": "failed", "code": "NO_CONTENT", "parts": [],
                    "items": []}
        return {"via": "opencli", "result": "partial" if skipped else "ok",
                "parts": [] if skipped else ["results"], "items": items}
    if command == "note":
        fields = {r.get("field"): r.get("value") for r in payload}
        if not fields.get("title") and not fields.get("content"):
            return {"via": "opencli", "result": "failed", "code": "NO_CONTENT", "parts": [],
                    "items": []}
        if not excerpts:
            raise ValueError("请用 excerpt 摘出正文中与任务相关的原句")
        day = page_date(fields.get("date"), observed_at)
        texts = [(str(fields.get("title") or "") + " " + str(fields.get("content") or ""), day)]
        items = [{"scope": "body", "excerpt": e, "source_time": d}
                 for e, d in _quoted(excerpts, texts)]
        # Missing image URLs do not establish that the post has no images.
        return {"via": "opencli", "result": "ok", "parts": ["body"], "items": items}
    # Nicknames can coincide. Compare the comment with the post author within this
    # invocation only. Neither identifier nor nickname belongs in a receipt.
    if not isinstance(author_id, str) or not re.fullmatch("[0-9a-f]{24}", author_id):
        raise ValueError("核实作者回复需要本轮对应笔记的作者 ID，不能只凭昵称")
    if type(limit) is not int or not 1 <= limit <= MAX_COMMENT_LIMIT:
        raise ValueError(f"评论上限须为 1 到 {MAX_COMMENT_LIMIT}")
    if not payload:
        # The adapter prints [] for a note without comments, an unreadable total and
        # image-only threads alike, so an empty list is tool silence, not zero replies.
        return {"via": "opencli", "result": "failed", "code": "NO_CONTENT", "parts": [],
                "items": []}
    rows = [r for r in payload if r.get("userId") == author_id]
    texts = [(r.get("text") or "", page_date(r.get("time"), observed_at)) for r in rows]
    items = [{"scope": "author_reply", "excerpt": e, "source_time": d}
             for e, d in _quoted(excerpts, texts)]
    # The rows carry no comment total, has-more flag or stalled-scroll sign; the adapter
    # only warns on stderr. Fewer rows than --limit can be a stalled load, nested replies
    # are expanded a few rounds only, and image-only comments drop with their replies.
    return {"via": "opencli", "result": "partial", "parts": [], "items": items}
