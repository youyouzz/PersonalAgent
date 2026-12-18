"""Checks for the repository API, isolated profiles and portable skill bundles."""

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.catalog import bundle, load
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
        self.env.pop("RENTAGENT_HOME", None)

    def run_json(self, *args, script=ROOT / "agent.py", data=None, fail=False):
        proc = subprocess.run([sys.executable, "-B", str(script), *args],
                              input=json.dumps(data) if data is not None else "",
                              cwd=self.tmp, env=self.env, capture_output=True, timeout=10, text=True)
        if fail:
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("Traceback", proc.stderr)
            self.assertEqual(proc.stdout, "")
            return
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_catalog_and_unregistered_paths(self):
        catalog = self.run_json("list")
        self.assertEqual(catalog["skills"]["xhs-rent"]["sources"], ["xiaohongshu"])
        self.assertIn("read", catalog["sources"]["xiaohongshu"]["actions"])
        self.run_json("source", "../skills/xhs-rent", fail=True)
        self.run_json("skill", "unknown", fail=True)
        self.assertFalse((self.tmp / ".local").exists())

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

    def test_existing_workspace_and_explicit_home_precedence(self):
        legacy = self.tmp / ".local/share/rentagent"
        self.env["RENTAGENT_HOME"] = str(legacy)
        cmd = ("skill", "xhs-rent")
        self.run_json(*cmd, "track", "--task", "demo", "--run", "legacy", data=[])
        self.env.pop("RENTAGENT_HOME")
        self.assertEqual(self.run_json(*cmd, "view", "--task", "demo")["最近轮次"], "legacy")
        self.env["RENTAGENT_HOME"] = str(legacy)
        self.env["PERSONAL_AGENT_HOME"] = str(self.tmp / "override")
        self.run_json(*cmd, "view", "--task", "demo", fail=True)
        self.run_json(*cmd, "track", "--task", "demo", "--run", "new", data=[])
        self.assertEqual(self.run_json(*cmd, "view", "--task", "demo")["最近轮次"], "new")
        self.env.pop("PERSONAL_AGENT_HOME")
        self.assertEqual(self.run_json(*cmd, "view", "--task", "demo")["最近轮次"], "legacy")

    def test_standalone_bundle_runs_after_checkout_is_removed(self):
        root = self.tmp / "checkout"
        for folder in ("core", "sources", "skills"):
            shutil.copytree(ROOT / folder, root / folder, symlinks=True)
        for file in ("catalog.json", "agent.py"):
            shutil.copy(ROOT / file, root)
        cli = root / "agent.py"
        first = self.run_json("pack", "xhs-rent", script=cli)
        self.assertEqual(self.run_json("pack", "xhs-rent", script=cli), first)
        with zipfile.ZipFile(first["path"]) as z:
            self.assertFalse(any(stat.S_ISLNK(entry.external_attr >> 16) for entry in z.infolist()))
            self.assertIn("xhs-rent/scripts/sources/xiaohongshu/hosts.md", z.namelist())
            self.assertFalse(any(f.endswith(".jsonl") for f in z.namelist()))
            z.extractall(self.tmp)
        shutil.rmtree(root)
        scripts = self.tmp / "xhs-rent/scripts"
        route = self.run_json("route", "--action", "search", "--query", "沙发",
                              "--have", "host.browser", script=scripts / "sources/xiaohongshu/xhs_source.py")
        self.assertEqual(route["steps"][0]["via"], "host.browser")
        run = self.run_json("track", "--task", "demo", "--run", "first",
                            data=[], script=scripts / "search.py")
        self.assertEqual(run["轮次"], "first")

    def test_bundle_rejects_external_links(self):
        folder = self.tmp / "checkout"
        for sub in ("core", "sources", "skills"):
            shutil.copytree(ROOT / sub, folder / sub, symlinks=True)
        shutil.copy(ROOT / "catalog.json", folder)
        outside = self.tmp / "private.py"
        outside.write_text("# synthetic data")
        (folder / "skills/xhs-rent/scripts/leak.py").symlink_to(outside)
        with self.assertRaises(ValueError):
            bundle(load(folder), "xhs-rent", folder)
        self.assertFalse((folder / "dist/xhs-rent.zip").exists())


if __name__ == "__main__":
    unittest.main()
