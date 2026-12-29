"""Chief CLI uses only synthetic projects and a temporary personal workspace."""

import json
import os
from pathlib import Path
import shutil
import subprocess

if __package__:
    from .cli_case import ROOT, CliTestCase
else:
    from cli_case import ROOT, CliTestCase


class ChiefTest(CliTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.tmp.resolve() / "演示 工程"
        (self.root / "src").mkdir(parents=True)
        (self.root / "README.md").write_text("正文内容不用于搜索", encoding="utf-8")
        self.project = dict(type="project", id="demo", name="Demo", root=str(self.root),
                            aliases=["样板"], purpose="示例开发", paths={"src": "执行器", "README.md": "入口"})
        self.item = dict(type="item", id="x", project="demo", title="确认交付方式", status="open",
                         review_on="2027-01-01", due="2026-12-31")
        self.board = self.home / "default" / "chief" / "board.jsonl"

    def chief(self, *args, data=None, fail=False):
        return self.command_json(ROOT / "agent.py", "skill", "chief", *args,
                                 stdin="" if data is None else json.dumps(data, ensure_ascii=False),
                                 expected=None if fail else 0)

    def test_missing_board_and_profile_do_not_silently_initialize(self):
        self.assertFalse(self.chief("view")["exists"])
        self.assertFalse(self.home.exists())
        self.chief("save", data=self.project, fail=True)
        self.assertFalse(self.board.exists())
        self.chief("save", "--init", data=self.project)
        other = self.chief("view", "--profile", "other")
        self.assertFalse(other["exists"])
        self.assertEqual(other["projects"], [])
        self.assertFalse((self.home / "other").exists())

    def test_lookup_matches_registered_metadata_not_file_contents(self):
        self.chief("save", "--init", data=self.project)
        before = self.board.read_bytes()
        for query in ("DEMO", "样板", "开发", "执行器", "src"):
            with self.subTest(query=query):
                projects = self.chief("view", "--find", query)["projects"]
                self.assertEqual([p["id"] for p in projects], ["demo"])
                self.assertEqual(projects[0]["root"], self.project["root"])
        self.assertEqual(self.chief("view", "--find", "正文内容")["projects"], [])
        self.assertEqual(self.board.read_bytes(), before)

    def test_retries_completion_and_stale_batch(self):
        rows = [self.project, self.item]
        self.assertTrue(self.chief("save", "--init", data=rows)["changed"])
        before = self.board.read_bytes()
        self.assertFalse(self.chief("save", data=rows)["changed"])
        self.assertEqual(self.board.read_bytes(), before)
        items = self.chief("view", "--today", "2026-12-31")["items"]
        self.assertEqual([(i["id"], i["rev"]) for i in items], [("x", 1)])
        finish = dict(id="x", rev=1, status="done")
        self.assertTrue(self.chief("save", data=finish)["changed"])
        after = self.board.read_bytes()
        self.assertFalse(self.chief("save", data=finish)["changed"])
        self.assertEqual(self.chief("view")["items"], [])
        item, = self.chief("view", "--all")["items"]
        self.assertEqual((item["status"], item["rev"]), ("done", 2))
        self.chief("save", data=[dict(id="demo", rev=1, purpose="新版用途"),
                                 dict(id="x", rev=1, status="waiting")], fail=True)
        self.assertEqual(self.board.read_bytes(), after)

    def test_invalid_paths_dates_and_ambiguous_aliases_are_rejected(self):
        self.chief("save", "--init", data=self.project)
        before = self.board.read_bytes()
        other = self.tmp / "another"
        other.mkdir()
        for row in (dict(id="demo", rev=1, root="relative"),
                    dict(id="demo", rev=1, paths={"a/../b": "越界"}),
                    dict(id="demo", rev=1, paths={str(other): "绝对路径"}),
                    dict(self.project, id="other", name="Other", root=str(other)),
                    dict(self.item, due="2027-02-29"),
                    dict(self.item, review_on="2027-00-10")):
            with self.subTest(row=row):
                self.chief("save", data=row, fail=True)
                self.assertEqual(self.board.read_bytes(), before)

    def test_nested_repo_unavailable_entries_and_lookup_privacy(self):
        nested = self.root / "src"
        (nested / "out").symlink_to(self.tmp, target_is_directory=True)
        child = dict(type="project", id="plugin", name="插件", root=str(nested),
                     purpose="插件开发", paths={"out/other": "外部", "gone": "旧路径"})
        self.chief("save", "--init", data=[self.project, child, self.item])
        result = self.chief("view", "--find", str(nested / "module.py"))
        self.assertEqual(result["items"], [])
        project, = result["projects"]
        self.assertEqual(project["id"], "plugin")
        self.assertEqual(project["locations"], {"out/other": "symlink", "gone": "missing"})
        self.assertFalse(result["progress_checked"])
        nested.rename(nested.with_name("moved"))
        stale, = self.chief("view", "--find", "插件")["projects"]
        self.assertEqual(stale["root_status"], "missing")

    def test_due_overrides_defer_and_broken_board_is_not_empty(self):
        self.chief("save", "--init", data=[self.project, self.item,
                                           dict(type="item", id="y", title="查收", review_on="2026-12-31")])
        before = self.chief("view", "--today", "2026-12-30")
        self.assertEqual([r["timing"] for r in before["items"]], ["later", "later"])
        current = self.chief("view", "--today", "2026-12-31")
        self.assertEqual([r["timing"] for r in current["items"]], ["due", "review"])
        self.board.write_bytes(b"invalid-private-fixture")
        for command in ("view", "save"):
            error = self.chief(command, data=self.item, fail=True)
            self.assertNotIn("invalid-private-fixture", error)
            self.assertEqual(self.board.read_bytes(), b"invalid-private-fixture")

    def test_same_folder_as_alias_and_unicode_spaces(self):
        folder = self.tmp.resolve() / "全角　空格" / "web"
        folder.mkdir(parents=True)
        site = dict(type="project", id="site", name="全角　空格", root=str(folder),
                    purpose="站点", paths={"文档　旧": "旧版文档"})
        self.chief("save", "--init", data=[site, dict(self.project, aliases=["web"])])
        result = self.chief("view", "--find", "web")
        self.assertEqual([p["id"] for p in result["projects"]], ["demo", "site"])
        site, = self.chief("view", "--find", "全角　空格")["projects"]
        self.assertEqual(site["locations"]["文档　旧"], "missing")

    def test_absolute_query_checks_actual_target_and_symlink_parents(self):
        parent = self.tmp.resolve()
        link = parent / "shortcut"
        link.symlink_to(parent, target_is_directory=True)
        via_link = dict(type="project", id="link", name="别处", purpose="软链接",
                        root=str(link / self.root.name))
        self.chief("save", "--init", data=[via_link, self.project])
        root = self.project["root"]
        self.chief("view", "--find", root + "/../other", fail=True)
        p, = self.chief("view", "--find", root + "//src/missing.py")["projects"]
        self.assertEqual((p["matches"], p["query_status"]), (["src"], "missing"))
        p, = self.chief("view", "--find", root + "/README.md")["projects"]
        self.assertEqual((p["matches"], p["query_status"]), (["README.md"], "file"))
        p, = self.chief("view", "--find", "link")["projects"]
        self.assertEqual(p["root_status"], "symlink")

    def test_scan_requires_exact_scope_and_isolates_unavailable_roots(self):
        gone = dict(type="project", id="gone", name="旧仓库", purpose="归档",
                    root=str(self.tmp.resolve() / "missing"))
        self.chief("save", "--init", data=[gone, self.project, self.item])
        before = self.board.read_bytes()
        for args in [(), ("--all", "--project", "demo"), ("--project", "样板"),
                     ("--project", "demo", "--project", "unknown")]:
            with self.subTest(args=args):
                self.chief("scan", *args, fail=True)
        scan = self.chief("scan", "--project", "demo")
        self.assertEqual([p["id"] for p in scan["projects"]], ["demo"])
        self.assertNotIn(self.item["title"], str(scan))
        for args in [("--all",), ("--project", "gone", "--project", "demo")]:
            projects = {p["id"]: p for p in self.chief("scan", *args)["projects"]}
            self.assertEqual(projects["gone"]["coverage"], "blocked")
            self.assertTrue(projects["gone"]["missing"])
            self.assertEqual(projects["demo"]["coverage"], "complete")
        self.assertEqual(self.board.read_bytes(), before)

    def test_folder_scan_reports_registered_areas_only(self):
        src = self.root / "src"
        (src / "draft.txt").write_text("private content", encoding="utf-8")
        (src / "checkout" / ".git").mkdir(parents=True)
        child = src / "child"
        child.mkdir()
        other = dict(type="project", id="child", name="子项目", purpose="独立", root=str(child))
        self.chief("save", "--init", data=[self.project, other])
        project, = self.chief("scan", "--project", "demo")["projects"]
        self.assertEqual(project["kind"], "folder")
        self.assertEqual(project["coverage"], "partial")
        self.assertIn("nested_repo", project["missing"])
        self.assertEqual({r["path"] for r in project["recent"] if r["modified"]}, {"src", "README.md"})
        self.assertNotIn("private content", str(project))
        self.assertNotIn("draft.txt", str(project))
        (src / "shortcut").symlink_to(self.tmp, target_is_directory=True)
        for folder in (child, src / "checkout", self.root):
            (folder / "unrelated.txt").touch()
        again, = self.chief("scan", "--project", "demo")["projects"]
        self.assertEqual(again["recent"], project["recent"])

    def test_folder_scan_marks_explicit_hidden_areas_skipped(self):
        (self.root / ".draft").touch()
        self.project["paths"][".draft"] = "草稿"
        self.chief("save", "--init", data=self.project)
        project, = self.chief("scan", "--all")["projects"]
        self.assertEqual(project["coverage"], "partial")
        self.assertIn("skipped_area", project["missing"])
        self.assertNotIn(".draft", str(project["recent"]))

    def test_folder_scan_bounds_the_root_fallback(self):
        self.chief("save", "--init", data=dict(self.project, paths={}))
        for i in range(2000):
            (self.root / f"draft-{i}").touch()
        project, = self.chief("scan", "--all")["projects"]
        self.assertEqual(project["coverage"], "partial")
        self.assertIn("entry_limit", project["missing"])
        self.assertEqual(project["areas"], ["."])
        self.assertEqual([r["path"] for r in project["recent"]], ["."])

    def init_git(self, *, empty=False):
        if not shutil.which("git"):
            self.skipTest("git unavailable")
        self.env = {k: v for k, v in self.env.items() if not k.startswith("GIT_")}
        self.env.update(HOME=str(self.tmp), XDG_CONFIG_HOME=str(self.tmp / ".config"),
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(self.tmp / ".gitconfig"))

        def git(*args):
            subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=Demo",
                            "-c", "user.email=demo@example.invalid", *args],
                           cwd=self.root, env=self.env, check=True, capture_output=True)

        git("init", "-q")
        if not empty:
            git("add", "README.md")
            git("commit", "-m", "初版")
        self.chief("save", "--init", data=self.project)
        return git

    def test_git_scan_summarizes_commits_and_changes_without_refreshing_index(self):
        git = self.init_git(empty=True)
        empty, = self.chief("scan", "--all")["projects"]
        self.assertEqual((empty["kind"], empty["commits"]), ("git", []))
        git("add", "README.md")
        for i in range(6):
            git("commit", "--allow-empty", "-m", f"提交 {i}", "-m", "local-only body")
        (self.root / "README.md").write_text("staged", encoding="utf-8")
        git("add", "README.md")
        (self.root / "README.md").write_text("also unstaged", encoding="utf-8")
        (self.root / "local-only\nfile.txt").touch()
        index = self.root / ".git" / "index"
        before = index.stat().st_mtime_ns, index.read_bytes()
        project, = self.chief("scan", "--project", "demo")["projects"]
        self.assertEqual(project["coverage"], "complete")
        self.assertEqual([c["subject"] for c in project["commits"]], [f"提交 {i}" for i in range(5, 0, -1)])
        self.assertTrue(all(c["hash"] and c["date"] for c in project["commits"]))
        self.assertEqual(project["changes"], dict(staged=1, unstaged=1, untracked=1, conflicts=0))
        self.assertIn("1 file changed", project["diff_stat"])
        self.assertNotIn("local-only", str(project))
        self.assertEqual((index.stat().st_mtime_ns, index.read_bytes()), before)

    def test_git_scan_checks_linked_worktree_and_skips_local_filter(self):
        git = self.init_git()
        linked = self.root.parent / "linked"
        git("worktree", "add", "--detach", str(linked))
        redirected = self.root.parent / "redirected"
        redirected.mkdir()
        (redirected / ".git").write_text(f"gitdir: {self.root / '.git'}\n", encoding="utf-8")
        self.chief("save", data=[dict(type="project", id=p.name, name=p.name, purpose="示例",
                                      root=str(p)) for p in (linked, redirected)])
        valid, invalid = self.chief("scan", "--project", "linked", "--project", "redirected")["projects"]
        self.assertEqual(valid["coverage"], "complete")
        self.assertEqual(valid["commits"][0]["subject"], "初版")
        self.assertEqual(invalid["coverage"], "blocked")
        self.assertNotIn("commits", invalid)

        (self.root / ".gitattributes").write_text("README.md filter=demo\n", encoding="utf-8")
        git("config", "filter.demo.clean", "touch ran-filter && cat")
        (self.root / "README.md").write_text("modified", encoding="utf-8")
        self.env.update(GIT_DIR=str(redirected), GIT_WORK_TREE=str(redirected))
        partial, = self.chief("scan", "--project", "demo")["projects"]
        self.assertEqual(partial["coverage"], "partial")
        self.assertIn("git_filters", partial["missing"])
        self.assertNotIn("changes", partial)
        self.assertFalse((self.root / "ran-filter").exists())

    def test_git_scan_recognizes_local_submodule_worktree(self):
        git = self.init_git()
        git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.root), "plugin")
        self.chief("save", data=dict(type="project", id="plugin", name="子模块",
                                    root=str(self.root / "plugin"), purpose="插件"))
        plugin, = self.chief("scan", "--project", "plugin")["projects"]
        self.assertEqual(plugin["coverage"], "complete")
        self.assertEqual(plugin["commits"][0]["subject"], "初版")

    def test_git_scan_respects_global_excludes_and_skips_active_global_filters(self):
        git = self.init_git()
        ignored = self.tmp / "ignore"
        ignored.write_text("*.scratch\n", encoding="utf-8")
        git("config", "--global", "core.excludesFile", str(ignored))
        (self.root / "ignored.scratch").touch()
        project, = self.chief("scan", "--all")["projects"]
        self.assertEqual(project["changes"]["untracked"], 0)
        git("config", "--global", "filter.demo.clean", "touch ran-filter && cat")
        (self.root / ".gitattributes").write_text("README.md filter=demo\n", encoding="utf-8")
        (self.root / "README.md").write_text("modified", encoding="utf-8")
        project, = self.chief("scan", "--all")["projects"]
        self.assertEqual(project["coverage"], "partial")
        self.assertIn("git_filters", project["missing"])
        self.assertFalse((self.root / "ran-filter").exists())

    def test_git_scan_excludes_commits_owned_by_registered_child(self):
        git = self.init_git()
        (self.root / "src" / "file").touch()
        git("add", "src")
        git("commit", "-m", "子项目")
        self.chief("save", data=dict(type="project", id="child", name="子项目",
                                    root=str(self.root / "src"), purpose="单独巡查"))
        parent, = self.chief("scan", "--project", "demo")["projects"]
        self.assertEqual([c["subject"] for c in parent["commits"]], ["初版"])
        child, = self.chief("scan", "--project", "child")["projects"]
        self.assertEqual(child["kind"], "folder")
        self.assertIn("parent_git", child["missing"])

    def test_git_scan_broken_ref_is_not_an_empty_repository(self):
        git = self.init_git(empty=True)
        git("symbolic-ref", "HEAD", "refs/heads/broken")
        (self.root / ".git/refs/heads/broken").write_text("1" * 40 + "\n", encoding="ascii")
        project, = self.chief("scan", "--all")["projects"]
        self.assertEqual(project["coverage"], "blocked")
        self.assertIn("git_log", project["missing"])
        self.assertNotIn("commits", project)
