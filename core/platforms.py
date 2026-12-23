"""Shared entry point for read-only adapters. No tool is executed by route or normalize."""

import argparse
from datetime import datetime, timedelta, timezone
from importlib import import_module
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from core import coverage

SOURCES = ("taobao", "pinduoduo", "xianyu", "zhihu", "1688", "reddit", "x", "bilibili", "youtube", "qqmusic",
           "trip", "anysearch", "exa", "wikidata")
EXECUTABLES = ("opencli", "zhihu-cli")
EXPLICIT_EMPTY_VIAS = {"manual", "host.browser", "host.websearch"}
EXPLICIT_EMPTY_ACTIONS = {"search", "reviews", "cart"}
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
MAX_INPUT = 4_000_000


def adapter(source):
    if source not in SOURCES:
        raise ValueError("未登记的平台")
    return import_module(f"sources.{source}.adapter")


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


def routes(source, action, params):
    module = adapter(source)
    if action not in module.ACTIONS or not isinstance(params, dict):
        raise ValueError("该平台不支持这个动作")
    for k in ("query", "target", "city"):
        value = params.get(k)
        if value is not None and (not isinstance(value, str) or not value.isprintable()
                                  or value.lstrip().startswith("-")):
            raise ValueError("请提供合法的关键词、城市或读取目标")
    return module.routes(action, params)


def capabilities(values):
    return list(dict.fromkeys(v.strip() for entry in values for v in entry.split(",") if v.strip()))


def plan(source, action, params, have, *, local=False):
    """Keep the routes the host declared. Optionally drop paths this machine certainly lacks.

    With local=True every declared path is checked against local files only (no tool runs, no
    network, no login). A path is dropped only when the check says False. Unknown stays. The
    reasons go in a top-level `preflight` list, never into the steps, so check-call still
    matches each step exactly.
    """
    have = capabilities(have)
    steps = [s for s in routes(source, action, params) if s["via"] in have]
    if not local:
        return {"source": source, "action": action, "steps": steps,
                "unavailable": None if steps else "NO_ROUTE"}
    kept, checks = [], []
    for step in steps:
        check = local_check(source, action, step["via"], argv=step.get("argv"))
        if check not in checks:
            checks.append(check)
        if check["local"] is not False:
            kept.append(step)
    return {"source": source, "action": action, "steps": kept,
            "unavailable": None if kept else "NO_ROUTE", "access_checked": False,
            "preflight": checks}


# Sources whose routing lives in their own entry. They can still use the generic local checks.
SELF_ROUTED = ("xiaohongshu",)


def _argv(argv):
    if argv is None:
        return None
    if (not isinstance(argv, (list, tuple)) or not argv
            or not all(isinstance(a, str) and a.isprintable() for a in argv)):
        raise ValueError("argv 须为非空字符串列表")
    return list(argv)


