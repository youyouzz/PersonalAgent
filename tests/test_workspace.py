"""Offline checks for the task-scoped JSONL store. Synthetic events in temporary directories only."""

import errno
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock


SCRIPTS = Path(__file__).resolve().parents[1] / "skills/xhs-rent/scripts"
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS.parents[2])]
from core import workspace as task_store
from tracking import open_store as Store
del sys.path[:2]

SECRET = "合成标记-0000"


def event(n, kind="observation", **extra):
    return {"schema": "rent-event/1", "type": kind, "id": f"e{n}", **extra}


def append(*events):
    return lambda current: current + list(events)


def child(code, *args, timeout=60):
    """Run a snippet in a fresh interpreter that imports the shared store and its skill binding."""
    prelude = ("import sys, pathlib\n"
               "sys.path[:0] = [sys.argv[1], str(pathlib.Path(sys.argv[1]).parents[2])]\n"
               "from core import workspace as task_store\n"
               "from tracking import open_store as Store\n")
    return subprocess.Popen([sys.executable, "-I", "-c", prelude + code, str(SCRIPTS), *args],
                            env=dict(os.environ))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "data"
        patcher = mock.patch.dict(os.environ, {"PERSONAL_AGENT_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def files(self, store):
        return sorted(os.listdir(store.path.parent))

    def assert_quiet(self, error):
        self.assertNotIn(SECRET, str(error))
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)


class RoundTripTest(Base):
    def test_read_missing_creates_nothing(self):
        store = Store("南山两房")
        self.assertEqual(store.path, self.home / "default" / "xhs-rent" / "南山两房.jsonl")
        self.assertEqual(store.read(), [])
        self.assertFalse(self.home.exists())
        self.home.mkdir()
        self.assertEqual(store.read(), [])
        self.assertEqual(os.listdir(self.home), [])

    def test_update_returns_what_read_sees(self):
        store = Store("t")
        first = event(1, note="南山\u2028第二段\n第三行\u0085", nested={"价格": [5400, 100.5, None, True]})
        self.assertEqual(store.update(append(first)), [first])
        seen = []
        result = store.update(lambda current: seen.append(list(current)) or current + [event(2)])
        self.assertEqual(seen, [[first]])
        self.assertEqual(result, [first, event(2)])
        self.assertEqual(store.read(), result)
        data = store.path.read_bytes()
        self.assertEqual(data.count(b"\n"), 2)
        self.assertIn("南山".encode(), data)
        self.assertEqual(self.files(store), [store.path.name])

    def test_empty_result_deletes_file_and_leaves_no_residue(self):
        store = Store("t")
        store.update(append(event(1)))
        self.assertEqual(store.update(lambda current: []), [])
        self.assertFalse(store.path.exists())
        self.assertEqual(self.files(store), [])
        self.assertEqual(store.read(), [])
        self.assertEqual(store.update(lambda current: []), [])

    def test_default_root_is_under_home(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp)}):
            del os.environ["PERSONAL_AGENT_HOME"]
            os.environ.pop("RENTAGENT_HOME", None)
            store = Store("t", profile="p")
            self.assertEqual(store.path, self.tmp / ".local/share/personal-agent/p/xhs-rent/t.jsonl")
            self.assertEqual(store.read(), [])
            self.assertFalse((self.tmp / ".local").exists())
            store.update(append(event(1)))
            self.assertEqual(store.read(), [event(1)])

    def test_private_permissions(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        store = Store("t")
        store.update(append(event(1)))
        mode = lambda path: stat.S_IMODE(os.stat(path).st_mode)
        for path in (self.home, store.path.parent.parent, store.path.parent):
            self.assertEqual(mode(path), 0o700)
        self.assertEqual(mode(store.path), 0o600)
        os.chmod(store.path.parent.parent, 0o755)
        store.update(append(event(2)))
        self.assertEqual(mode(store.path.parent.parent), 0o700)


class ValidationTest(Base):
    def test_rejects_unsafe_names(self):
        for bad in ("", ".", "..", "../x", "a/b", "/abs", ".hidden", "-rf", "a b", "a\x00b", "a\nb",
                    "Upper", "ａ", "南山。", "x" * 65, "~", "a.jsonl", None, 3, b"x"):
            with self.subTest(name=bad):
                self.assertRaises(ValueError, Store, bad)
                self.assertRaises(ValueError, Store, "ok", profile=bad)

    def test_accepts_safe_names(self):
        for good in ("南山两房", "task_01", "2026-12-租房", "a" * 64, "_x-"):
            with self.subTest(name=good):
                self.assertEqual(Store(good, profile=good).path.name, good + ".jsonl")

    def test_root_must_be_absolute(self):
        for bad in ("relative/dir", "/tmp/../etc"):
            with self.subTest(root=bad), mock.patch.dict(os.environ, {"PERSONAL_AGENT_HOME": bad}):
                self.assertRaises(ValueError, Store, "t")

    def test_rejects_invalid_events_without_writing(self):
        store = Store("t")
        store.update(append(event(1)))
        before = store.path.read_bytes()
        base = {"schema": "rent-event/1", "type": "x", "note": SECRET}
        cases = (None, "not a list", (base,), [None], [{}], [{"type": "x", "note": SECRET}],
                 [{**base, "schema": "rent-event/2"}], [{**base, "type": 3}],
                 [{**base, "v": {1, 2}}], [{**base, 1: "int key"}], [{**base, "v": (1, 2)}],
                 [{**base, "v": float("nan")}], [{**base, "v": "\ud800"}], [base, ["x"]])
        for bad in cases:
            with self.subTest(case=repr(bad)[:40]):
                with self.assertRaises(ValueError) as caught:
                    store.update(lambda current, bad=bad: bad)
                self.assert_quiet(caught.exception)
                self.assertEqual(store.path.read_bytes(), before)
                self.assertEqual(self.files(store), [store.path.name])
        self.assertRaises(ValueError, store.update, "not callable")


class CorruptionTest(Base):
    def test_corrupt_files_raise_without_quoting_contents(self):
        good = b'{"schema":"rent-event/1","type":"x"}\n'
        secret = SECRET.encode()
        cases = {
            "empty": b"",
            "truncated": good[:-1],
            "cut json": b'{"schema":"rent-event/1","type":"x","n":"' + secret + b'"\n',
            "array": b'["' + secret + b'"]\n',
            "no schema": b'{"type":"x","n":"' + secret + b'"}\n',
            "old schema": b'{"schema":"rent-event/0","type":"x"}\n',
            "type not str": b'{"schema":"rent-event/1","type":1}\n',
            "blank line": good + b"\n" + good,
            "bad utf-8": b"\xff" + secret + b"\n",
            "nan": b'{"schema":"rent-event/1","type":"x","v":NaN}\n',
            "bom": b"\xef\xbb\xbf" + good,
        }
        store = Store("t")
        for name, data in cases.items():
            with self.subTest(case=name):
                store.update(append(event(1)))
                store.path.write_bytes(data)
                for call in (store.read, lambda: store.update(append(event(2)))):
                    with self.assertRaises(ValueError) as caught:
                        call()
                    self.assert_quiet(caught.exception)
                    self.assertEqual(store.path.read_bytes(), data)
                store.delete()
                self.assertEqual(self.files(store), [])

    def test_delete_on_missing_task_creates_nothing(self):
        Store("t").delete()
        self.assertFalse(self.home.exists())


class AtomicityTest(Base):
    def setUp(self):
        super().setUp()
        self.store = Store("t")
        self.store.update(append(event(1)))
        self.before = self.store.path.read_bytes()

    def assert_unchanged(self):
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertEqual(self.files(self.store), [self.store.path.name])

    def test_failed_sync_keeps_previous_version(self):
        with mock.patch.object(task_store, "_sync", side_effect=OSError(errno.EIO, "injected")):
            self.assertRaises(OSError, self.store.update, append(event(2, note=SECRET)))
        self.assert_unchanged()

    def test_failed_replace_keeps_previous_version(self):
        with mock.patch("os.replace", side_effect=OSError(errno.ENOSPC, "injected")):
            self.assertRaises(OSError, self.store.update, append(event(2, note=SECRET)))
        self.assert_unchanged()

    def test_failed_delete_keeps_previous_version(self):
        with mock.patch("os.unlink", side_effect=OSError(errno.EIO, "injected")):
            self.assertRaises(OSError, self.store.update, lambda current: [])
        self.assertEqual(self.store.path.read_bytes(), self.before)

    def test_transform_error_propagates_and_releases_lock(self):
        class Boom(Exception):
            pass

        def explode(current):
            raise Boom()

        self.assertRaises(Boom, self.store.update, explode)
        self.assert_unchanged()
        self.assertEqual(self.store.update(append(event(2))), [event(1), event(2)])

    def test_killed_writer_leaves_previous_version_and_next_write_cleans_up(self):
        code = ("import os\n"
                "task_store._sync = lambda fd: os._exit(17)\n"
                "Store('t').update(lambda c: c + [{'schema': 'rent-event/1', 'type': 'x', 'n': sys.argv[2]}])\n")
        proc = child(code, SECRET)
        self.assertEqual(proc.wait(60), 17)
        leftovers = [name for name in self.files(self.store) if name != self.store.path.name]
        self.assertTrue(leftovers)
        self.assertEqual(self.store.read(), [event(1)])
        self.assertEqual(self.store.update(append(event(3))), [event(1), event(3)])
        self.assertEqual(self.files(self.store), [self.store.path.name])
        self.assertNotIn(SECRET.encode(), self.store.path.read_bytes())


class ConcurrencyTest(Base):
    def test_busy_task_fails_fast_while_others_proceed(self):
        store = Store("甲")
        store.update(append(event(1)))
        entered, release, results = threading.Event(), threading.Event(), []

        def slow(current):
            entered.set()
            release.wait(10)
            return current + [event(2)]

        thread = threading.Thread(target=lambda: results.append(store.update(slow)))
        thread.start()
        self.assertTrue(entered.wait(10))
        try:
            started = time.monotonic()
            self.assertRaises(BlockingIOError, Store("甲").update, append(event(9)))
            self.assertRaises(BlockingIOError, Store("甲").delete)
            self.assertLess(time.monotonic() - started, 2)
            self.assertEqual(Store("甲").read(), [event(1)])
            self.assertEqual(Store("乙").update(append(event(5))), [event(5)])
            self.assertEqual(Store("甲", profile="other").update(append(event(6))), [event(6)])
        finally:
            release.set()
            thread.join(10)
        self.assertEqual(results, [[event(1), event(2)]])
        self.assertEqual(store.read(), [event(1), event(2)])
        self.assertEqual(self.files(store), sorted(["甲.jsonl", "乙.jsonl"]))

    def test_nested_update_of_same_task_is_busy(self):
        store, errors = Store("t"), []

        def nested(current):
            try:
                store.update(append(event(9)))
            except BlockingIOError as error:
                errors.append(error)
            return current + [event(1)]

        self.assertEqual(store.update(nested), [event(1)])
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], OSError)

    def test_processes_do_not_lose_updates(self):
        code = ("import time\n"
                "store = Store('并发')\n"
                "def add(n):\n"
                "    def transform(current):\n"
                "        time.sleep(0.005)\n"
                "        return current + [{'schema': 'rent-event/1', 'type': 'x', 'id': '%s-%d' % (sys.argv[2], n)}]\n"
                "    return transform\n"
                "for n in range(5):\n"
                "    while True:\n"
                "        try:\n"
                "            store.update(add(n))\n"
                "            break\n"
                "        except BlockingIOError:\n"
                "            time.sleep(0.001)\n")
        procs = [child(code, f"w{i}") for i in range(4)]
        self.assertEqual([proc.wait(60) for proc in procs], [0] * 4)
        store = Store("并发")
        ids = sorted(item["id"] for item in store.read())
        self.assertEqual(ids, sorted(f"w{i}-{n}" for i in range(4) for n in range(5)))
        self.assertEqual(self.files(store), [store.path.name])


