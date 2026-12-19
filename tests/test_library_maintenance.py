"""Offline checks for the read-only library audit. Every run uses a fictional library in a temporary folder."""

from datetime import date
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/library-maintenance/scripts/audit.py"
ENV = "PERSONAL_AGENT_LIFE_LIBRARY"
TODAY = date(2026, 12, 19)
SHARED = "衣柜里的收纳盒要选能叠放的款式，尺寸提前量好再买，避免浪费空间。"
PRIVATE = ("13800000000", "幸福路 88 号", "abcd1234secret", "/Users/someone", "SECRET-OUTSIDE", "坐垫偏硬", "收纳盒")
CHAIR = """# 椅子

记录日期：2023-04-01
来源：某论坛，发布 2021-06-01

坐垫偏硬。联系电话 13800000000，住址幸福路 88 号。

- [旧笔记](旧椅子.md)
- [外部目录](../外部/secret.md)
- ![图](../附件/图.png)
- <img src="../附件/不存在.png" width="80">
"""
README = """# 生活资料库

记录日期：2026-12-01

- [购物](购物/)
- [收纳](生活/收纳.md "收纳笔记")
- [旅行](<旅行/>)
- [大小写](生活/收纳.MD)
- [外部链接](https://example.com/post?token=abcd1234secret)
- [页内](#生活资料库)
- [病历](/Users/someone/私人/病历.pdf)
- [库外](../outside/secret.md)
- [内链](内链.md)

[备用]: 购物/不存在.md

```text
[代码里的坏链](代码.md) 记录日期 2099-01-01
```

行内代码 `[也不算](行内.md)` 不检查。
"""
LIBRARY = {
    "README.md": README,
    "购物/README.md": "# 购物\n\n- [椅子](椅子.md)\n- [价格](价格.csv)\n",
    "购物/椅子.md": CHAIR,
    "购物/椅子 副本.md": CHAIR,
    "购物/价格.csv": "记录日期,商品,价格\n2026-12-01,椅子,599\n2026-12-02,桌子,899\n2026-12-02,桌子,899\n",
    "生活/收纳.md": f"## 2026-11-30\n\n原文发布于 2019-05-01，读取 2026-11-30。\n\n{SHARED}\n\n[图](../附件/图.png)\n",
    "健康/睡眠.md": f"# 睡眠\n\n观察日期 2062-01-01\n保修至 2028-01-01\n2024年3月 换了枕头。\n\n{SHARED}\n",
    "旅行/日本.md": "# 日本\n\n2026-10-01 记录行程。\n\n## 2027-01 计划\n\n新线路预计 2027 年 3 月发布，活动截至 2027-02-01。\n",
    "附件/图.png": "not really an image",
    ".obsidian/config.json": "{}",
}