def local_check(source, action, via, params=None, *, argv=None):
    """Local-only availability of one read path: {"via", "local", "reason"}.

    `local` is True when the local pieces look complete, False when this machine certainly
    cannot run the path, None when it cannot be told locally (host tools, unreadable manifest,
    unchecked subcommand). True never means logged in or allowed. Pass `params` to check the
    exact argv that routes would produce, or `argv` for a call a self-routed source built.
    Nothing is executed and nothing touches the network.
    """
    if not isinstance(via, str) or not via:
        raise ValueError("请提供读取路径")
    argv = _argv(argv)
    module = None
    if source in SELF_ROUTED:
        if params is not None:
            raise ValueError("该平台的调用由自身入口生成，请直接传 argv")
    else:
        module = adapter(source)
        if action not in module.ACTIONS:
            raise ValueError("该平台不支持这个动作")
        if params is not None:
            if argv is not None:
                raise ValueError("params 和 argv 只能二选一")
            step = next((s for s in routes(source, action, params) if s["via"] == via), None)
            if step is None:
                raise ValueError("该动作没有此读取路径")
            argv = _argv(step.get("argv"))

    def result(local, reason):
        return {"via": via, "local": local, "reason": reason}

    reader = getattr(module, "OPTIONAL_READERS", {}).get(via)
    if reader is not None:
        try:
            ready = bool(reader.available())
        except (OSError, ValueError, TypeError, KeyError, ImportError):  # not proof either way
            return result(None, f"无法判断可选阅读器 {via} 是否可用")
        if hasattr(reader, "LOCAL_NOTE"):
            return result(ready, reader.LOCAL_NOTE)
        return result(True, f"可选阅读器 {via} 已安装") if ready else \
            result(False, f"可选阅读器 {via} 未安装或版本不符")
    if via == "zhihu-cli":
        if _zhihu_binary():
            return result(True, "已在配置或官方安装位置找到 zhihu-cli")
        return result(False, "未在官方安装位置或 PERSONAL_AGENT_ZHIHU_CLI 找到 zhihu-cli")
    if via == "opencli":
        if not shutil.which("opencli"):
            return result(False, "本机未找到 opencli 命令")
        if argv and argv[0] == "opencli" and len(argv) >= 3:
            site, command = argv[1], argv[2]
        elif argv is None and module is not None and action in getattr(module, "OPTIONAL_OPENCLI", ()):
            site, command = source, action
        else:
            return result(None, "已找到 opencli，未核对具体子命令")
        reads = _opencli_reads(site)
        if reads is None:
            return result(None, "无法读取 OpenCLI 命令清单，未确认子命令")
        if command in reads:
            return result(True, f"OpenCLI 清单列出 {site} {command} 只读命令")
        return result(False, f"OpenCLI 清单未列出 {site} {command} 只读命令")
    if argv and argv[0] == via:
        # A plain local command, e.g. agent-reach. Only its absence is certain.
        if not shutil.which(via):
            return result(False, f"本机未找到 {via} 命令")
        return result(None, f"已找到 {via}，未核对具体子命令")
    if via == "manual":
        return result(None, "仅整理已提供的材料")
    return result(None, "由宿主提供，需宿主确认是否可用")


def local_availability(source, action, via, params=None, *, argv=None):
    """True / False / None: local pieces look complete / certainly missing / unknown."""
    return local_check(source, action, via, params, argv=argv)["local"]


def doctor(source):
    out = {"installed": {x: bool(shutil.which(x)) for x in EXECUTABLES},
           "zhihu_cli_configured": bool(_zhihu_binary()), "access_checked": False}
    module = adapter(source)
    for command in getattr(module, "OPTIONAL_OPENCLI", ()):
        out["opencli_" + command] = local_availability(source, command, "opencli")
    for path, reader in getattr(module, "OPTIONAL_READERS", {}).items():
        out["installed"][path] = reader.available()
    return out


def _error(module, data, exit_code, via):
    raw = data.get("error") if isinstance(data, dict) else None
    code = raw.get("code") if isinstance(raw, dict) else raw
    if isinstance(data, dict):
        code = code or data.get("Code") or data.get("code")
        if str(code) in ("0", "200"):
            code = None
    mapped = getattr(module, "ERROR_CODES", {}).get(str(code), ERRORS.get(str(code), str(code)))
    if mapped in BLOCK:
        return mapped
    if via == "opencli" and hasattr(module, "error_code"):
        refined = module.error_code(data, exit_code)
        if refined in BLOCK | FAIL:
            return refined
    if via in EXECUTABLES and exit_code in getattr(module, "EXIT_CODES", {}):
        return module.EXIT_CODES[exit_code]
    if exit_code == 77:
        return "NEED_LOGIN"
    # Some upstream adapters report a challenge as EMPTY_RESULT / COMMAND_EXEC.
    # Inspect error metadata only, never page or review text. Never return the raw message.
    if isinstance(raw, dict):
        detail = " ".join(str(raw.get(k, "")) for k in ("message", "hint"))
        if re.search(r"captcha|安全验证|验证码|blocked by verification|verification page", detail, re.I):
            return "CAPTCHA"
        if re.search(r"blocked this search|risk control|访问受限|风控", detail, re.I):
            return "ACCESS_RESTRICTED"
    if mapped in FAIL | SKIP:
        return mapped
    if exit_code or raw or (isinstance(data, dict) and (data.get("ok") is False or
            data.get("isError") is True or (code and "Code" in data))):
        return EXITS.get(exit_code, "TOOL_ERROR")
    return None


