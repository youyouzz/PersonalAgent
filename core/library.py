"""Local library discovery, safe text reads and a rebuildable directory of notes."""

import csv
from datetime import date
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import stat
import unicodedata

from core.catalog import ROOT

NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
NOTES = {".md": "markdown", ".markdown": "markdown", ".csv": "csv"}
MAX_FILES, MAX_NOTE_BYTES, MAX_INDEX_BYTES = 20000, 5 << 20, 32 << 20

FENCE = re.compile(r"\s*(?:>\s*)*(`{3,}|~{3,})")
SCHEMA = "life-library-index/1"
INDEX_NAME = "index.json"


class LibraryError(Exception):
    """A user-facing error without absolute paths or private text."""


class Inventory:
    def __init__(self):
        self.files, self.dirs, self.links, self.skipped = {}, {""}, set(), {}
        self.complete = True

    def skip(self, rel, reason):
        if not hidden(rel):
            self.skipped.setdefault(rel, reason)


def hidden(rel):
    return any(part.startswith(".") for part in rel.split("/"))


def kind_of(rel):
    return NOTES.get(posixpath.splitext(rel)[1].lower())


def read(path):
    with os.fdopen(os.open(path, os.O_RDONLY | NOFOLLOW), "rb") as handle:
        return handle.read()


def digest(path):
    sha = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | NOFOLLOW), "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            sha.update(chunk)
    return sha.digest()


def decode(data):
    for codec in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(codec)
        except UnicodeDecodeError:
            pass
    return None


def locate(option=None, environ=None, root=ROOT):
    """Return (real root, via, guide). An explicit or configured root never falls back."""
    environ = os.environ if environ is None else environ
    try:
        spec = json.loads((root / "catalog.json").read_text(encoding="utf-8"))["knowledge_bases"]["life-library"]
        name, default, guide = spec["env"], spec["default_path"], spec["guide"]
    except (OSError, ValueError, KeyError, TypeError):
        raise LibraryError("无法从 catalog.json 读取 life-library 配置") from None
    if os.path.isabs(default) or not guide or "/" in guide or guide in (".", ".."):
        raise LibraryError("catalog.json 的 life-library 须用相对的默认路径，导航须是库根目录下的文件")
    if option is not None:
        via, label, raw = "option", "--library", option
    elif environ.get(name):
        via, label, raw = "env", "环境变量 " + name, environ[name]
    else:
        via, label, raw = "default", "默认入口 " + default, str(root / default)
    if not os.path.isabs(raw):
        raise LibraryError(label + " 须为绝对路径，未回退到其他库")
    try:
        real = Path(raw).resolve(strict=True)
        usable = real.is_dir() and os.access(real, os.R_OK | os.X_OK)
    except (OSError, RuntimeError):
        usable = False
    if not usable:
        raise LibraryError(label + " 指向的目录不存在或无法访问，未回退到其他库")
    try:
        if not stat.S_ISREG(os.lstat(real / guide).st_mode):
            raise OSError
        read(real / guide)
    except OSError:
        raise LibraryError(f"库根目录没有可读的导航 {guide}（不跟随软链接）。确认库根目录后再试，未回退到其他库") from None
    return str(real), via, guide


def scan(root):
    """Inventory regular files and folders. Symlinks are recorded and never followed."""
    inv, stack = Inventory(), [("", root)]
    while stack:
        base, folder = stack.pop()
        try:
            with os.scandir(folder) as found:
                entries = sorted(found, key=lambda entry: entry.name)
        except OSError:
            if not base:
                raise LibraryError("无法扫描知识库根目录，请检查目录和读取权限") from None
            inv.skip(base, "unreadable")
            continue
        for entry in entries:
            name = unicodedata.normalize("NFC", entry.name)
            rel = f"{base}/{name}" if base else name
            if name.startswith("."):
                continue
            try:
                if entry.is_symlink():
                    inv.links.add(rel)
                    inv.skip(rel, "symlink")
                elif entry.is_dir(follow_symlinks=False):
                    inv.dirs.add(rel)
                    stack.append((rel, entry.path))
                elif entry.is_file(follow_symlinks=False):
                    if len(inv.files) >= MAX_FILES:
                        inv.complete = False
                        stack.clear()
                        break
                    inv.files[rel] = (entry.path, entry.stat(follow_symlinks=False).st_size)
            except OSError:
                inv.skip(rel, "unreadable")
    inv.folded = {rel.casefold(): rel for rel in (*inv.files, *inv.dirs) if rel}
    return inv


