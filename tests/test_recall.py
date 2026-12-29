"""Exercise recall, ingestion snapshots and audit together, always against temporary data."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from core import library

ROOT = Path(__file__).resolve().parents[1]
ENV = "PERSONAL_AGENT_LIFE_LIBRARY"
REFRESH = ROOT / "skills/collect/scripts/index.py"
NOTE = """---
title: "远行安排"
tags:
  - 旅行
  - 交通
summary: >
  比较火车与轮船，
  考虑铁路停运。
updated: 2026-05-01
---
# 行程
## 路线
2020-03-01 记录，首选轮船。
~~~txt
## 虚构小节
~~~
### 备选 [车站](https://example.org/?private=abc)
下一班车有空位。
"""
FILES = {
    "README.md": "# 入口\n[计划](计划/)\n忽略这个导航专用词\n",
    "CLAUDE.md": "只在说明里出现的词",
    "计划/火车.md": NOTE,
    "其他/装备.md": '---\ntags: ["旅行", "Gear"]\nsummary: "下雨时用的物品"\n---\n# 雨具\n## 收纳\n',
    "旧笔记.md": "# 旧笔记\n火车上有伞，正文里的铁路停运。\n",
    "收藏.csv": '\ufeff问题,标签,链接\r\n"夏季\n交通",出行、铁路,https://example.org/?id=not_public\r\n之后的记录,饮食,other\r\n',
    "账本.csv": "导出说明\n日期,分类\n2026-01-01,私人账目\n",
    ".hidden/test.md": "# 不能读\n",
    "图片.jpg": "不应命中",
}


class RecallTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.root = self.tmp / "lib"
        for name, body in FILES.items():
            self.write(name, body)
        self.env = {**os.environ, ENV: str(self.root), "HOME": str(self.tmp), "PYTHONPATH": "",
                    "PYTHONNOUSERSITE": "1"}

    def write(self, name, body):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(body.encode())
        return path

    def cli(self, *args, script=None, fail=False):
        self.assertTrue(self.env[ENV])
        cmd = [sys.executable, "-B", str(script or ROOT / "agent.py")]
        if not script:
            cmd += ["skill"]
        proc = subprocess.run(cmd + list(args), cwd=self.tmp, env=self.env, text=True,
                              capture_output=True, timeout=10)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn(str(self.tmp), proc.stdout + proc.stderr)
        if fail:
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, "")
            return proc.stderr
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def recall(self, *args, **kwargs):
        return self.cli("recall", *args, **kwargs)

    def test_index_is_live_and_does_not_leak_rows_or_code(self):
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob("*") if p.is_file()}
        index = self.recall("index")
        self.assertTrue(index["coverage"]["complete"])
        self.assertEqual(index["index"], "missing")
        self.assertEqual(index["coverage"]["documents"], 5)
        by_path = {item["path"]: item for item in index["items"]}
        self.assertEqual(set(by_path), {"计划/火车.md", "旧笔记.md", "其他/装备.md", "收藏.csv", "账本.csv"})
        self.assertEqual(by_path["收藏.csv"]["tags"], ["出行", "铁路", "饮食"])
        self.assertEqual(by_path["账本.csv"]["tags"], [])
        plan = by_path["计划/火车.md"]
        self.assertEqual(plan["sections"], [{"line": 12, "title": "路线"}, {"line": 17, "title": "备选 车站"}])
        self.assertEqual(plan["tags"], ["旅行", "交通"])
        self.assertEqual(plan["title"], "远行安排")
        self.assertEqual(plan["updated"], "2026-05-01")
        self.assertIn("考虑铁路停运", plan["summary"])
        response = json.dumps(index, ensure_ascii=False)
        for private in ("首选轮船", "私人账目", "not_public", "private=abc", "虚构小节", "之后的记录"):
            self.assertNotIn(private, response)
        self.assertEqual(index["metadata_issues"],
                         [{"path": "旧笔记.md", "issues": ["missing_tags", "missing_summary"]}])
        self.assertEqual(self.cli(script=REFRESH)["written"], False)
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob("*")
                                  if p.is_file()})

    def test_search_metadata_and_body_with_result_limit(self):
        result = self.recall("search", "铁路停运", "--limit", "1")
        self.assertEqual((result["coverage"]["matches"], result["coverage"]["returned"]), (2, 1))
        self.assertTrue(result["coverage"]["truncated"])
        self.assertEqual(result["items"][0]["matches"], {"铁路停运": "summary"})
        result = self.recall("search", "收纳", "首选轮船", "有伞")
        self.assertEqual({item["path"]: item["lines"] for item in result["items"]},
                         {"其他/装备.md": [6], "计划/火车.md": [13], "旧笔记.md": [2]})
        result = self.recall("search", "--tag", "ＧＥＡＲ")
        self.assertEqual([item["path"] for item in result["items"]], ["其他/装备.md"])
        self.assertEqual(len(self.recall("search", "--tag", "交通", "--tag", "Gear")["items"]), 2)
        self.assertEqual(self.recall("search", "轮船", "--tag", "Gear")["items"], [])
        self.assertEqual(self.recall("search", "导航专用词", "只在说明里出现的词")["items"], [])
        self.assertEqual(self.recall("search", "有伞")["items"][0]["path"], "旧笔记.md")
        self.recall("search", "--limit", "0", "伞", fail=True)
        self.recall("search", fail=True)

    def test_question_candidates_need_a_topic_not_just_generic_section_terms(self):
        self.write("无关.md", "# 锻炼\n## 怎么安排\n## 计划\n")
        question = "下雨天旅行要带什么雨具，怎么制定计划"
        result = self.recall("search", question)
        self.assertEqual({r["path"] for r in result["items"]}, {"计划/火车.md", "其他/装备.md"})
        self.assertTrue(all("related" in r and not r["matches"] for r in result["items"]))
        self.assertEqual(self.recall("search", question, "--literal")["items"], [])

    def test_csv_read_has_physical_line_numbers_and_record_boundaries(self):
        hits = self.recall("search", "夏季", "私人账目")["items"]
        self.assertEqual({h["path"]: h["lines"] for h in hits}, {"收藏.csv": [2], "账本.csv": [3]})
        row = self.recall("read", "收藏.csv", "--line", "3")
        self.assertEqual((row["start"], row["end"]), (2, 3))
        self.assertTrue(row["has_more"])
        self.assertNotIn("之后的记录", str(row))
        self.assertIn("not_public", str(row))
        self.assertEqual(self.recall("read", "计划/火车.md", "--line", "12", "--count", "2")["lines"],
                         ["## 路线", "2020-03-01 记录，首选轮船。"])
        self.recall("read", "旧笔记.md", "--line", "10", fail=True)

    def test_csv_tag_filters_apply_to_rows_and_do_not_hide_clipping(self):
        self.write("文章.csv", "标题,标签\n城市夜间巴士,交通\n新菜市场,购物\n城际巴士,交通\n")
        hits = self.recall("search", "--tag", "交通", "--max-lines", "1")["items"]
        article = next(item for item in hits if item["path"] == "文章.csv")
        self.assertEqual(article["lines"], [2])
        self.assertEqual(article["line_count"], 2)
        self.assertTrue(article["lines_truncated"])
        self.assertEqual(self.recall("search", "--tag", "交通", "菜市场")["items"], [])
        by_title = self.recall("search", "以前收藏过哪些巴士资料")["items"][0]
        self.assertEqual(by_title["lines"], [2, 4])
        self.assertIn("巴士", by_title["related"])
        self.assertFalse(by_title["lines_truncated"])

    def test_only_metadata_can_seed_approximation_and_exact_sections_come_first(self):
        self.write("无关.md", "# 读书\n行李不多，回家乘火车。\n")
        self.write("资料.md", "# 铁路运输\n行李的注意事项。\n## 行李规格\n")
        docs = self.recall("search", "乘火车时的行李要求")["items"]
        self.assertEqual([item["path"] for item in docs], ["资料.md", "计划/火车.md"])
        self.assertEqual(docs[1]["related"], ["火车"])
        item = self.recall("search", "行李", "--max-lines", "1")["items"][0]
        self.assertEqual(item["lines"], [3])
        self.assertTrue(item["lines_truncated"])

    def test_snapshot_is_optional_current_and_cannot_mask_a_new_file(self):
        self.assertTrue(self.cli("--write", script=REFRESH)["written"])
        index = self.root / "index.json"
        self.assertEqual(index.stat().st_mode & 0o077, 0)
        self.assertEqual(self.cli("library-maintenance")["index"]["status"], "current")
        written = index.stat().st_mtime_ns
        self.assertFalse(self.cli("--write", script=REFRESH)["written"])
        self.assertEqual(written, index.stat().st_mtime_ns)
        self.write("新笔记.md", "# 露营\n帐篷\n")
        self.assertEqual(self.recall("index")["index"], "stale")
        self.assertEqual(self.recall("search", "帐篷")["items"][0]["path"], "新笔记.md")
        self.assertEqual(self.cli("library-maintenance")["index"]["status"], "stale")
        self.assertEqual(written, index.stat().st_mtime_ns)
        self.assertTrue(self.cli("--write", script=REFRESH)["written"])
        self.assertEqual(json.loads(index.read_bytes())["documents"], self.recall("index")["items"])
        self.write("新笔记.md", "# 露营\n天幕\n")
        self.assertEqual(self.recall("search", "帐篷")["items"], [])
        self.assertEqual(self.recall("search", "天幕")["coverage"]["matches"], 1)

    def test_root_scan_error_aborts_recall_and_preserves_snapshot(self):
        with patch.object(sys, "path", sys.path.copy()):
            from skills.collect.scripts.index import refresh
            from skills.recall.scripts import recall

        root, _, guide = library.locate(str(self.root))
        refresh(root, guide, write=True)
        index = self.root / library.INDEX_NAME
        initial = index.read_bytes()
        with patch.object(library.os, "scandir", side_effect=OSError(root)):
            with self.assertRaises(library.LibraryError):
                library.scan(root)
            for write in (False, True):
                with self.assertRaises(library.LibraryError):
                    refresh(root, guide, write)
            err, out = io.StringIO(), io.StringIO()
            with redirect_stderr(err), redirect_stdout(out), self.assertRaises(SystemExit) as exit_code:
                recall.main(["search", "火车", "--library", root])
            self.assertEqual(exit_code.exception.code, 2)
            self.assertFalse(out.getvalue())
            self.assertIn("根目录", err.getvalue())
            self.assertNotIn(root, err.getvalue())
        self.assertEqual(index.read_bytes(), initial)

    def test_subdirectory_scan_error_keeps_other_results_with_a_gap(self):
        scandir = os.scandir

        def scan_folder(path):
            if Path(path).name == "计划":
                raise PermissionError(path)
            return scandir(path)

        with patch.object(library.os, "scandir", side_effect=scan_folder):
            inv = library.scan(str(self.root))
        self.assertEqual(library.missing(inv), [{"path": "计划", "reason": "unreadable"}])
        self.assertIn("其他/装备.md", inv.files)
        self.assertNotIn("计划/火车.md", inv.files)

    def test_skips_unsafe_paths_and_blocks_partial_overwrite(self):
        self.cli("--write", script=REFRESH)
        index = self.root / "index.json"
        initial = index.read_bytes()
        (self.tmp / "outside.md").write_text("# 外部资料\n")
        (self.root / "跳转.md").symlink_to(self.tmp / "outside.md")
        (self.root / "外部").symlink_to(self.tmp, target_is_directory=True)
        (self.root / "损坏.md").write_bytes(b"\xff\x00")
        self.write("错误.csv", 'a,b\n"open')
        for rel in ("../outside.md", "/etc/passwd", "跳转.md", "外部/outside.md", ".hidden/test.md",
                    "CLAUDE.md", "index.json", "图片.jpg"):
            self.recall("read", rel, fail=True)
        result = self.recall("search", "外部资料")
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result["items"], [])
        self.assertEqual({item["reason"] for item in result["missing"]}, {"symlink", "undecodable", "invalid_csv"})
        self.cli("--write", script=REFRESH, fail=True)
        self.assertEqual(index.read_bytes(), initial)

    def test_foreign_and_symlink_snapshots_preserved(self):
        path = self.write("index.json", '{"manual":true}')
        self.assertEqual(self.recall("index")["index"], "foreign")
        self.cli("--write", script=REFRESH, fail=True)
        self.assertEqual(path.read_text(), '{"manual":true}')
        path.unlink()
        target = self.tmp / "outside.json"
        target.write_text("unchanged")
        path.symlink_to(target)
        self.cli("--write", script=REFRESH, fail=True)
        self.assertTrue(path.is_symlink())
        self.assertEqual(target.read_text(), "unchanged")

    def test_metadata_audit_does_not_change_date_or_line_semantics(self):
        self.write("资料.md", "---\ntags: [gear, Gear]\nsummary: 记录于 2099-01-01\n---\n# 用品\n[坏](空.md)\n")
        report = self.cli("library-maintenance", "--today", "2026-05-02")
        self.assertEqual(report["metadata"]["variant_groups"], 1)
        self.assertIn({"file": "资料.md", "issues": ["duplicate_tag"]}, report["metadata"]["issues"])
        self.assertEqual(report["future_dates"], [])
        self.assertEqual(report["broken_links"][0]["line"], 6)
        self.assertIn(("计划/火车.md", "2020-03-01"), [(s["file"], s["latest"]) for s in report["stale"]])
        self.assertNotIn("铁路停运", str(report))

    def test_unclosed_and_invalid_fields_still_leave_body_searchable(self):
        for body, issue in (("---\ntags: [a]\n# 原文", "unclosed_frontmatter"),
                            ("---\ntags: [1, 2]\n---\n# 原文", "invalid_tags"),
                            ("---\nsummary: !thing unsafe\n---\n# 原文", "invalid_summary")):
            item, issues, _ = library.describe("题目.md", body)
            self.assertIn(issue, issues)
            self.assertEqual(item["title"], "原文")
        self.env[ENV] = "relative"
        self.assertIn(ENV, self.recall("index", fail=True))
        self.assertEqual(self.recall("index", "--library", str(self.root))["coverage"]["via"], "option")

    def test_leading_horizontal_rules_do_not_erase_legacy_sections(self):
        note = "---\n# 采购\n## 质保\n收据放在抽屉。\n---\n正文\n"
        item, issues, offset = library.describe("其他.md", note)
        self.assertEqual((item["title"], offset), ("采购", 0))
        self.assertEqual(item["sections"], [{"title": "质保", "line": 3}])
        self.assertIn("missing_tags", issues)


if __name__ == "__main__":
    unittest.main()
