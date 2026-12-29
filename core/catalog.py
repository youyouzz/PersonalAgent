"""Read the registry, check a selected entry, or validate the whole workspace."""

import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent.parent
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def read_catalog(root=ROOT):
    """Only read the registry. Listing names never imports adapters or visits their files."""
    path = Path(root) / "catalog.json"
    if path.is_symlink():
        raise ValueError("目录文件必须在工作区内")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != "personal-agent/1":
        raise ValueError("未知的目录版本")
    for kind in ("sources", "skills", "knowledge_bases"):
        if not isinstance(data.get(kind), dict):
            raise ValueError(f"目录的 {kind} 必须是对象")
        for name, spec in data[kind].items():
            if not NAME.fullmatch(name):
                raise ValueError("目录名称须为小写英文、数字和连字符")
            if not isinstance(spec, dict):
                raise ValueError(f"{kind}/{name} 的目录声明必须是对象")
    return data


def _check_file(folder, filename, label):
    if (not isinstance(filename, str) or not filename or Path(filename).is_absolute()
            or ".." in Path(filename).parts):
        raise ValueError(f"{label} 须用自身目录内的相对路径")
    try:
        path = (folder / filename).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"{label} 无法访问 {filename}") from exc
    if folder not in path.parents or not path.is_file():
        raise ValueError(f"{label} 必须是自身目录内的文件")


def is_standard_source(spec):
    """Only a source's top-level adapter.py uses the shared platform CLI."""
    return spec.get("entry") == "adapter.py"


def validate_entry(data, kind, name, root=ROOT):
    """Check one workspace entry. Dependencies are names, not a request to load every source."""
    if (kind not in ("sources", "skills", "knowledge_bases") or not isinstance(name, str)
            or not NAME.fullmatch(name) or name not in data[kind]):
        raise ValueError("未登记的平台、技能或知识库")
    spec = data[kind][name]
    label = f"{kind}/{name}"
    if kind == "knowledge_bases":
        # Check the declaration used by library.locate without resolving a personal library.
        for field in ("env", "default_path", "guide"):
            value = spec.get(field)
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                raise ValueError(f"{label} 的 {field} 须为有效的非空字符串")
        if Path(spec["default_path"]).is_absolute():
            raise ValueError(f"{label} 的 default_path 须为相对路径")
        if "/" in spec["guide"] or spec["guide"] in (".", ".."):
            raise ValueError(f"{label} 的 guide 须是库根目录下的文件名")
        return spec
    if not isinstance(spec.get("description"), str) or not spec["description"].strip():
        raise ValueError(f"{label} 缺少简介")
    folder = Path(root).resolve() / kind / name
    for field in ("entry", "guide"):
        _check_file(folder, spec.get(field), f"{label} 的 {field}")
    if kind == "sources" and not is_standard_source(spec):
        _check_file(folder, "adapter.py", f"{label} 的适配器")
    if kind == "skills":
        for group in ("sources", "knowledge_bases"):
            names = spec.get(group, [] if group == "knowledge_bases" else None)
            if (not isinstance(names, list) or any(not isinstance(n, str) or n not in data[group]
                                                   for n in names) or len(set(names)) != len(names)):
                raise ValueError(f"技能 {name} 的 {group} 依赖未注册、重复或格式有误")
    return spec


def citation_sources(data, *, host=None):
    """Check all domain declarations for doctor, or only those matching the current URL."""
    from core.web_search import public_host

    by_domain = {}
    for name, spec in data["sources"].items():
        domains = spec.get("citation_domains", [])
        if not isinstance(domains, list):
            if host is not None:
                continue
            raise ValueError(f"{name} 的 citation_domains 须为域名数组")
        for domain in domains:
            if host is not None and (not isinstance(domain, str)
                                     or not (host == domain or host.endswith("." + domain))):
                continue
            if not public_host(domain) or domain in by_domain:
                raise ValueError(f"{name} 的引用域名无效或重复")
            by_domain[domain] = name
    return by_domain


def _actions(source):
    """Exercise static descriptions only. Do not probe local tools, credentials or readers."""
    from core.adapters import get_adapter
    try:
        adapter = get_adapter(source)
        for action in adapter.actions:
            info = adapter.describe(action)
            if (info["source"] != source or info["action"] != action or info["static"] is not True
                    or not info["params"] or not info["paths"] or not info["example"]["params"]):
                raise ValueError(f"{action} 的动作说明不完整")
            json.dumps(info, allow_nan=False)
        return list(adapter.actions)
    except Exception as exc:
        raise ValueError(f"平台 {source} 的适配器或动作说明无效，{exc}") from exc


def load(root=ROOT):
    """Validate all registered entries. Never import code from a caller-supplied workspace."""
    root = Path(root).resolve()
    data = read_catalog(root)
    for kind in ("sources", "skills", "knowledge_bases"):
        for name in data[kind]:
            validate_entry(data, kind, name, root)
    citation_sources(data)
    if root == ROOT:
        for source, spec in data["sources"].items():
            if "actions" in spec:
                raise ValueError(f"平台 {source} 的动作已由适配器声明，请移除目录中的 actions")
            spec["actions"] = _actions(source)
    return data