def is_document(rel, guide):
    """Navigation and agent instructions are not evidence for a personal question."""
    return bool(kind_of(rel) and not hidden(rel) and rel != guide and
                posixpath.basename(rel).casefold() not in {"agents.md", "claude.md"})


def read_note(inv, rel):
    path, size = inv.files[rel]
    if size > MAX_NOTE_BYTES:
        inv.skip(rel, "too_large")
        return None
    try:
        text = decode(read(path))
    except OSError:
        inv.skip(rel, "unreadable")
        return None
    if text is None or "\0" in text:
        inv.skip(rel, "undecodable")
        return None
    return text


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def scalar(value):
    """Read the documented string subset only. Never evaluate YAML objects or aliases."""
    value = value.strip()
    if value.startswith('"'):
        value = json.loads(value)
    elif value.startswith("'"):
        if len(value) < 2 or not value.endswith("'"):
            raise ValueError
        value = value[1:-1].replace("''", "'")
    elif value.startswith(("!", "&", "*", "{", "[")):
        raise ValueError
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value.strip()


def parse_tags(value, block):
    if not value:
        if not all(line.lstrip().startswith("- ") for line in block):
            raise ValueError
        return [scalar(line.lstrip()[2:]) for line in block]
    if value.startswith("[") and value.endswith("]"):
        try:
            tags = json.loads(value)
        except json.JSONDecodeError:
            tags = [scalar(s) for s in value[1:-1].split(",")]
        if not all(isinstance(tag, str) and tag.strip() for tag in tags):
            raise ValueError
        return [tag.strip() for tag in tags]
    return [scalar(value)]


def frontmatter(lines):
    """Return supported fields, number of leading lines and non-fatal diagnostic codes."""
    if not lines or lines[0].rstrip() != "---":
        return {}, 0, []
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() in ("---", "...")), None)
    # A pair of thematic breaks at the top of an older note may surround prose.
    if not any(re.match(r"^[\w-]+:(?:\s|$)", line) for line in lines[1:end]):
        return {}, 0, []
    if end is None:
        return {}, 0, ["unclosed_frontmatter"]
    fields, issues, i = {}, [], 1
    while i < end:
        key, sep, raw = lines[i].partition(":")
        i += 1
        if key not in {"tags", "title", "summary", "updated"} or not sep:
            continue
        value, start = raw.strip(), i
        while i < end and (lines[i].startswith((" ", "\t")) or
                           (key == "tags" and lines[i].startswith("- "))):
            i += 1
        block = [s for s in lines[start:i] if s.strip()]
        if key in fields:
            issues.append("duplicate_" + key + "_field")
            continue
        try:
            if key == "tags":
                fields[key] = parse_tags(value, block)
            elif key == "summary" and value in (">", "|", ">-", "|-"):
                fields[key] = scalar(" ".join(s.strip() for s in block))
            elif key == "updated":
                fields[key] = date.fromisoformat(scalar(value)).isoformat()
            else:
                fields[key] = scalar(value)
        except (ValueError, RecursionError):
            issues.append("invalid_" + key)
    return fields, end + 1, issues


