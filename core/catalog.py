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


def _files(catalog, name, root):
    """Map archive members to the one authoritative file in the checkout."""
    folder = root / "skills" / name
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"技能包不接受符号链接 {rel}")
        if path.is_dir():
            continue
        if rel.as_posix() in ("SKILL.md", "agents/openai.yaml") or (
                (rel.parts[0], rel.suffix) in (("scripts", ".py"), ("references", ".md"))):
            yield rel, path

    # The archive's scripts/ directory is the Python import root.
    for module in ("__init__.py", "receipts.py", "routing.py", "workspace.py"):
        yield Path("scripts/core") / module, root / "core" / module
    for source in catalog["skills"][name]["sources"]:
        spec = catalog["sources"][source]
        for item in (spec["entry"], spec["guide"], *spec.get("modules", [])):
            rel = Path(item)
            if rel.is_absolute() or ".." in rel.parts or rel.suffix not in (".py", ".md"):
                raise ValueError("平台依赖必须是平台目录内的 Python 文件或指南")
            relative = Path("sources") / source / rel
            yield Path("scripts") / relative, root / relative


def _content(root, path, rel):
    if not path.is_file() or path.resolve(strict=True) != path:
        raise ValueError(f"依赖必须是普通文件 {rel}")
    if rel.suffix == ".md" and root / "skills" in path.parents:
        # Rebase links and command examples to the bundled adapters.
        old = Path(os.path.relpath(root / "sources", path.parent)).as_posix()
        new = Path(os.path.relpath("scripts/sources", rel.parent)).as_posix()
        return path.read_text(encoding="utf-8").replace(old + "/", new + "/").encode("utf-8")
    return path.read_bytes()


def bundle(catalog, name, root=ROOT, *, output=None):
    """Write a portable ZIP on demand. A failed build preserves any existing archive."""
    root = root.resolve()
    output = output or root / "dist"
    output.mkdir(exist_ok=True)
    target = output / (name + ".zip")
    with tempfile.TemporaryDirectory(dir=output) as temp:
        archive = Path(temp) / target.name
        with zipfile.ZipFile(archive, "w") as z:
            for rel, path in _files(catalog, name, root):
                info = zipfile.ZipInfo(f"{name}/{rel.as_posix()}")
                if info.filename in z.NameToInfo:
                    raise ValueError(f"重复的打包路径 {rel}")
                info.external_attr = 0o100644 << 16
                z.writestr(info, _content(root, path, rel), compress_type=zipfile.ZIP_DEFLATED)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        os.replace(archive, target)
    return {"skill": name, "path": str(target), "sha256": digest}
