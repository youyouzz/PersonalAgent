"""Only synthetic project roots, boards and private export directories."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import unittest
from unittest.mock import patch

from core.workspace import Store, write_private_json
from skills.chief.scripts import chief

if __package__:
    from .cli_case import CliTestCase
else:
    from cli_case import CliTestCase


class ChiefExportTest(CliTestCase):
    def setUp(self):
        super().setUp()
        self.base = self.tmp.resolve()
        self.folder = self.base / "工作台摘要"
        self.project = self.base / "测试 工作区"
        self.project.mkdir()
        self.studio = dict(type="project", id="studio", name="工作室", aliases=["dev"],
                           root=str(self.project), purpose="用途不可导出")
        self.item = dict(type="item", project="studio", id="one", title="确认演示时间")
        self.store = Store("board", profile="default", root=self.home, skill="chief", schema=chief.SCHEMA)
        self.items = self.folder / "chief-items.default.studio.json"
        self.activity = self.folder / "chief-activity.default.studio.json"
        for mock in (patch.object(chief, "DESK", self.folder),
                     patch.dict(os.environ, {"PERSONAL_AGENT_HOME": str(self.home)})):
            mock.start()
            self.addCleanup(mock.stop)

    def run_export(self, *args, fail=False):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["chief.py", "export", *args]), redirect_stdout(out), redirect_stderr(err):
            if fail:
                with self.assertRaises(SystemExit) as exit_info:
                    chief.main()
                self.assertNotEqual(exit_info.exception.code, 0)
                self.assertFalse(out.getvalue())
                self.assertNotIn("用途不可导出", err.getvalue())
                return
            chief.main()
        self.assertFalse(err.getvalue())
        return json.loads(out.getvalue())

    def test_only_selected_open_items_beijing_cutoff_and_no_scan(self):
        now = datetime(2026, 12, 30, 16, 15, tzinfo=chief.timezone.utc)
        chief.save(self.store, [self.studio,
                   dict(type="project", id="other", name="其他", root=str(self.base), purpose="其他"),
                   dict(self.item, due="2026-12-31", review_on="2027-01-01"),
                   dict(self.item, id="two", status="waiting", review_on="2027-01-01", title="等待第三方"),
                   dict(self.item, id="three", status="waiting", review_on="2026-12-31", title="复查"),
                   dict(self.item, id="four", title="打开 https://example.invalid/private"),
                   dict(self.item, id="five", title="查看 /private/local"),
                   dict(self.item, id="six", status="done", title="已结束"),
                   dict(self.item, id="seven", project="other", title="另一个项目"),
                   dict(self.item, id="eight", project=None, title="无归属")], True)
        board = self.store.path.read_bytes()
        with patch.object(chief, "datetime") as clock, patch.object(chief, "inspect_project") as inspect:
            clock.now.return_value = now
            receipt = self.run_export("--project", "studio", "--kind", "items")
            inspect.assert_not_called()
        self.assertFalse(self.activity.exists())
        self.assertEqual(self.store.path.read_bytes(), board)
        self.assertEqual((stat.S_IMODE(self.folder.stat().st_mode), stat.S_IMODE(self.items.stat().st_mode)),
                         (0o700, 0o600))
        source = json.loads(self.items.read_text())
        self.assertEqual(source["source"], "chief-items")
        self.assertEqual((source["coverage"], source["missing"]), ("partial", ["title_redacted"]))
        self.assertEqual(receipt["missing"], ["title_redacted"])
        self.assertEqual(source["scopeID"], sha256(str(self.project).encode()).hexdigest())
        self.assertEqual(source["validUntil"], "2027-01-01T00:00:00+08:00")
        self.assertEqual(source["items"][0], dict(id="one", title="确认演示时间", status="open", rev=1,
                         due="2026-12-31", review_on="2027-01-01", timing="due"))
        self.assertEqual([r["timing"] for r in source["items"]], ["due", "later", "review", "open", "open"])
        for private in ("已结束", "另一个项目", "无归属", "用途不可导出", str(self.project), "private"):
            self.assertNotIn(private, str(source))
        self.assertNotIn("确认演示时间", str(receipt))
        self.assertEqual(receipt["file"], "工作台摘要/" + self.items.name)

    def test_redact_links_paths_and_contacts_without_dropping_follow_ups(self):
        sensitive = ["查看www.example.invalid", "拨号tel:123", "发信mailto:demo", "查看data:abc",
                     "联系demo@example.invalid", "联系微信号：test_user", "复核电话 010-12345678",
                     "微信ID：demo_user", "QQ群 123456", "添加微信群号 123456", "WeChat ID: demo_user",
                     "微信ID：Node.js", "2026-12-29 14:00 拨打 138 0000 0000",
                     "查看 Node.js.example.invalid", "查看 sub.node.js", "查看 Node.js:8080",
                     "查看example.invalid", "查看例子.中国", "转发ｈｔｔｐｓ：／／example.invalid",
                     "查看~/local", "查看 /Users/demo", r"查看 C:\Users\demo", "打开工作区/草稿"]
        normal = ["确认A/B 测试", "中/英校对", "整理 UI/UX 原型", "检查 CI/CD 构建", "确认 2026-12-29 安排",
                  "2026-12-29 14:00 开会", "升级 Node.js", "复核Vue.js组件"]
        tasks = [dict(self.item, id=f"task-{i}", title=t, due="2026-12-30")
                 for i, t in enumerate(sensitive + normal)]
        chief.save(self.store, [self.studio, *tasks], True)
        self.run_export("--project", "studio", "--kind", "items")
        source = json.loads(self.items.read_text())
        self.assertEqual([r["title"] for r in source["items"]], ["标题已隐藏"] * len(sensitive) + normal)
        self.assertTrue(all(r["due"] == "2026-12-30" for r in source["items"]))
        self.assertEqual((source["coverage"], source["missing"]), ("partial", ["title_redacted"]))

    def test_profile_scope_empty_and_new_revision(self):
        chief.save(self.store, [self.studio, self.item], True)
        command = ("--project", "studio", "--kind", "items")
        self.run_export(*command)
        old = json.loads(self.items.read_text())
        other = Store("board", profile="工作", root=self.home, skill="chief", schema=chief.SCHEMA)
        chief.save(other, [self.studio], True)
        self.run_export(*command, "--profile", "工作")
        snapshot = json.loads((self.folder / "chief-items.工作.studio.json").read_text())
        self.assertEqual((snapshot["profile"], snapshot["items"], snapshot["coverage"]), ("工作", [], "complete"))
        self.assertEqual(json.loads(self.items.read_text()), old)
        chief.save(self.store, dict(id="one", rev=1, title="更新标题"), False)
        self.run_export(*command)
        new = json.loads(self.items.read_text())
        self.assertNotEqual(new["snapshotID"], old["snapshotID"])
        self.assertEqual(new["items"][0]["rev"], 2)

    def test_activity_preserves_partial_coverage_not_paths_titles_or_text(self):
        (self.project / "file.txt").write_text("私人内容")
        chief.save(self.store, [dict(self.studio, paths={"file.txt": "入口", "gone": "缺口"}), self.item], True)
        self.run_export("--project", "studio", "--kind", "activity")
        self.assertFalse(self.items.exists())
        data = json.loads(self.activity.read_text())
        self.assertEqual(data["coverage"], "partial")
        self.assertEqual(data["missing"], ["missing"])
        self.assertEqual(datetime.fromisoformat(data["validUntil"]) - datetime.fromisoformat(data["checkedAt"]),
                         timedelta(minutes=30))
        row, = data["items"]
        self.assertEqual((row["kind"], row["areas"], row["staged"]), ("folder", 1, None))
        self.assertEqual(len(row["recent"]), 1)
        self.assertTrue(datetime.fromisoformat(row["recent"][0]).tzinfo)
        for private in ("私人内容", self.item["title"], "file.txt", "gone", str(self.project)):
            self.assertNotIn(private, str(data))

    def test_git_activities_drop_subject_hash_and_errors(self):
        chief.save(self.store, [self.studio, self.item], True)
        sample = dict(kind="git", coverage="complete", missing=[], changes=dict(staged=1, unstaged=1,
                      untracked=3, conflicts=0), commits=[dict(date="2026-12-31T12:00:00+08:00",
                      hash="private", subject="private")], diff_stat="private")
        with patch.object(chief, "inspect_project", return_value=sample) as inspect:
            self.run_export("--project", "studio", "--kind", "activity")
            inspect.assert_called_once()
        data = json.loads(self.activity.read_text())
        self.assertNotIn("private", str(data))
        self.assertEqual(data["items"], [dict(kind="git", areas=None, recent=["2026-12-31T12:00:00+08:00"],
                                             **sample["changes"])])
        with patch.object(chief, "inspect_project", return_value=dict(coverage="blocked", missing=["git_log"])):
            self.run_export("--project", "studio", "--kind", "activity")
        blocked = json.loads(self.activity.read_text())
        self.assertEqual((blocked["coverage"], blocked["missing"], blocked["items"]), ("blocked", ["git_log"], []))

    def test_invalid_scopes_and_duplicate_roots_never_export(self):
        args = ("--project", "studio", "--kind", "items")
        self.run_export(*args, fail=True)
        self.assertFalse(self.home.exists())
        chief.save(self.store, [self.studio, self.item], True)
        for bad in [(), ("--kind", "activity"), ("--project", "studio"), (*args, "--all"),
                    ("--project", "dev", "--kind", "items"), (*args, "--profile", "unknown"),
                    (*args, "--kind", "activity"), (*args, "--project", "second"),
                    (*args, "--profile", "a", "--profile", "default")]:
            with self.subTest(args=bad):
                self.run_export(*bad, fail=True)
        chief.save(self.store, dict(self.studio, id="duplicate", name="第二项目", aliases=[]), False)
        self.run_export(*args, fail=True)
        self.assertFalse(self.items.exists())
        self.assertFalse(self.activity.exists())

    def test_refuse_links_and_unsafe_output(self):
        alias = self.base / "alias"
        alias.symlink_to(self.project, target_is_directory=True)
        chief.save(self.store, [dict(self.studio, root=str(alias)), self.item], True)
        args = ("--project", "studio", "--kind", "items")
        self.run_export(*args, fail=True)
        chief.save(self.store, dict(id="studio", rev=1, root=str(self.project)), False)
        self.folder.rmdir()
        self.folder.symlink_to(self.project, target_is_directory=True)
        self.run_export(*args, fail=True)
        self.assertEqual(list(self.project.iterdir()), [])
        self.folder.unlink()
        self.folder.mkdir(mode=0o700)
        self.items.symlink_to(self.store.path)
        self.run_export(*args, fail=True)
        self.assertTrue(self.items.is_symlink())
        self.items.unlink()
        os.link(self.store.path, self.items)
        self.run_export(*args, fail=True)
        self.assertTrue(self.items.samefile(self.store.path))

    def test_atomic_writer_sweeps_only_its_private_orphans(self):
        chief.save(self.store, [self.studio, self.item], True)
        self.folder.mkdir(mode=0o700)
        orphan = self.folder / ".snapshot.0123456789abcdef.tmp"
        orphan.touch(mode=0o600)
        other = self.folder / ".snapshot.0123456789abcdeg.tmp"
        other.touch(mode=0o600)
        public = self.folder / ".snapshot.0123456789abcdee.tmp"
        public.touch()
        public.chmod(0o644)
        symlink = self.folder / ".snapshot.0123456789abcded.tmp"
        symlink.symlink_to(other)
        hardlink = self.folder / ".snapshot.0123456789abcdec.tmp"
        os.link(self.store.path, hardlink)
        self.run_export("--project", "studio", "--kind", "items")
        self.assertFalse(orphan.exists())
        self.assertEqual(set(self.folder.iterdir()), {self.items, other, public, symlink, hardlink})

    def test_atomic_writer_keeps_previous_on_failure(self):
        chief.save(self.store, [self.studio, self.item], True)
        args = ("--project", "studio", "--kind", "items")
        self.run_export(*args)
        old = self.items.read_bytes()
        with patch("os.replace", side_effect=OSError()):
            self.run_export(*args, fail=True)
        with self.assertRaises(ValueError):
            write_private_json(self.folder, self.items.name, lambda: {"test": "too large"}, max_bytes=5)
        self.assertEqual(self.items.read_bytes(), old)
        self.assertEqual(list(self.folder.iterdir()), [self.items])


if __name__ == "__main__":
    unittest.main()