def normalize(source, action, params, via, data, *, observed_at=None, exit_code=0):
    options = routes(source, action, params)
    if via not in {"manual", *(s["via"] for s in options)}:
        raise ValueError("该动作没有此读取路径")
    if via == "zhihu-mcp" and isinstance(data, dict) and isinstance(data.get("result"), dict):
        data = data["result"]
    module = adapter(source)
    code = _error(module, data, exit_code, via)
    if code == "TOOL_ERROR" and hasattr(module, "failure"):
        code = module.failure(data) or code
    if not code and hasattr(module, "prepare_read"):
        data = module.prepare_read(action, params, data, via)
        code = _error(module, data, exit_code, via)
    items, missing = [], []
    if code in SKIP:
        status = "not_attempted"
    elif code:
        status = "blocked" if code in BLOCK else "failed"
    elif ((via in EXPLICIT_EMPTY_VIAS and action in EXPLICIT_EMPTY_ACTIONS and data == {"empty": True})
          or ((action, via) in getattr(module, "EMPTY_PATHS", ()) and data.get("empty") is True)):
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
    elif status not in ("ok", "partial") or not items or error or bool(missing) != (status == "partial"):
        raise ValueError("结果状态与缺项不一致")
    if status == "not_attempted":
        if via or raw["attempts"]:
            raise ValueError("未执行的动作没有读取路径")
    else:
        if len(via) != 1:
            raise ValueError("请为每次实际读取提供一份回执")
        attempt = {"via": via[0], "result": status}
        if error:
            attempt["code"] = error["code"]
        if raw["attempts"] != [attempt]:
            raise ValueError("路径与尝试记录不一致")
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


def _zhihu_binary():
    # Match the official run.sh layout. Never execute a namesake found on PATH.
    path = os.environ.get("PERSONAL_AGENT_ZHIHU_CLI")
    if path is None:
        home = os.environ.get("ZHIHU_CLI_HOME")
        if not home:
            if sys.platform == "darwin":
                base = os.path.expanduser("~/Library/Application Support")
            elif sys.platform == "linux":
                base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
            else:
                return None
            home = os.path.join(base, "zhihu-cli")
        path = os.path.join(home, "current", "zhihu-cli")
    if os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK):
        return path
    return None


def _opencli_reads(site):
    """Check npm's bundled command manifest without running OpenCLI or its browser bridge."""
    binary = shutil.which("opencli")
    if not binary:
        return None
    try:
        manifest = Path(binary).resolve().parents[2] / "cli-manifest.json"
        if manifest.parent.name != "opencli" or not manifest.is_file():
            return None
        with manifest.open(encoding="utf-8") as f:
            rows = read_json(f)
        if isinstance(rows, list) and rows and all(
                isinstance(r, dict) and all(isinstance(r.get(k), str) and r[k] for k in ("site", "name", "access"))
                for r in rows):
            return sorted({r["name"] for r in rows if r.get("site") == site and r.get("access") == "read"})
    except (OSError, IndexError, ValueError, KeyError, TypeError, RuntimeError):
        pass
    return None  # Unknown layout or old manifest, not proof that a command is missing.


def _copy_captions(data, mode):
    from core.video import caption_lines

    if data.get("truncated") or not isinstance(data.get("subtitles"), list):
        raise ValueError("未取得完整字幕，未复制")
    lines = caption_lines(data["subtitles"], timed=mode == "timed")
    if not lines:
        raise ValueError("字幕为空，未复制")
    try:
        subprocess.run(["/usr/bin/pbcopy"], input="\n".join(lines).encode("utf-8"), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                       env={**os.environ, "LC_ALL": "en_US.UTF-8"})
    except (OSError, subprocess.SubprocessError):
        raise ValueError("已读到字幕，但写入系统剪贴板失败") from None
    return len(lines)


