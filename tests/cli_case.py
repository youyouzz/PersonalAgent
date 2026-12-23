"""Run Python CLIs in a temporary home outside the repository."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CliTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "private"
        self.env = {**os.environ, "PERSONAL_AGENT_HOME": str(self.home)}

    def command_json(self, *args, stdin, expected=0, timeout=10):
        """Use expected=None to accept any failure and return its diagnostic."""
        env = {**self.env, "HOME": str(self.tmp), "PYTHONPATH": "", "PYTHONNOUSERSITE": "1"}
        p = subprocess.run([sys.executable, "-B", *args], cwd=self.tmp, env=env, input=stdin,
                           capture_output=True, text=True, timeout=timeout)
        self.assertNotIn("Traceback", p.stderr, p.stderr)
        if expected is None:
            self.assertNotEqual(p.returncode, 0, p.stdout)
        else:
            self.assertEqual(p.returncode, expected, p.stderr)
        if p.returncode:
            self.assertFalse(p.stdout)
            return p.stderr if expected is None else None
        return json.loads(p.stdout)