class IsolationTest(Base):
    def test_tasks_and_profiles_are_separate(self):
        stores = {"a": Store("甲"), "b": Store("乙"), "c": Store("甲", profile="family")}
        for name, store in stores.items():
            store.update(append(event(name)))
        self.assertEqual(len({store.path for store in stores.values()}), 3)
        stores["a"].update(lambda current: [])
        self.assertEqual(stores["a"].read(), [])
        self.assertEqual(stores["b"].read(), [event("b")])
        self.assertEqual(stores["c"].read(), [event("c")])
        stores["b"].delete()
        self.assertEqual(stores["c"].read(), [event("c")])


class SymlinkTest(Base):
    def setUp(self):
        super().setUp()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        self.victim = self.outside / "victim.jsonl"
        self.victim.write_bytes(b'{"schema":"rent-event/1","type":"keep"}\n')

    def assert_outside_untouched(self):
        self.assertEqual(os.listdir(self.outside), ["victim.jsonl"])
        self.assertEqual(self.victim.read_bytes(), b'{"schema":"rent-event/1","type":"keep"}\n')

    def test_task_file_symlink_is_refused(self):
        store = Store("t")
        store.update(append(event(1)))
        store.path.unlink()
        store.path.symlink_to(self.victim)
        self.assertRaises(OSError, store.read)
        self.assertRaises(OSError, store.update, append(event(2)))
        self.assert_outside_untouched()
        store.delete()
        self.assertFalse(os.path.lexists(store.path))
        self.assert_outside_untouched()

    def test_directory_symlinks_are_refused(self):
        (self.home / "p1").mkdir(parents=True)
        (self.home / "p1" / "xhs-rent").symlink_to(self.outside, target_is_directory=True)
        (self.home / "p2").symlink_to(self.outside, target_is_directory=True)
        for profile in ("p1", "p2"):
            with self.subTest(profile=profile):
                store = Store("victim", profile=profile)
                self.assertRaises(OSError, store.read)
                self.assertRaises(OSError, store.update, append(event(1)))
                self.assertRaises(OSError, store.delete)
                self.assert_outside_untouched()

    def test_lock_symlink_is_refused(self):
        store = Store("t")
        store.update(append(event(1)))
        (store.path.parent / store._lockname).symlink_to(self.victim)
        self.assertRaises(OSError, store.update, append(event(2)))
        self.assertEqual(store.read(), [event(1)])
        self.assert_outside_untouched()

    def test_special_files_are_refused_without_blocking(self):
        store = Store("t")
        store.update(lambda current: [])
        os.mkfifo(store.path)
        self.assertRaises(OSError, store.read)
        self.assertRaises(OSError, store.update, append(event(1)))
        store.path.unlink()
        store.path.mkdir()
        self.assertRaises(OSError, store.read)
        self.assertRaises(OSError, store.update, append(event(1)))


if __name__ == "__main__":
    unittest.main()
