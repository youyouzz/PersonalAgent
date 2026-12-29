"""Offline availability checks. Never run a program, connect or inspect account state."""

from pathlib import Path
import shutil

from core.adapters import SELF_ROUTED, adapter, get_adapter
from core.errors import EXECUTABLES
from core.receipts import read_json
from core.routing import routes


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
    binary = getattr(module, "BINARY_PATHS", {}).get(via)
    if binary:
        if binary():
            return result(True, f"已在配置或官方安装位置找到 {via}")
        return result(False, f"未在配置或官方安装位置找到 {via}")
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
    if via == "manual":
        return result(None, "仅整理已提供的材料")
    return result(None, "由宿主提供，需宿主确认是否可用")


def local_availability(source, action, via, params=None, *, argv=None):
    """True / False / None: local pieces look complete / certainly missing / unknown."""
    return local_check(source, action, via, params, argv=argv)["local"]


def doctor(source):
    out = {"installed": {x: bool(shutil.which(x)) for x in EXECUTABLES},
           "access_checked": False}
    module = adapter(source)
    for command, locate in getattr(module, "BINARY_PATHS", {}).items():
        out[command.replace("-", "_") + "_configured"] = bool(locate())
    for command in getattr(module, "OPTIONAL_OPENCLI", ()):
        out["opencli_" + command] = local_availability(source, command, "opencli")
    for path, reader in getattr(module, "OPTIONAL_READERS", {}).items():
        out["installed"][path] = reader.available()
    return out


def describe_action(source, action):
    """Augment the adapter description with offline checks, without probing account access."""
    from core.describe import LOGIN_NOTE

    source_adapter = get_adapter(source)
    out = source_adapter.describe(action)
    check_parts = getattr(source_adapter.module, "check_parts", None)
    out["static"] = False
    out["access_checked"] = False
    out["note"] = "local 仅检查本机依赖，null 表示未知。未检查权限或剩余额度。" + LOGIN_NOTE
    for via, path in out["paths"].items():
        if check_parts:
            checks = check_parts(action, via, path["evidence"]["parts"])
            states = {check["local"] for check in checks}
            path["local"] = states.pop() if len(states) == 1 else None
            path["preflight"] = checks
        else:
            params = out["example"]["params"] if path["runner"] == "agent" else None
            check = local_check(source, action, via, params)
            path.update(local=check["local"], reason=check["reason"])
    return out
