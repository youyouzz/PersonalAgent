"""Read-only health check for the life library. Prints JSON with library-relative paths only."""

import argparse
from collections import defaultdict
import csv
from datetime import date, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import stat
import unicodedata
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[3]
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
NOTES = {".md": "markdown", ".markdown": "markdown", ".csv": "csv"}
INDEXES = ("readme.md", "index.md")
SKIP_DIRS = {".git", ".hg", ".svn"}
MAX_FILES, MAX_NOTE_BYTES, MIN_BLOCK = 20000, 5 << 20, 30

FENCE = re.compile(r"\s*(?:>\s*)*(`{3,}|~{3,})")
ESCAPED = re.compile(r"\\[\\`*_{}\[\]()#+\-.!|<>]")
CODE = re.compile(r"(`+).+?\1")
LINK = re.compile(r"!?\[((?:[^\[\]\n]|\[[^\[\]\n]*\])*)\]\(((?:[^()\n]|\([^()\n]*\))*)\)")
DEST = re.compile(r"\]\((?:[^()\n]|\([^()\n]*\))*\)")
REFDEF = re.compile(r"\s{0,3}\[(?!\^)[^\]\n]+\]:\s*(<[^>\n]*>|\S+)")
HTML = re.compile(r"<(?:a|img)\b[^>]*?\s(?:href|src)\s*=\s*([\"'])(.*?)\1", re.I)
URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://\S+")
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
TITLE = re.compile(r"\s+(?:\"[^\"]*\"|'[^']*'|\([^()]*\))\s*$")
HEADING = re.compile(r"\s{0,3}#{1,6}\s")
ITEM = re.compile(r"\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s")
MARKER = re.compile(r"\s*(?:>\s*)*(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+|#{1,6}\s+)?")
RULE = re.compile(r"[\s|:-]*-{3,}[\s|:-]*")
SPACE = re.compile(r"\s+")
DATE = re.compile(
    r"(?<![0-9A-Za-z_./-])((?:19[7-9]|20[0-9])[0-9])"
    r"(?:([-/])([0-9]{1,2})(?:\2([0-9]{1,2}))?|\.([0-9]{1,2})\.([0-9]{1,2})"
    r"|\s*年\s*([0-9]{1,2})\s*月(?:\s*([0-9]{1,2})\s*[日号]?)?)(?![-/.]?[0-9])")
CLAUSE = re.compile(r"[，,；;。|()（）【】\[\]]")
KINDS = (("published", ("发布", "发表", "首发", "出版", "刊发", "修订", "发帖", "编辑于", "原文",
                        "published", "posted")),
         ("recorded", ("记录", "记于", "读取", "观察", "查看", "核实", "复核", "访问于", "访问日期",
                       "收藏于", "摘录", "整理于", "accessed", "retrieved", "recorded", "checked", "as of",
                       "created")))
NEXT = "以上只是线索。先读 README.md 和相关笔记再判断，修复先给预览，用户明确授权后按 collect 局部修改。"


class LibraryError(Exception):
    """The library root cannot be used. Messages never contain the path."""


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
            inv.skip(base or ".", "unreadable")
            continue
        for entry in entries:
            name = unicodedata.normalize("NFC", entry.name)
            rel = f"{base}/{name}" if base else name
            try:
                if entry.is_symlink():
                    inv.links.add(rel)
                    inv.skip(rel, "symlink")
                elif entry.is_dir(follow_symlinks=False):
                    if name not in SKIP_DIRS:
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


def nearest_kind(before, after):
    best = None
    for kind, words in KINDS:
        for word in words:
            i, j = before.rfind(word), after.find(word)
            for gap in (len(before) - i - len(word) if i >= 0 else None, j if j >= 0 else None):
                if gap is not None and (best is None or (gap, kind) < best):
                    best = (gap, kind)
    return best and best[1]


