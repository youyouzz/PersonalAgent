"""Execute only a registered reader or an adapter-generated command."""

import json
import os
import subprocess
import sys

from core import preflight
from core.adapters import adapter, get_adapter
from core.errors import EXECUTABLES
from core.receipts import MAX_INPUT, normalize
from core.routing import routes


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
    if (selected and (reader or "argv" in selected) and not allow_metered
            and get_adapter(source).describe(action)["paths"][via]["metered"]):
        raise ValueError("该路径可能消耗额度，核对授权后再传 --allow-metered")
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
        reads = preflight._opencli_reads(argv[1])
        if reads is not None and argv[2] not in reads:
            return normalize(source, action, params, via, {"error": "TOOL_UNAVAILABLE"})
    locate = getattr(module, "BINARY_PATHS", {}).get(via)
    if locate:
        binary = locate()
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