def execute(source, action, params, via, *, allow_metered=False, media_blocked=False, copy_mode=None):
    """Run a registered reader or adapter-generated argv, never a command supplied on stdin."""
    selected = next((s for s in routes(source, action, params) if s["via"] == via), None)
    module = adapter(source)
    reader = getattr(module, "OPTIONAL_READERS", {}).get(via)
    if copy_mode is not None:
        if (action != "read" or not selected or not reader or not getattr(module, "CAPTION_READER", None)
                or copy_mode not in ("plain", "timed")):
            raise ValueError("此路径不支持复制字幕")
        if sys.platform != "darwin" or not os.path.isfile("/usr/bin/pbcopy"):
            raise ValueError("复制字幕需要 macOS 的 pbcopy")
    if selected and via in getattr(module, "REQUIRES_MEDIA_BLOCK", ()) and not media_blocked:
        return normalize(source, action, params, via, {"error": "POLICY_DENIED"})
    if selected and reader:
        try:
            if hasattr(reader, "fetch_call"):
                data = reader.fetch_call(selected["tool"], selected["arguments"])
            elif hasattr(reader, "fetch_request"):
                data = reader.fetch_request(action, selected["params"])
            else:
                data = reader.fetch(selected["open"])
            result = normalize(source, action, params, via, data)
        except (ValueError, TypeError, KeyError, IndexError, OverflowError):
            return normalize(source, action, params, via, {"error": "TOOL_ERROR"})
        if copy_mode and result["items"]:
            count = _copy_captions(data, copy_mode)
            return {"copied": count, "format": copy_mode, "target": selected["open"],
                    "lang": result["items"][0].get("lang"), "track": result["items"][0]["track"]}
        return result
    argv = (selected or {}).get("argv")
    if not argv or via not in EXECUTABLES or argv[0] != via:
        raise ValueError("此路径需要由宿主读取或不可用")
    if via == "opencli":
        reads = _opencli_reads(argv[1])
        if reads is not None and argv[2] not in reads:
            return normalize(source, action, params, via, {"error": "TOOL_UNAVAILABLE"})
    if via == "zhihu-cli" and not allow_metered:
        raise ValueError("知乎可能消耗额度，核对授权后再传 --allow-metered")
    if via == "zhihu-cli":
        binary = _zhihu_binary()
        if not binary:
            return normalize(source, action, params, via, {"error": "TOOL_UNAVAILABLE"})
        argv = [binary, *argv[1:]]
    rc = 0
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=60, check=False)
        rc = p.returncode
        data = json.loads(p.stdout) if p.stdout and len(p.stdout) <= MAX_INPUT else None
    except subprocess.TimeoutExpired:
        data = {"error": "TIMEOUT"}
    except OSError:
        data = {"error": "TOOL_UNAVAILABLE"}
    except (ValueError, RecursionError):
        data = {"error": "TOOL_ERROR"}
    try:
        return normalize(source, action, params, via, data, exit_code=rc)
    except (ValueError, TypeError, KeyError, IndexError):
        return normalize(source, action, params, via, {"error": "TOOL_ERROR"}, exit_code=rc)


def _print_digest_pages(digest):
    """Let a host with a bounded tool window consume one read without a file or a refetch."""
    for block in digest["blocks"]:
        if block["number"] > 1 and not sys.stdin.readline():
            print("字幕尚未全部交付，不能当作全文总结", file=sys.stderr)
            return 1
        print(json.dumps({**digest, "blocks": [block]}, ensure_ascii=False, allow_nan=False), flush=True)
    return 0


def describe_action(source, action):
    """Augment the adapter description with offline checks, without probing account access."""
    from core.describe import LOGIN_NOTE, describe

    out = describe(source, action)
    out["static"] = False
    out["access_checked"] = False
    out["note"] = "local 仅检查本机依赖，null 表示未知。未检查权限或剩余额度。" + LOGIN_NOTE
    for via, path in out["paths"].items():
        if source == "xiaohongshu":
            from sources.xiaohongshu.xhs_tools import check_parts
            checks = check_parts(action, via, path["evidence"]["parts"])
            states = {check["local"] for check in checks}
            path["local"] = states.pop() if len(states) == 1 else None
            path["preflight"] = checks
        else:
            params = out["example"]["params"] if path["runner"] == "agent" else None
            check = local_check(source, action, via, params)
            path.update(local=check["local"], reason=check["reason"])
    return out


