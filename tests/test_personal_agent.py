"""Checks for the repository API, local references and isolated profiles."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.catalog import load
from core.receipts import checked_results
from core.routing import select_paths
from core.workspace import Store
sys.path.pop(0)


class PersonalAgentTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.env = {**os.environ, "HOME": str(self.tmp), "PYTHONPATH": "", "PYTHONNOUSERSITE": "1"}
        self.env.pop("PERSONAL_AGENT_HOME", None)

    def run_cli(self, *args, script=ROOT / "agent.py", data=None, fail=False):
        proc = subprocess.run([sys.executable, "-B", str(script), *args],
                              input=json.dumps(data) if data is not None else "",
                              cwd=self.tmp, env=self.env, capture_output=True, timeout=10, text=True)
        if fail:
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("Traceback", proc.stderr)
            self.assertEqual(proc.stdout, "")
            return
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def run_json(self, *args, **kwargs):
        return json.loads(self.run_cli(*args, **kwargs))

    def test_catalog_and_unregistered_paths(self):
        catalog = self.run_json("list")
        self.assertEqual(catalog, load())
        self.assertEqual(catalog["skills"]["xhs-rent"]["sources"], ["xiaohongshu"])
        self.assertIn("read", catalog["sources"]["xiaohongshu"]["actions"])
        self.run_cli("source", "../skills/xhs-rent", fail=True)
        self.run_cli("skill", "unknown", fail=True)
        self.assertFalse((self.tmp / ".local").exists())

    def test_brief_catalog_lists_names_and_skill_descriptions_only(self):
        self.env["PERSONAL_AGENT_LIFE_LIBRARY"] = str(self.tmp / "missing-library")
        catalog = load()
        library, sources, *skills = self.run_cli("list", "--brief").splitlines()
        self.assertEqual(library, "知识库 " + "、".join(catalog["knowledge_bases"]))
        self.assertEqual(sources, "平台 " + "、".join(catalog["sources"]))
        self.assertEqual(skills, [f"{name} {spec['description']}" for name, spec in catalog["skills"].items()])
        self.assertFalse(list(self.tmp.iterdir()))

    def test_platform_works_without_a_rental_task(self):
        records = json.loads((ROOT / "tests/fixtures/furniture.json").read_text(encoding="utf-8"))
        for record in records:
            result = self.run_json("source", "xiaohongshu", "validate", data=record)
            self.assertEqual(result["items"], record["items"])
        self.assertFalse((self.tmp / ".local").exists())

    def test_skill_entry_matches_catalog_and_requires_no_discovery_tree(self):
        expected = self.run_json("skill", "xhs-rent", "plan", "--brief")
        entry = ROOT / "skills" / "xhs-rent" / load()["skills"]["xhs-rent"]["entry"]
        self.assertEqual(self.run_json("plan", "--brief", script=entry), expected)
        for folder in ("skills", "sources", "core"):
            self.assertFalse([p for p in (ROOT / folder).rglob("*") if p.is_symlink()])

    def test_instruction_skills_print_their_own_guide_without_personal_data(self):
        self.env["PERSONAL_AGENT_LIFE_LIBRARY"] = str(self.tmp / "missing-library")
        catalog = self.run_json("list")
        for name in ("social-news", "thread-memory", "collect", "investigate", "wrap-up", "travel", "video-digest"):
            with self.subTest(skill=name):
                spec = catalog["skills"][name]
                guide = ROOT / "skills" / name / spec["guide"]
                self.assertEqual(spec["entry"], spec["guide"])
                self.assertLessEqual(set(spec.get("knowledge_bases", [])), catalog["knowledge_bases"].keys())
                expected = guide.read_text(encoding="utf-8")
                self.assertEqual(self.run_cli("skill", name, data={"action": "save"}), expected)
                self.assertEqual(self.run_cli("skill", name, "--help"), expected)
                self.run_cli("skill", name, "save", "--task", "demo", fail=True)
        self.assertFalse(list(self.tmp.iterdir()))

    def test_store_schema_and_skill_isolation(self):
        a = Store("watch", skill="books", schema="book/1", root=self.tmp)
        b = Store("watch", skill="furniture", schema="chair/1", root=self.tmp)
        event = {"schema": "book/1", "type": "seen"}
        a.update(lambda _: [event])
        self.assertEqual(b.read(), [])
        with self.assertRaises(ValueError):
            b.update(lambda _: [event])
        with self.assertRaises(ValueError):
            Store("watch", skill="../escape", schema="chair/1", root=self.tmp)
        b.delete()
        self.assertEqual(a.read(), [event])

    def test_blocked_source_does_not_prevent_another_source_or_manual_input(self):
        adapters = {s: (lambda r: r, {"LOGIN"}) for s in ("first", "second")}
        blocked = dict(source="first", via=["mcp"], status="blocked", error={"code": "LOGIN"})
        other = dict(source="second", via=["mcp"], status="ok", error=None)
        manual = dict(other, source="first", via=["manual"])
        rows = [blocked, other, manual]
        self.assertEqual(list(checked_results(rows, adapters)), rows)
        with self.assertRaises(ValueError):
            list(checked_results(rows + [dict(other, source="first")], adapters))

    def test_generic_routes_do_not_reuse_a_failed_backend(self):
        paths = {"tool": "one", "wrapper": "one", "screen": "two"}
        pref = {"price": ["tool", "wrapper", "screen"], "photo": ["screen"]}
        self.assertEqual(select_paths(["price"], paths, pref, paths),
                         ([("tool", ["price"], "screen")], []))
        self.assertEqual(select_paths(["price", "photo"], paths, pref, paths, failed=["tool"]),
                         ([("screen", ["price", "photo"], None)], []))
        self.assertEqual(select_paths(["photo"], paths, pref, paths, only="tool"), ([], ["photo"]))

    def test_explicit_home_overrides_the_default_workspace(self):
        cmd = ("skill", "xhs-rent")
        self.run_json(*cmd, "track", "--task", "demo", "--run", "default", data=[])
        self.assertTrue((self.tmp / ".local/share/personal-agent/default/xhs-rent").is_dir())
        self.env["PERSONAL_AGENT_HOME"] = str(self.tmp / "override")
        self.run_cli(*cmd, "view", "--task", "demo", fail=True)
        self.run_json(*cmd, "track", "--task", "demo", "--run", "new", data=[])
        self.assertEqual(self.run_json(*cmd, "view", "--task", "demo")["最近轮次"], "new")
        self.env.pop("PERSONAL_AGENT_HOME")
        self.assertEqual(self.run_json(*cmd, "view", "--task", "demo")["最近轮次"], "default")

    def test_local_references_in_skill_and_source_guides(self):
        for folder in ("skills", "sources"):
            for doc in (ROOT / folder).rglob("*.md"):
                for link in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                    if link.startswith(("https://", "http://", "#")):
                        continue
                    with self.subTest(doc=doc, link=link):
                        target = (doc.parent / link.split("#")[0]).resolve()
                        self.assertIn(ROOT, target.parents)
                        self.assertTrue(target.is_file(), str(target))

    def test_catalog_rejects_entry_outside_its_source(self):
        source = self.tmp / "sources/demo"
        source.mkdir(parents=True)
        (source / "hosts.md").touch()
        outside = self.tmp / "private.py"
        outside.touch()
        (source / "entry.py").symlink_to(outside)
        catalog = {"schema": "personal-agent/1", "skills": {},
                   "sources": {"demo": {"entry": "entry.py", "guide": "hosts.md"}}}
        (self.tmp / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
        with self.assertRaises(ValueError):
            load(self.tmp)


if __name__ == "__main__":
    unittest.main()