def load_audit():
    spec = importlib.util.spec_from_file_location("library_audit", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_library(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def snapshot(folder):
    """Mode, size, mtime and bytes (or link text) of everything below folder, without following symlinks."""
    state = {}
    for base, dirs, files in os.walk(folder):
        for name in dirs + files:
            path = os.path.join(base, name)
            info = os.lstat(path)
            body = os.readlink(path) if os.path.islink(path) else (
                Path(path).read_bytes() if os.path.isfile(path) else None)
            state[os.path.relpath(path, folder)] = (info.st_mode, info.st_size, info.st_mtime_ns, body)
    return state


class LibraryMaintenanceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.lib = write_library(self.tmp / "lib", LIBRARY)
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "secret.md").write_text(f"SECRET-OUTSIDE\n\n{SHARED}\n", encoding="utf-8")
        (self.lib / "内链.md").symlink_to("生活/收纳.md")
        (self.lib / "外部").symlink_to(outside, target_is_directory=True)
        self.env = {**os.environ, "HOME": str(self.tmp), "PYTHONPATH": "", "PYTHONNOUSERSITE": "1",
                    ENV: str(self.lib)}

    def run_audit(self, *args, fail=False):
        # Never let a test reach the default entry, which may point at the real library.
        self.assertTrue(self.env.get(ENV))
        proc = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], cwd=self.tmp, env=self.env,
                              capture_output=True, text=True, timeout=20)
        for path in (str(self.tmp), os.path.realpath(self.tmp)):
            self.assertNotIn(path, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        if fail:
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proc.stdout, "")
            return proc.stderr
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_help_does_not_need_a_library(self):
        self.env[ENV] = str(self.tmp / "missing")
        text = self.run_audit("--help")
        for option in ("--library", "--today", "--stale-days", "--max-items", ENV):
            self.assertIn(option, text)

    def test_reports_clues_without_body_text_or_writes(self):
        before = snapshot(self.tmp)
        out = self.run_audit("--today", TODAY.isoformat())
        self.assertEqual(snapshot(self.tmp), before)
        for secret in PRIVATE + (".obsidian",):
            self.assertNotIn(secret, out)
        report = json.loads(out)
        self.assertEqual(report["library"], {"via": "env", "guide": "README.md", "complete": True})
        self.assertEqual(report["scanned"], {"files": 9, "notes": 8, "links": 19, "external_links": 1})

        expected = {("README.md", 8, "case", "生活/收纳.MD"), ("README.md", 11, "outside", None),
                    ("README.md", 12, "outside", None), ("README.md", 13, "symlink", "内链.md"),
                    ("README.md", 15, "missing", "购物/不存在.md")}
        for note in ("购物/椅子.md", "购物/椅子 副本.md"):
            expected |= {(note, 8, "missing", "购物/旧椅子.md"), (note, 9, "symlink", "外部/secret.md"),
                         (note, 11, "missing", "附件/不存在.png")}
        broken = report["broken_links"]
        self.assertEqual({(i["file"], i["line"], i["reason"], i.get("target")) for i in broken}, expected)
        self.assertEqual(broken[0]["actual"], "生活/收纳.md")

        self.assertEqual(report["duplicate_files"],
                         [{"bytes": len(CHAIR.encode()), "files": ["购物/椅子 副本.md", "购物/椅子.md"]}])
        self.assertEqual(report["duplicate_blocks"], [
            {"blocks": 1, "lines": {"健康/睡眠.md": [7], "生活/收纳.md": [5]}},
            {"blocks": 1, "lines": {"购物/价格.csv": [3, 4]}}])
        self.assertEqual(report["unlisted"], ["健康/睡眠.md", "购物/椅子 副本.md"])
        self.assertEqual(report["skipped"], [{"path": "内链.md", "reason": "symlink"},
                                             {"path": "外部", "reason": "symlink"}])

        self.assertEqual(report["future_dates"], [{"file": "健康/睡眠.md", "line": 3, "date": "2062-01-01"}])
        self.assertEqual(report["stale"], [
            {"file": "购物/椅子 副本.md", "latest": "2023-04-01", "age_days": (TODAY - date(2023, 4, 1)).days,
             "recorded": "2023-04-01", "published": "2021-06-01", "other": None},
            {"file": "购物/椅子.md", "latest": "2023-04-01", "age_days": (TODAY - date(2023, 4, 1)).days,
             "recorded": "2023-04-01", "published": "2021-06-01", "other": None},
            {"file": "健康/睡眠.md", "latest": "2024-03", "age_days": (TODAY - date(2024, 3, 31)).days,
             "recorded": None, "published": None, "other": "2024-03"}])
        self.assertEqual(report["counts"], {"broken_links": 11, "duplicate_files": 1, "duplicate_blocks": 2,
                                            "unlisted": 2, "stale": 3, "future_dates": 1, "skipped": 2,
                                            "undated": 1})

    def test_publish_and_record_dates_stay_apart(self):
        report = json.loads(self.run_audit("--today", TODAY.isoformat(), "--stale-days", "1"))
        kinds = {e["file"]: (e["recorded"], e["published"], e["other"]) for e in report["stale"]}
        self.assertEqual(kinds["生活/收纳.md"], ("2026-11-30", "2019-05-01", None))
        self.assertEqual(kinds["购物/价格.csv"], ("2026-12-02", None, None))
        self.assertEqual(kinds["旅行/日本.md"], ("2026-10-01", None, None))
        self.assertEqual(kinds["README.md"], ("2026-12-01", None, None))
        self.assertNotIn("购物/README.md", kinds)
        short = json.loads(self.run_audit("--today", TODAY.isoformat(), "--max-items", "1"))
        self.assertEqual((short["counts"]["broken_links"], len(short["broken_links"])), (11, 1))

    def test_root_comes_from_catalog_and_never_falls_back(self):
        audit = load_audit()
        repo = self.tmp / "repo"
        repo.mkdir()
        catalog = {"schema": "personal-agent/1", "knowledge_bases": {"life-library": {
            "default_path": "./P-LifeLibrary", "env": ENV, "guide": "README.md"}}}
        (repo / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
        (repo / "P-LifeLibrary").symlink_to(self.lib, target_is_directory=True)
        other = write_library(self.tmp / "other", {"README.md": "# 另一个库\n"})
        self.assertEqual(audit.locate(None, {}, repo), (str(self.lib.resolve()), "default", "README.md"))
        self.assertEqual(audit.locate(None, {ENV: ""}, repo)[1], "default")
        self.assertEqual(audit.locate(None, {ENV: str(other)}, repo), (str(other.resolve()), "env", "README.md"))
        self.assertEqual(audit.locate(str(other), {ENV: str(self.lib)}, repo)[:2], (str(other.resolve()), "option"))

        no_guide = write_library(self.tmp / "no-guide", {"笔记.md": "# 笔记\n"})
        linked_guide = self.tmp / "linked-guide"
        linked_guide.mkdir()
        (linked_guide / "README.md").symlink_to(self.lib / "README.md")
        missing = str(self.tmp / "missing")
        for option, environ in ((None, {ENV: "lib"}), (None, {ENV: missing}), (None, {ENV: str(no_guide)}),
                                (None, {ENV: str(linked_guide)}), (None, {ENV: str(self.lib / "README.md")}),
                                ("lib", {}), (missing, {ENV: str(self.lib)})):
            with self.subTest(option=option, environ=environ):
                with self.assertRaises(audit.LibraryError) as caught:
                    audit.locate(option, environ, repo)
                self.assertNotIn(str(self.tmp), str(caught.exception))
        (repo / "P-LifeLibrary").unlink()
        with self.assertRaises(audit.LibraryError):
            audit.locate(None, {}, repo)

    def test_cli_errors_are_short_and_never_fall_back(self):
        self.env[ENV] = "relative/lib"
        self.assertIn(ENV, self.run_audit(fail=True))
        self.env[ENV] = str(self.tmp / "missing")
        self.run_audit(fail=True)
        self.env[ENV] = str(self.lib)
        for args in (("--library", "lib"), ("--today", "2026-13-01"), ("--max-items", "0")):
            with self.subTest(args=args):
                self.run_audit(*args, fail=True)


if __name__ == "__main__":
    unittest.main()