def dates_in(text, hint="", heading=False):
    """Dates with their kind: the column name first, then the nearest keyword in the same clause."""
    found = []
    for match in DATE.finditer(text):
        month, day = next((match.group(a), match.group(b)) for a, b in ((3, 4), (5, 6), (7, 8)) if match.group(a))
        try:
            start = date(int(match.group(1)), int(month), int(day or 1))
        except ValueError:
            continue
        if day:
            end, label = start, start.isoformat()
        else:
            end = date(start.year + start.month // 12, start.month % 12 + 1, 1) - timedelta(days=1)
            label = start.strftime("%Y-%m")
        left = max((sep.end() for sep in CLAUSE.finditer(text, 0, match.start())), default=0)
        right = CLAUSE.search(text, match.end())
        after = text[match.end():right.start() if right else len(text)]
        kind = (nearest_kind(hint.lower(), "") or nearest_kind(text[left:match.start()].lower(), after.lower())
                or ("heading" if heading else "other"))
        found.append((start, end, label, kind))
    return found


def read_markdown(text):
    """Links, duplicate-candidate blocks and dates, skipping fenced and inline code."""
    links, blocks, dates, para = [], [], [], []
    fence, first = None, 0

    def flush():
        key = "".join(para)
        if len(key) >= MIN_BLOCK:
            blocks.append((first, key))
        para.clear()

    for no, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        mark = FENCE.match(line)
        if fence:
            if (mark and mark.group(1)[0] == fence[0] and len(mark.group(1)) >= len(fence)
                    and not line[mark.end():].strip()):
                fence = None
            continue
        if mark:
            flush()
            fence = mark.group(1)
            continue
        if RULE.fullmatch(line):  # table header rule, setext underline or front matter fence
            para.clear()
            continue
        if not line.strip():
            flush()
            continue
        clean = CODE.sub(" ", ESCAPED.sub(" ", line))
        ref = REFDEF.match(clean)
        targets = [inner.group(2) for outer in LINK.finditer(clean)
                   for inner in (*LINK.finditer(outer.group(1)), outer)]
        targets += [m.group(2) for m in HTML.finditer(clean)]
        links += [(no, raw) for raw in targets + ([ref.group(1)] if ref else [])]
        heading = HEADING.match(line)
        if not ref:
            prose = URL.sub(" ", HTML.sub(" ", DEST.sub("]", clean)))
            dates += [(no, *found) for found in dates_in(prose, heading=bool(heading))]
        if heading or ITEM.match(line) or line.lstrip().startswith("|"):
            flush()
        if not para:
            first = no
        para.append(SPACE.sub("", MARKER.sub("", line, count=1)))
        if heading:
            flush()
    flush()
    return links, blocks, dates


def read_csv(text):
    """Data rows as duplicate candidates, dates classified by column name. The first row is the header."""
    blocks, dates, header, last = [], [], None, 0
    reader = csv.reader(io.StringIO(text))
    for row in reader:
        first, last = last + 1, reader.line_num
        cells = [cell.strip() for cell in row]
        if not any(cells):
            continue
        if header is None:
            header = cells
            continue
        blocks.append((first, "\x1f".join(cells)))
        for col, cell in enumerate(cells):
            hint = header[col] if col < len(header) else ""
            dates += [(first, *found) for found in dates_in(URL.sub(" ", cell), hint=hint)]
    return blocks, dates


def resolve(source, path, inv):
    rel = posixpath.normpath(posixpath.join(posixpath.dirname(source), unicodedata.normalize("NFC", path)))
    rel = "" if rel == "." else rel
    if rel == ".." or rel.startswith(("../", "/")):
        return "outside", None, None
    parts = rel.split("/") if rel else []
    if any("/".join(parts[:n]) in inv.links for n in range(1, len(parts) + 1)):
        return "symlink", rel, None
    if rel in inv.files or rel in inv.dirs:
        return "ok", rel, rel
    actual = inv.folded.get(rel.casefold())
    return ("case", rel, actual) if actual else ("missing", rel, None)


def check(source, raw, inv):
    """None for anchors and empty targets, ("external",) for URLs, else (status, written, actual)."""
    raw = raw.strip()
    if raw.startswith("<"):
        dest = raw[1:raw.find(">")] if ">" in raw else raw[1:]
    else:
        dest = TITLE.sub("", raw)
    dest = dest.strip()
    if not dest or dest.startswith("#"):
        return None
    if dest.startswith("//") or SCHEME.match(dest):
        return ("external",)
    path = dest.split("#", 1)[0].split("?", 1)[0]
    if not path:
        return None
    if path.startswith(("/", "~", "\\")):
        return "outside", None, None
    results = [resolve(source, variant, inv) for variant in dict.fromkeys((unquote(path), path))]
    return next((result for result in results if result[0] in ("ok", "case")), results[0])


def duplicate_files(inv, visible):
    by_size = defaultdict(list)
    for rel in visible:
        if inv.files[rel][1]:
            by_size[inv.files[rel][1]].append(rel)
    groups = []
    for size, rels in by_size.items():
        if len(rels) < 2:
            continue
        by_hash = defaultdict(list)
        for rel in rels:
            try:
                by_hash[digest(inv.files[rel][0])].append(rel)
            except OSError:
                inv.skip(rel, "unreadable")
        groups += [{"bytes": size, "files": sorted(same)} for same in by_hash.values() if len(same) > 1]
    return sorted(groups, key=lambda group: (-len(group["files"]), group["files"]))


def duplicate_blocks(blocks):
    places = defaultdict(list)
    for rel, no, key in blocks:
        places[key].append((rel, no))
    groups = {}
    for where in places.values():
        if len(where) > 1:
            files = tuple(sorted({rel for rel, _ in where}))
            group = groups.setdefault(files, {"blocks": 0, "lines": defaultdict(list)})
            group["blocks"] += 1
            for rel, no in where:
                group["lines"][rel].append(no)
    found = [{"blocks": group["blocks"], "lines": {rel: sorted(group["lines"][rel]) for rel in files}}
             for files, group in groups.items()]
    return sorted(found, key=lambda group: (-group["blocks"], list(group["lines"])))


def unlisted(notes, guide, targets, inv):
    """Notes not reachable from the guide. A linked folder without its own index covers its whole tree."""
    indexes = defaultdict(list)
    for rel in inv.files:
        parent, name = posixpath.split(rel)
        if name.casefold() in INDEXES and not hidden(rel):
            indexes[parent].append(rel)
    reached, queue = {guide}, [guide]
    while queue:
        for target in targets.get(queue.pop(), ()):
            if target in inv.dirs:
                inside = indexes.get(target) or [rel for rel in notes if not target or rel.startswith(target + "/")]
            else:
                inside = [target]
            for rel in inside:
                if rel not in reached:
                    reached.add(rel)
                    queue.append(rel)
    return [rel for rel in notes if rel not in reached]


def date_clues(dated, today, stale_days):
    cutoff, stale, future, undated = today - timedelta(days=stale_days), [], [], 0
    for rel, found in dated.items():
        if not found:
            undated += 1
            continue
        latest = {}
        for no, start, end, label, kind in found:
            if start > today:  # only an explicit record date cannot lie ahead; plans and launches can
                if kind == "recorded":
                    future.append({"file": rel, "line": no, "date": label})
                continue
            kind = "recorded" if kind == "heading" else kind
            day = min(end, today)
            if kind not in latest or day > latest[kind][0]:
                latest[kind] = (day, label)
        if not latest:
            continue
        day, label = max(latest.values())
        if day < cutoff:
            entry = {"file": rel, "latest": label, "age_days": (today - day).days}
            entry.update({kind: latest[kind][1] if kind in latest else None
                          for kind in ("recorded", "published", "other")})
            stale.append(entry)
    stale.sort(key=lambda entry: (-entry["age_days"], entry["file"]))
    future.sort(key=lambda entry: (entry["file"], entry["line"]))
    return stale, future, undated


def audit(root, via, guide, today, stale_days, limit):
    inv = scan(root)
    visible = sorted(rel for rel in inv.files if not hidden(rel))
    notes = [rel for rel in visible if kind_of(rel)]
    same_files = duplicate_files(inv, visible)
    copies = {rel for group in same_files for rel in group["files"][1:]}
    broken, targets, blocks, dated = [], defaultdict(list), [], {}
    links = external = 0
    for rel in notes:
        path, size = inv.files[rel]
        if size > MAX_NOTE_BYTES:
            inv.skip(rel, "too_large")
            continue
        try:
            text = decode(read(path))
            if text is None:
                inv.skip(rel, "undecodable")
                continue
            if kind_of(rel) == "csv":
                found_links, (found_blocks, found_dates) = [], read_csv(text)
            else:
                found_links, found_blocks, found_dates = read_markdown(text)
        except (OSError, csv.Error):
            inv.skip(rel, "unreadable")
            continue
        for no, raw in found_links:
            result = check(rel, raw, inv)
            if result is None:
                continue
            if result[0] == "external":
                external += 1
                continue
            links += 1
            status, written, actual = result
            if actual is not None:
                targets[rel].append(actual)
            if status != "ok":
                item = {"file": rel, "line": no, "reason": status}
                if written is not None:
                    item["target"] = written
                if status == "case":
                    item["actual"] = actual
                broken.append(item)
        if rel not in copies:
            blocks += [(rel, no, key) for no, key in found_blocks]
        dated[rel] = found_dates
    stale, future, undated = date_clues(dated, today, stale_days)
    sections = {
        "broken_links": broken,
        "duplicate_files": same_files,
        "duplicate_blocks": duplicate_blocks(blocks),
        "unlisted": unlisted(notes, guide, targets, inv),
        "stale": stale,
        "future_dates": future,
        "skipped": [{"path": rel, "reason": reason} for rel, reason in sorted(inv.skipped.items())],
    }
    counts = {name: len(items) for name, items in sections.items()}
    counts["undated"] = undated
    return {
        "schema": "library-audit/1",
        "library": {"via": via, "guide": guide, "complete": inv.complete},
        "today": today.isoformat(),
        "stale_days": stale_days,
        "scanned": {"files": len(visible), "notes": len(dated), "links": links, "external_links": external},
        "counts": counts,
        **{name: items[:limit] for name, items in sections.items()},
        "next": NEXT,
    }


def day(text):
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("日期格式应为 YYYY-MM-DD") from None


def positive(text):
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError("需要正整数")
    return int(text)


def main(argv=None):
    cli = argparse.ArgumentParser(
        prog="audit.py", allow_abbrev=False,
        description="只读检查 P-LifeLibrary：相对链接断链、重复文件和段落、导航可能漏收的笔记、久未复核或晚于今天的日期。"
                    "输出 JSON，只含库内相对路径、行号、日期和计数，不含正文。",
        epilog="默认按 catalog.json 的 life-library 配置定位：环境变量 PERSONAL_AGENT_LIFE_LIBRARY 设为绝对路径时只用它，"
               "否则用仓库根目录下的 ./P-LifeLibrary（可为软链接）。指定的库不可用时报错，不回退。"
               "不写文件，不跟随库内软链接，不读库外文件，不联网。")
    cli.add_argument("--library", metavar="绝对路径", help="只检查这个库，优先于环境变量和默认入口")
    cli.add_argument("--today", type=day, metavar="YYYY-MM-DD", help="日期判断的基准日，默认今天")
    cli.add_argument("--stale-days", type=positive, default=365, metavar="天数",
                     help="文件里最近的日期早于基准日多少天算久未复核，默认 365")
    cli.add_argument("--max-items", type=positive, default=50, metavar="条数",
                     help="每类结果最多列出的条数，默认 50，总数见 counts")
    args = cli.parse_args(argv)
    try:
        root, via, guide = locate(args.library)
        report = audit(root, via, guide, args.today or date.today(), args.stale_days, args.max_items)
    except LibraryError as error:
        cli.error(str(error))
    except OSError as error:
        cli.exit(1, f"audit.py: 读取中断：{error.strerror or type(error).__name__}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
