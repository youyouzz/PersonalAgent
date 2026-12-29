"""Read-only local activity for registered projects. No snapshots or history store."""
from datetime import datetime, timezone
import os
from pathlib import Path
import stat
import subprocess


def location(path):
    # lstat each component, including the parents of the registered root.
    try:
        p = Path(path.anchor)
        for part in path.parts[1:]:
            p = p / part
            mode = p.lstat().st_mode
            if stat.S_ISLNK(mode):
                return "symlink"
        if stat.S_ISDIR(mode):
            return "directory"
        return "file" if stat.S_ISREG(mode) else "unsupported"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except OSError:
        return "unavailable"


def project_entries(project):
    """Registered paths in display order, including sources absent from the map."""
    return dict.fromkeys([*project.get("paths", {}), *project.get("sources", [])])


def change_counts(status):
    """Parse NUL-delimited porcelain v1 with rename detection disabled."""
    counts = dict(staged=0, unstaged=0, untracked=0, conflicts=0)
    for record in status.split(b"\0"):
        if not record:
            continue
        xy = record[:2]
        if xy == b"??":
            counts["untracked"] += 1
        elif b"U" in xy or xy in (b"AA", b"DD"):
            counts["conflicts"] += 1
        else:
            counts["staged"] += xy[:1] != b" "
            counts["unstaged"] += xy[1:] != b" "
    return counts


def git_history(git, exclude):
    base = "HEAD"
    try:
        log = git("log", "-5", "--no-show-signature", "--no-notes",
                  "--format=%h%x00%cI%x00%s", "-z", "HEAD", "--", *exclude)
    except subprocess.CalledProcessError:
        # An unborn branch has no ref. A broken ref is not an empty repo.
        ref = git("symbolic-ref", "HEAD").strip()
        if git("show-ref", "--verify", "--quiet", ref, optional=True) is not None:
            raise
        log, base = b"", "--cached"
    fields = log.decode("utf-8", "replace").split("\0")
    commits = [
        {"hash": h, "date": date, "subject": "".join(c for c in title if c.isprintable())[:160]}
        for h, date, title in zip(fields[::3], fields[1::3], fields[2::3])
    ]
    return commits, base


