"""Local runtime check and bounded result handling for the text-only OpenCLI readers."""

import json
from pathlib import Path
import shutil
import subprocess

from core.catalog import ROOT


def runtime(site):
    node, cli = shutil.which("node"), shutil.which("opencli")
    if not node or not cli:
        return None
    try:
        root = Path(cli).resolve(strict=True).parents[2]
        package = json.loads((root / "package.json").read_text(encoding="utf-8"))
        if (package["name"] == "@jackwener/opencli" and package["version"] == "2.1.0"
                and (root / "dist/src/browser/page.js").is_file()
                and (root / "clis" / site / "utils.js").is_file()):
            return node, root
    except (OSError, IndexError, KeyError, TypeError, ValueError):
        pass
    return None


class Reader:
    """Bind a trusted local script to a source's canonical video ID."""

    def __init__(self, source, script, *extra_fields):
        self.source = source
        self.extra_fields = extra_fields
        self.script = ROOT / "sources" / source / script

    def available(self):
        return self.script.is_file() and runtime(self.source) is not None

    def fetch(self, target):
        from core.platforms import adapter

        ref = adapter(self.source).resolve(target)
        installed = runtime(self.source)
        args = [str(ref[field]) for field in self.extra_fields]
        if not installed or not self.script.is_file():
            return {"error": "TOOL_UNAVAILABLE"}
        node, root = installed
        try:
            proc = subprocess.run(
                [node, str(self.script), str(root), ref["id"], *args],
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
