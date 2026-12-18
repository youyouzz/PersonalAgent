"""Read the repository's local catalog and package a skill with its declared dependencies."""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parent.parent


def load(root=ROOT):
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


def bundle(catalog, name, root=ROOT):
    """Only ship code and guides. Materialize file symlinks, never follow external links."""
    spec = catalog["skills"][name]
    folder = root / "skills" / name
    allowed = [folder, root / "core"] + [root / "sources" / item for item in spec["sources"]]
    output = root / "dist"
    output.mkdir(exist_ok=True)
    target = output / (name + ".zip")
    # Build first so a failed write cannot spoil a previous working package.
    with tempfile.TemporaryDirectory(dir=output) as temp:
        archive = Path(temp) / target.name
        with zipfile.ZipFile(archive, "w") as z:
            for path in sorted(folder.rglob("*")):
                rel = path.relative_to(folder)
                if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                    continue
                if path.is_dir() and not path.is_symlink():
                    continue
                actual = path.resolve(strict=True)
                if not actual.is_file() or not any(base in actual.parents for base in allowed):
                    raise ValueError(f"不允许打包 {rel}，请检查依赖路径")
                if (rel.as_posix() not in ("SKILL.md", "agents/openai.yaml") and
                        (rel.parts[0], rel.suffix) not in (("scripts", ".py"), ("references", ".md"))):
                    continue
                info = zipfile.ZipInfo(f"{name}/{rel.as_posix()}")
                info.external_attr = 0o100644 << 16
                z.writestr(info, actual.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        os.replace(archive, target)
    return {"skill": name, "path": str(target), "sha256": digest}