def git_activity(root, nested, missing):
    # Pin the checkout. Never discover a parent repo, refresh its index, fetch
    # objects, run a file monitor or inherit a caller's Git directory.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(LC_ALL="C", GIT_DIR=".git", GIT_WORK_TREE=".", GIT_OPTIONAL_LOCKS="0",
               GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    isolated = dict(env, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    cmd = ["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
           "-c", "core.untrackedCache=false"]
    exclude = [":(top,exclude,literal)" + str(p) for p in nested]

    def git(*args, data=b"", optional=False, config=isolated):
        proc = subprocess.run([*cmd, *args], cwd=root, env=config, input=data,
                              capture_output=True, timeout=5)
        if optional and proc.returncode == 1:
            return None
        proc.check_returncode()
        if proc.stderr:
            missing.add("git_warning")
        return proc.stdout

    result = {}
    step = "git_worktree"
    try:
        # Verify the reverse association for linked worktrees and submodules.
        if (root / ".git").is_file():
            worktrees = git("worktree", "list", "--porcelain", "-z").split(b"\0")
            if b"worktree " + os.fsencode(root) not in worktrees:
                gitdir = os.fsdecode(git("rev-parse", "--absolute-git-dir").rstrip(b"\n"))
                target = os.fsdecode(git("config", "--local", "--path", "--get", "core.worktree").rstrip(b"\n"))
                if os.path.abspath(os.path.join(gitdir, target)) != str(root):
                    missing.add(step)
                    return result

        step = "git_log"
        result["commits"], base = git_history(git, exclude)

        step = "git_status"
        # Keep the user's ignore and attribute paths without enabling global helpers.
        paths = git("config", "-z", "--path", "--get-regexp", r"^core\.(excludesfile|attributesfile)$",
                    optional=True, config=env)
        for pair in (paths or b"").split(b"\0"):
            if pair:
                cmd.extend(["-c", os.fsdecode(pair).replace("\n", "=", 1)])
        # Status can run local filters. Ignoring a global filter (e.g. LFS) can
        # also make unchanged files appear dirty. Report the gap in either case.
        keys = git("config", "--name-only", "--list", "-z").split(b"\0")
        files = git("ls-files", "-z", "--", *exclude)
        attrs = git("check-attr", "-z", "--stdin", "filter", data=files).split(b"\0")
        if (any(k.startswith(b"filter.") and k.endswith((b".clean", b".process")) for k in keys)
                or any(v not in (b"unspecified", b"unset") for v in attrs[2::3])):
            missing.add("git_filters")
            return result
        status = git("status", "--porcelain=v1", "-z", "--no-renames", "--ignore-submodules=all",
                     "--untracked-files=normal", "--", *exclude)
        counts = change_counts(status)
        result["changes"] = counts
        if counts["staged"] or counts["unstaged"]:
            step = "git_diff"
            result["diff_stat"] = git("diff", "--shortstat", "--no-ext-diff", "--no-textconv",
                                      "--ignore-submodules=all", "--no-renames", base,
                                      "--", *exclude).decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        missing.add(step)
    return result


SKIP = {"node_modules", "__pycache__", "venv", "build", "dist", "target"}


def folder_activity(root, project, nested, missing):
    # Only report the registered area, never an individual discovered filename.
    areas = set(map(Path, project_entries(project))) or {Path(".")}
    recent = []
    budget = 2000
    checked = []

    def skip(name):
        return name.startswith(".") or name in SKIP

    def children(path):
        nonlocal budget
        with os.scandir(path) as entries:
            for entry in entries:
                if not budget:
                    missing.add("entry_limit")
                    break
                budget -= 1
                if not skip(entry.name) and not entry.is_symlink():
                    child = Path(entry.path)
                    if child.relative_to(root) not in excluded:
                        yield child

    excluded = areas | nested
    for area in sorted(areas):
        if any(skip(part) for part in area.parts):
            missing.add("skipped_area")
            continue
        if any(area.is_relative_to(p) for p in nested):
            continue
        start = root / area
        kind = location(start)
        if kind not in ("directory", "file"):
            missing.add(kind)
            continue
        if any(location(root / p / ".git") != "missing" for p in area.parents if p.parts):
            missing.add("nested_repo")
            continue
        latest = None
        stack = [start]
        while stack:
            path = stack.pop()
            try:
                info = path.lstat()
                if stat.S_ISREG(info.st_mode):
                    latest = max(latest, info.st_mtime) if latest is not None else info.st_mtime
                    continue
                if not stat.S_ISDIR(info.st_mode):
                    continue
                if location(path / ".git") != "missing":
                    missing.add("nested_repo")
                    continue
                if not budget:
                    missing.add("entry_limit")
                    continue
                stack.extend(children(path))
                if path == start:
                    checked.append(str(area))
            except OSError:
                missing.add("unavailable")
        if latest is not None:
            try:
                modified = datetime.fromtimestamp(latest, timezone.utc).isoformat()
            except (OverflowError, OSError, ValueError):
                missing.add("invalid_time")
                continue
            recent.append({"path": str(area), "modified": modified})
            if kind == "file":
                checked.append(str(area))
    if not checked:
        missing.add("no_area")
    return {"areas": checked, "recent": sorted(recent, key=lambda row: row["modified"], reverse=True)[:5]}


def inspect_project(project, roots):
    root = Path(project["root"])
    nested = {p.relative_to(root) for p in roots if root in p.parents}
    result = {"id": project["id"], "name": project["name"]}
    missing = set()
    kind = location(root)
    if kind != "directory":
        return dict(result, coverage="blocked", missing=["root_" + kind])

    marker = location(root / ".git")
    if marker in ("file", "directory"):
        result.update(kind="git", **git_activity(root, nested, missing))
        checked = "commits" in result
    elif marker == "missing":
        if any(p in roots and location(p / ".git") != "missing" for p in root.parents):
            missing.add("parent_git")
        result.update(kind="folder", **folder_activity(root, project, nested, missing))
        checked = bool(result["areas"])
    else:
        return dict(result, coverage="blocked", missing=["git_" + marker])
    coverage = "partial" if missing else "complete"
    return dict(result, coverage=coverage if checked else "blocked", missing=sorted(missing))
