"""Local JSONL task store. Python 3.9+ stdlib on macOS and Linux.

Default path: ~/.local/share/personal-agent/<profile>/<skill>/<task>.jsonl
PERSONAL_AGENT_HOME may point to another absolute directory. Each line is one
event with a schema supplied by its skill and a string type.

    s = Store(task, skill=skill_id, schema=event_schema, profile="default")
    s.path          pathlib.Path of the task file; nothing is created
    s.read()        -> list[dict]; [] when missing; never creates anything
    s.update(fn)    -> list[dict]; takes a non-blocking per-task lock, fn(current) returns the
                       full replacement list, [] deletes the file, otherwise a fsynced
                       same-directory temp file atomically replaces it
    s.delete()      removes the task file under the lock even when its contents are corrupt

Bad names, events or file contents raise ValueError; filesystem problems, symlinks and paths
not owned by the current user raise OSError; a task already being written raises
BlockingIOError (an OSError). Messages never quote event contents. The root itself is trusted
as given; the profile and skill directories, task, lock and temp files below it are opened
without following symlinks and kept private (0700 / 0600). Temporary files use a hash of the task name and are cleaned up on the next locked write.
"""

import errno
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
from pathlib import Path

_CHARS = "0-9a-z_\u3400-\u4dbf\u4e00-\u9fff"
_NAME = re.compile(f"[{_CHARS}][{_CHARS}-]{{0,63}}")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_BAD = object()


def _segment(value, label):
    # Lowercase only: macOS volumes are usually case-insensitive, and "A" and "a" must not share a task.
    if not (isinstance(value, str) and _NAME.fullmatch(value)):
        raise ValueError(f"{label}只能用小写英文、数字、中文、下划线和横线，不能以横线开头，最多 64 字")
    return value


def _root(home):
    home = home or os.environ.get("PERSONAL_AGENT_HOME")
    if not home:
        return Path.home() / ".local" / "share" / "personal-agent"
    root = Path(home)
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("工作区根目录必须是不含 .. 的绝对路径")
    return root


def _owned(fd, kind):
    st = os.fstat(fd)
    if not kind(st.st_mode) or st.st_uid != os.geteuid():
        raise OSError(errno.EPERM, "拒绝使用类型不符或不属于当前用户的数据路径")
    return st


def _makedirs(path):
    missing = []
    while not os.path.lexists(path):
        missing.append(path)
        path = path.parent
    for item in reversed(missing):
        try:
            os.mkdir(item, 0o700)
        except FileExistsError:
            pass


def _sync(fd):
    """Flush to stable storage; macOS needs F_FULLFSYNC for more than its weak fsync."""
    if hasattr(fcntl, "F_FULLFSYNC"):
        try:
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except OSError:
            pass
    os.fsync(fd)


def _sync_dir(fd):
    # Best effort: the data is already durable and the rename done, so a caller retry would only duplicate it.
    try:
        _sync(fd)
    except OSError:
        pass


def _is_event(value, schema):
    return (isinstance(value, dict) and isinstance(value.get("schema"), str)
            and value["schema"] == schema and isinstance(value.get("type"), str))


def _reject_constant(name):
    raise ValueError(name)