def markdown_headings(lines, offset):
    fence = None
    for number, line in enumerate(lines[offset:], offset + 1):
        mark = FENCE.match(line)
        if fence:
            if (mark and mark.group(1)[0] == fence[0] and len(mark.group(1)) >= len(fence)
                    and not line[mark.end():].strip()):
                fence = None
        elif mark:
            fence = mark.group(1)
        else:
            match = re.match(r" {0,3}(#{1,6})[ \t]+(.+)", line)
            if match:
                title = re.sub(r"\s+#+\s*$", "", match.group(2)).strip()
                # A section label is useful in the directory, a URL with query parameters is not.
                title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
                yield len(match.group(1)), {"line": number, "title": title}


def csv_rows(text):
    """Physical line spans, including quoted fields that contain line breaks."""
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    last = 0
    for cells in reader:
        first, last = last + 1, reader.line_num
        if any(cell.strip() for cell in cells):
            yield first, last, cells


def csv_records(text):
    """Expose row titles and tags only for explicit column names, never infer a schema from data."""
    rows = csv_rows(text)
    first, _, header = next(rows, (0, 0, []))
    if not first:
        return
    yield first, header, "", []
    labels = [normalize(cell) for cell in header]
    tag_col = next((i for i, label in enumerate(labels) if label in ("标签", "tags")), None)
    title_cols = [i for i, label in enumerate(labels) if label in ("问题", "标题", "题目", "title")]
    for no, _, cells in rows:
        tags = []
        if tag_col is not None and tag_col < len(cells):
            tags = [s.strip() for s in re.split(r"[,，、;；]", cells[tag_col]) if s.strip()]
        yield no, cells, " ".join(cells[i] for i in title_cols if i < len(cells)), tags


def describe(rel, text):
    """Build just the directory entry, plus metadata warnings and physical header length."""
    title = Path(rel).stem
    item = {"path": rel, "kind": kind_of(rel), "title": title}
    if item["kind"] == "csv":
        tags = {}
        for _, _, _, row_tags in csv_records(text):
            for tag in row_tags:
                tags.setdefault(normalize(tag), tag)
        item["tags"] = list(tags.values())
        return item, [], 0
    lines = text.splitlines()
    meta, offset, issues = frontmatter(lines)
    sections = []
    h1 = None
    for level, heading in markdown_headings(lines, offset):
        if level == 1 and h1 is None:
            h1 = heading["title"]
        else:
            sections.append(heading)
    tags = {}
    for tag in meta.get("tags", []):
        key = normalize(tag)
        if key in tags:
            if "duplicate_tag" not in issues:
                issues.append("duplicate_tag")
        else:
            tags[key] = tag
    for field in ("tags", "summary"):
        if not meta.get(field):
            issues.append("missing_" + field)
    item.update(title=meta.get("title") or h1 or title, tags=list(tags.values()),
                summary=meta.get("summary", ""), sections=sections)
    if "updated" in meta:
        item["updated"] = meta["updated"]
    return item, issues, offset


def documents(inv, guide):
    """Yield fresh directory entries and text, one document at a time."""
    for rel in sorted(inv.files):
        if not is_document(rel, guide):
            continue
        text = read_note(inv, rel)
        if text is None:
            continue
        try:
            item, issues, offset = describe(rel, text)
        except csv.Error:
            inv.skip(rel, "invalid_csv")
            continue
        yield item, issues, offset, text


def directory(items):
    return {"schema": SCHEMA, "documents": items}


def index_status(root, items):
    """Compare the generated fields only. Never use snapshot paths to open notes."""
    path = Path(root) / INDEX_NAME
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_INDEX_BYTES:
        return "unsafe"
    try:
        saved = json.loads(read(path).decode("utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return "unreadable"
    if (not isinstance(saved, dict) or saved.get("schema") != SCHEMA
            or not isinstance(saved.get("documents"), list)):
        return "foreign"
    return "current" if saved == directory(items) else "stale"


def missing(inv):
    gaps = [{"path": rel, "reason": reason} for rel, reason in sorted(inv.skipped.items())]
    if not inv.complete:
        gaps.append({"reason": "file_limit"})
    return gaps
