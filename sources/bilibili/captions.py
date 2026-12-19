"""Optional text-only reader using the connected OpenCLI browser. No credential export."""

import json
from pathlib import Path
import shutil
import subprocess


def _runtime():
    node, cli = shutil.which("node"), shutil.which("opencli")
    if not node or not cli:
        return None
    try:
        root = Path(cli).resolve(strict=True).parents[2]
        package = json.loads((root / "package.json").read_text(encoding="utf-8"))
        if (package["name"] == "@jackwener/opencli" and package["version"] == "2.1.0"
                and (root / "dist/src/browser/page.js").is_file()
                and (root / "clis/bilibili/utils.js").is_file()):
            return node, root
    except (OSError, IndexError, KeyError, TypeError, ValueError):
        pass
    return None


def available():
    return _runtime() is not None


def fetch(target):
    from sources.bilibili.adapter import resolve

    ref = resolve(target)
    runtime = _runtime()
    if not runtime:
        return {"error": "TOOL_UNAVAILABLE"}
    node, root = runtime
    try:
        proc = subprocess.run(
            [node, str(Path(__file__).with_suffix(".mjs")), str(root), ref["id"], str(ref["part"])],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=65, check=False)
        if proc.returncode or len(proc.stdout) > 4_000_000:
            return {"error": "TOOL_ERROR"}
        data = json.loads(proc.stdout)
        if not isinstance(data, dict):
            return {"error": "TOOL_ERROR"}
        if "error" not in data:
            data["url"] = ref["url"]
        return data
    except subprocess.TimeoutExpired:
        return {"error": "TIMEOUT"}
    except (OSError, ValueError):
        return {"error": "TOOL_ERROR"}
