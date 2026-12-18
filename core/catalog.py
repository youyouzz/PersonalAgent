"""Read and validate the local source and skill catalog."""

import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent.parent


def load(root=ROOT):
    root = root.resolve()
    data = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    if data["schema"] != "personal-agent/1":
        raise ValueError("未知的目录版本")
    for kind in ("sources", "skills"):
        for name, spec in data[kind].items():
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
                raise ValueError("目录名称须为小写英文、数字和连字符")
            folder = root / kind / name
            for field in ("entry", "guide"):
                path = (folder / spec[field]).resolve(strict=True)
                if folder not in path.parents or not path.is_file():
                    raise ValueError(f"{kind}/{name} 的入口或指南必须在自身目录内")
            if kind == "skills" and not set(spec["sources"]) <= data["sources"].keys():
                raise ValueError(f"技能 {name} 引用了未注册的平台")
    return data