def _loads(line):
    try:
        return json.loads(line, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return _BAD


def _dumps(event):
    try:
        text = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return (text + "\n").encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        return None


# Errors are raised outside except blocks so no exception context keeps the file contents alive.
def _parse(data, schema):
    if not data:
        raise ValueError("任务文件为空，可能已损坏")
    if not data.endswith(b"\n"):
        raise ValueError("任务文件末行不完整，可能已损坏")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is None:
        raise ValueError("任务文件不是有效的 UTF-8，可能已损坏")
    events = []
    for number, line in enumerate(text[:-1].split("\n"), 1):
        event = _loads(line)
        if not _is_event(event, schema):
            raise ValueError(f"任务文件第 {number} 行不是有效的 {schema} 事件")
        events.append(event)
    return events


def _encode(events, schema):
    if not isinstance(events, list):
        raise ValueError("transform 必须返回 list[dict]")
    lines = []
    for number, event in enumerate(events, 1):
        if not _is_event(event, schema):
            raise ValueError(f"第 {number} 个事件缺少 schema={schema} 或字符串 type")
        line = _dumps(event)
        if line is None:
            raise ValueError(f"第 {number} 个事件无法保存为标准 JSON")
        lines.append(line)
    data = b"".join(lines)
    final = _parse(data, schema) if data else []
    if final != events:
        raise ValueError("事件保存为 JSON 后会改变，例如含非字符串键或元组")
    return data, final


def _replace(dfd, filename, key, data):
    temp = f".{key}.{secrets.token_hex(8)}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FILE, 0o600, dir_fd=dfd)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            _sync(file.fileno())
        os.replace(temp, filename, src_dir_fd=dfd, dst_dir_fd=dfd)
    except BaseException:
        try:
            os.unlink(temp, dir_fd=dfd)
        except OSError:
            pass
        raise
    _sync_dir(dfd)


def write_private_json(directory, filename, produce, *, max_bytes):
    """Serialize production and atomic replacement in a dedicated, private local directory."""
    if not filename or Path(filename).name != filename or filename.startswith("."):
        raise ValueError("摘要文件名无效")
    directory.mkdir(mode=0o700, exist_ok=True)
    dfd = os.open(directory, _DIR)
    try:
        if _owned(dfd, stat.S_ISDIR).st_mode & 0o077:
            raise ValueError("摘要目录权限应为 0700")
        # Lock before reading the source, so a slower earlier export cannot overwrite a later one.
        fcntl.flock(dfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            st = os.stat(filename, dir_fd=dfd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or
                    st.st_uid != os.geteuid() or st.st_mode & 0o077):
                raise ValueError("已有摘要须为本人独占的普通文件")
        # The directory lock covers every export here. Sweep only interrupted writes
        # with our exact name, mode, ownership and link count. Never follow links.
        for name in os.listdir(dfd):
            if not re.fullmatch(r"\.snapshot\.[0-9a-f]{16}\.tmp", name):
                continue
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                if (stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and
                        st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600):
                    os.unlink(name, dir_fd=dfd)
            except FileNotFoundError:
                pass
        snapshot = produce()
        data = _dumps(snapshot)
        if not data or len(data) > max_bytes:
            raise ValueError("摘要过大或格式无效，未替换")
        _replace(dfd, filename, "snapshot", data)
        return snapshot
    finally:
        os.close(dfd)


class Store:
    def __init__(self, task, profile="default", *, skill, schema, root=None):
        self.skill = _segment(skill, "技能名")
        if not isinstance(schema, str) or not schema:
            raise ValueError("事件版本不能为空")
        self.schema = schema
        self.task = _segment(task, "任务名")
        self.profile = _segment(profile, "profile ")
        self._root = _root(root)
        self._filename = self.task + ".jsonl"
        self.path = self._root / self.profile / self.skill / self._filename
        self._key = hashlib.sha256(self.task.encode("utf-8")).hexdigest()[:16]
        self._lockname = f".{self._key}.lock"
        self._temp = re.compile(rf"\.{self._key}\.[0-9a-f]{{16}}\.tmp")

    def read(self):
        dfd = self._open_dir(create=False)
        if dfd is None:
            return []
        try:
            return self._load(dfd)
        finally:
            os.close(dfd)

    def update(self, transform):
        if not callable(transform):
            raise ValueError("transform 必须可调用")
        return self._locked(True, lambda dfd: self._apply(dfd, transform))

    def delete(self):
        self._locked(False, self._remove)

    def _open_dir(self, create):
        """Descriptor of <root>/<profile>/<skill>, or None when missing and create is false."""
        if create:
            _makedirs(self._root)
        try:
            fd = os.open(self._root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except FileNotFoundError:
            if create:
                raise
            return None
        try:
            for name in (self.profile, self.skill):
                if create:
                    try:
                        os.mkdir(name, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                try:
                    child = os.open(name, _DIR, dir_fd=fd)
                except FileNotFoundError:
                    if create:
                        raise
                    return None
                os.close(fd)
                fd = child
                if _owned(fd, stat.S_ISDIR).st_mode & 0o077 and create:
                    os.fchmod(fd, 0o700)
            fd, result = -1, fd
            return result
        finally:
            if fd >= 0:
                os.close(fd)

    def _locked(self, create, action):
        dfd = self._open_dir(create)
        if dfd is None:
            return []
        try:
            lock = self._lock(dfd)
            try:
                self._sweep(dfd)
                return action(dfd)
            finally:
                self._unlock(dfd, lock)
        finally:
            os.close(dfd)

    def _lock(self, dfd):
        # The holder unlinks the lock file before releasing it, so a lock taken on an inode
        # that is no longer at the path is stale and must be retaken. macOS may also fail an
        # O_CREAT open with ENOENT while racing that unlink.
        for _ in range(10):
            try:
                fd = os.open(self._lockname, os.O_RDONLY | os.O_CREAT | _FILE, 0o600, dir_fd=dfd)
            except FileNotFoundError:
                continue
            try:
                _owned(fd, stat.S_ISREG)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise BlockingIOError(errno.EWOULDBLOCK, "该任务正由另一写入者更新，请稍后重试") from None
                held = os.fstat(fd)
                try:
                    now = os.stat(self._lockname, dir_fd=dfd, follow_symlinks=False)
                except FileNotFoundError:
                    now = None
                if now is not None and (now.st_dev, now.st_ino) == (held.st_dev, held.st_ino):
                    fd, locked = -1, fd
                    return locked
            finally:
                if fd >= 0:
                    os.close(fd)
        raise BlockingIOError(errno.EWOULDBLOCK, "该任务正由另一写入者更新，请稍后重试")

    def _unlock(self, dfd, fd):
        # Best effort: a leftover lock file is empty, hash-named and still at its path, so it stays valid.
        try:
            os.unlink(self._lockname, dir_fd=dfd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def _sweep(self, dfd):
        """Remove temp files a crashed writer of this task left behind; the lock is held."""
        for name in os.listdir(dfd):
            if self._temp.fullmatch(name):
                try:
                    os.unlink(name, dir_fd=dfd)
                except FileNotFoundError:
                    pass

    def _load(self, dfd):
        try:
            fd = os.open(self._filename, os.O_RDONLY | _FILE, dir_fd=dfd)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, "rb") as file:
            _owned(file.fileno(), stat.S_ISREG)
            return _parse(file.read(), self.schema)

    def _apply(self, dfd, transform):
        data, events = _encode(transform(self._load(dfd)), self.schema)
        if data:
            self._write(dfd, data)
        else:
            self._remove(dfd)
        return events

    def _write(self, dfd, data):
        _replace(dfd, self._filename, self._key, data)

    def _remove(self, dfd):
        try:
            os.unlink(self._filename, dir_fd=dfd)
        except FileNotFoundError:
            return
        _sync_dir(dfd)