def source_main(source, argv):
    cli = argparse.ArgumentParser(prog=f"source {source}", description="生成只读路径、整理回执或显式执行一次查询")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="检查本地命令、清单和可选依赖，不登录或联网")
    info = commands.add_parser("describe", help="查看动作参数、读取范围、登录与额度要求和本机依赖")
    info.add_argument("--action", choices=adapter(source).ACTIONS, required=True)
    extra = getattr(adapter(source), "EXTRA_PARAMS", {})
    for cmd in ("route", "normalize", "run", "check-call"):
        op = commands.add_parser(cmd, allow_abbrev=False)
        op.add_argument("--action", choices=adapter(source).ACTIONS, required=True)
        op.add_argument("--query")
        op.add_argument("--target")
        op.add_argument("--city")
        op.add_argument("--limit", type=int, help="默认值和单位见 describe")
        for name, choices in extra.items():
            op.add_argument("--" + name, choices=choices)
        if cmd == "route":
            op.add_argument("--have", action="append", default=[], help="已获准的读取路径，可重复")
            op.add_argument("--local", action="store_true", help="排除本机确定缺少的工具和子命令")
        if cmd in ("normalize", "run"):
            op.add_argument("--via", required=True)
            if getattr(adapter(source), "CAPTION_READER", None):
                output = op.add_mutually_exclusive_group()
                output.add_argument("--for-digest", nargs="?", const="all",
                                    choices=("all", "paged") if cmd == "run" else ("all",),
                                    help="将完整字幕分块交给宿主 AI。run 可选 paged，每输入一行取下一块")
                if cmd == "run":
                    output.add_argument("--copy", choices=("plain", "timed"), nargs="?", const="plain",
                                        help="macOS 复制整条字幕到剪贴板，plain 为纯文本，timed 带起止时间")
        if cmd == "normalize":
            op.add_argument("--observed-at")
            op.add_argument("--exit-code", type=int, default=0)
        if cmd == "run":
            op.add_argument("--allow-metered", action="store_true", help="已确认可使用知乎额度")
            if getattr(adapter(source), "REQUIRES_MEDIA_BLOCK", ()):
                op.add_argument("--media-blocked", action="store_true",
                                help="宿主已阻止音视频网络请求。此参数仅声明现状，不会配置浏览器")
    a = cli.parse_args(argv)
    for_digest = getattr(a, "for_digest", None)
    if for_digest and a.action != "read":
        cli.error("--for-digest 只接受已有字幕，不能用搜索结果生成视频总结")
    try:
        params = {k: v for k, v in vars(a).items()
                  if k in ("query", "target", "city", "limit", *extra) and v is not None}
        if a.command == "doctor":
            out = doctor(source)
        elif a.command == "describe":
            out = describe_action(source, a.action)
        elif a.command == "route":
            out = plan(source, a.action, params, a.have, local=a.local)
        elif a.command == "check-call":
            call = read_json(sys.stdin)
            if call not in routes(source, a.action, params):
                raise ValueError("调用和已登记的只读路径不一致")
            out = {"allowed": True}
        elif a.command == "normalize":
            out = normalize(source, a.action, params, a.via, read_json(sys.stdin),
                            observed_at=a.observed_at, exit_code=a.exit_code)
        else:
            out = execute(source, a.action, params, a.via, allow_metered=a.allow_metered,
                          media_blocked=getattr(a, "media_blocked", False), copy_mode=getattr(a, "copy", None))
        if for_digest and out["items"]:
            from core.video import digest_input
            out = digest_input(out)
            if for_digest == "paged":
                return _print_digest_pages(out)
        print(json.dumps(out, ensure_ascii=False, allow_nan=False))
        if getattr(a, "copy", None) and not out.get("copied"):
            return 1
    except ValueError as exc:
        cli.error(str(exc))
    except (TypeError, KeyError, IndexError, OverflowError):
        cli.error("请检查工具返回的字段和类型")
    return 0
