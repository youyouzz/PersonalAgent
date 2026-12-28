"""Offline project memory tests. Never open the real project store or T3 chats."""

from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/thread-memory/scripts/memory.py"
spec = importlib.util.spec_from_file_location("thread_memory", SCRIPT)
memory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(memory)


def batch(thread="a", start=-1, stop=4, at="2026-01-02T12:00:00Z", **overrides):
    result = dict(projectId="demo", threadId=thread, afterPosition=start, throughPosition=stop,
                  updatedAt=at, complete=True, changes=[
                      dict(key="格式", kind="decisions", summary="使用 Markdown", position=stop, at=at)
                  ])
    result.update(overrides)
    return result


class ThreadMemoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = memory.storage(self.root)
        self.assertEqual(self.store.read(), [])
        self.assertFalse(self.store.path.exists())
        memory.initialize(self.store, "demo", "2026-01-02T16:00:00+08:00")

    def state(self):
        return memory.state_of(self.store.read())

    def startup(self, root):
        stdout = io.StringIO()
        with patch.object(memory, "ROOT", root), patch.object(
            memory.sys, "argv", ["memory.py", "startup", "--project", "demo"]
        ), redirect_stdout(stdout):
            memory.main()
        self.assertLessEqual(len(stdout.getvalue()), memory.STARTUP_CHARS)
        return json.loads(stdout.getvalue())

    def test_startup_read_only_and_scoped(self):
        fresh = self.root / "fresh"
        self.assertEqual(self.startup(fresh), {"initialized": False})
        self.assertFalse(fresh.exists())
        self.assertEqual(self.startup(self.root)["total"], 0)
        memory.apply_batch(self.store, batch())
        before = self.state()
        with self.assertRaisesRegex(ValueError, "项目不匹配"):
            memory.startup_index(before, "other")
        self.assertEqual(self.startup(self.root), {
            "total": 1, "truncated": False,
            "topics": {"preferences": [], "decisions": ["格式"], "ongoing": [], "lessons": []}
        })
        self.assertEqual(self.state(), before)

    def test_startup_bounds_each_category_gets_recent_topics(self):
        data = batch()
        data["changes"] = [
            dict(key=f"{kind}-{n}", kind=kind, position=4,
                 summary="不应出现在启动索引里", at=f"2026-01-02T11:{n:02d}:00Z")
            for kind in memory.KINDS for n in range(60)
        ]
        memory.apply_batch(self.store, data)
        view = self.startup(self.root)
        self.assertTrue(view["truncated"])
        self.assertEqual(view["total"], 240)
        for kind, keys in view["topics"].items():
            self.assertEqual(keys[0], f"{kind}-59")
            self.assertNotIn(f"{kind}-0", keys)
        self.assertEqual(len(memory.query(self.state(), ["-0"])), 4)

    def test_search_and_empty_checkpoint(self):
        memory.apply_batch(self.store, batch())
        memory.apply_batch(self.store, batch(start=4, stop=6, changes=[]))
        state = self.state()
        self.assertEqual(state["cursors"]["a"]["position"], 6)
        self.assertEqual(memory.query(state, ["文档", "markdown"])[0]["position"], 4)
        self.assertFalse(memory.query(state, [], "ongoing"))
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.store.path.parent.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(ValueError):
            memory.initialize(self.store, "other", "2026-01-01T00:00:00Z")

    def test_incomplete_stale_and_wrong_project_cannot_advance(self):
        memory.apply_batch(self.store, batch())
        original = self.state()
        for change in (dict(complete=False), dict(projectId="other"), dict(afterPosition=-1),
                       dict(throughPosition=3), dict(threadId="../bad"), dict(raw="unexpected")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                memory.apply_batch(self.store, batch(start=4, stop=7, **change))
            self.assertEqual(self.state(), original)

    def test_atomic_validation_and_redaction(self):
        original = self.state()
        for bad in (dict(summary="https://example.com"), dict(summary="someone@example.com"),
                    dict(summary="token=example"), dict(summary="原文\n第二行"), dict(key="12345678901"),
                    dict(position=8), dict(at="2026-01-02T07:59:59Z"), dict(at="2026-01-02T13:00:00Z"),
                    dict(kind="unknown"), dict(summary="字" * 181), dict(text="原始材料")):
            data = batch()
            data["changes"].append(dict(data["changes"][0], **bad))
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                memory.apply_batch(self.store, data)
            self.assertEqual(self.state(), original)

    def test_update_and_retire_across_threads_out_of_order(self):
        memory.apply_batch(self.store, batch())
        newer = batch("b", at="2026-01-02T13:00:00Z")
        newer["changes"][0]["summary"] = "统一纯文本"
        memory.apply_batch(self.store, newer)
        memory.apply_batch(self.store, batch("c"))
        self.assertEqual([r["summary"] for r in memory.query(self.state(), [])], ["统一纯文本"])
        retired = batch("b", 4, 7, "2026-01-02T14:00:00Z")
        retired["changes"][0].pop("summary")
        retired["changes"][0]["kind"] = "retired"
        memory.apply_batch(self.store, retired)
        memory.apply_batch(self.store, batch("d"))
        self.assertFalse(memory.query(self.state(), []))
        self.assertEqual(self.startup(self.root)["total"], 0)
        self.assertNotIn("统一纯文本", self.store.path.read_text(encoding="utf-8"))
        self.assertEqual(len(self.state()["cursors"]), 4)

    def test_reject_private_symlink(self):
        other = self.root / "other"
        other.mkdir()
        (other / ".private").symlink_to(self.root / ".private")
        with self.assertRaises(ValueError):
            memory.storage(other)
