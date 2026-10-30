"""Locally added VM operator cases not covered by the PR suite.

Kept in a separate file so the upstream PR test files stay pristine:
real-git execution, write/read content roundtrip, extra pattern denials.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from muse_bridge import vm_operator as operator
from muse_bridge.vm_courier import CourierError

TASK_ID = "0123456789abcdef"


def make_args(home: Path, workspace: Path, **overrides) -> argparse.Namespace:
    values = {
        "home": home, "workspace": workspace, "task_id": TASK_ID,
        "action": "read_file", "path": None, "content_file": None,
        "test_pattern": "test_muse_vm_courier.py", "overwrite": False,
        "execute": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class OperatorLocalTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.home = base / "state"
        inbox = self.home / "inbox"
        inbox.mkdir(parents=True)
        os.chmod(self.home, 0o700)
        (inbox / (TASK_ID + ".json")).write_text(json.dumps({
            "task_id": TASK_ID, "repo": "hermes-agent",
            "instruction": "test fixture",
        }), encoding="utf-8")
        self.ws = base / "ws"
        (self.ws / "muse_bridge").mkdir(parents=True)
        (self.ws / "muse_bridge" / "vm_courier.py").write_text("# marker\n")
        (self.ws / "tests").mkdir()
        self.content = base / "content.txt"
        self.content.write_text("roundtrip content\n", encoding="utf-8")

    def test_write_read_roundtrip_content(self):
        operator.execute(make_args(self.home, self.ws, action="write_file",
                                   path="new.txt",
                                   content_file=self.content,
                                   execute=True))
        result = operator.execute(make_args(self.home, self.ws,
                                            path="new.txt"))
        self.assertIn("roundtrip content", result)

    def test_git_status_executes_real_git(self):
        subprocess.run(["git", "init", "-q"], cwd=self.ws, check=True)
        (self.ws / "untracked.txt").write_text("x\n", encoding="utf-8")
        result = operator.execute(make_args(self.home, self.ws,
                                            action="git_status"))
        self.assertIn("return_code=0", result)
        self.assertIn("untracked.txt", result)

    def test_run_tests_pattern_variants_denied(self):
        for bad in ("evil.py", "../test_x.py", "test_x", "test-x.py",
                    "test_*.py"):
            with self.subTest(pattern=bad):
                with self.assertRaises(CourierError):
                    operator.execute(make_args(self.home, self.ws,
                                               action="run_tests",
                                               test_pattern=bad,
                                               execute=True))


if __name__ == "__main__":
    unittest.main()
