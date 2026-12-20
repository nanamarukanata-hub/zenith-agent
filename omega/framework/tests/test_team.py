import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from omega_agent_tools import team


class TeamTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "repo"
        self.root.mkdir()
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)
        git("init", "-q")
        (self.root / "tests").mkdir()
        (self.root / "tests/test_demo.py").write_text(
            "import unittest\nclass Check(unittest.TestCase):\n"
            "    def test_result(self):\n        import demo\n        self.assertTrue(demo.ok)\n")
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=demo@example.invalid", "commit", "-qm", "base")
        self.args = SimpleNamespace(task="fix", agent="codex", reviewer="codex",
                                    calls=6, retries=1, timeout=60)

    def run_case(self, kind, writer, verdict="PASS"):
        folder, state = team.new_run(self.root, kind, 2)
        self.folder = folder
        self.state = state
        def run(stage, prompt, cwd, timeout):
            if stage.mode == "edit":
                writer(cwd, state["attempts"])
            return SimpleNamespace(status="ok", returncode=0, truncated=False, output=verdict)
        team.workflow(folder, state, self.args, run)
        return json.loads((folder / "status.json").read_text())

    def test_retry_then_accept(self):
        (self.root / "demo.py").write_text("user change")
        result = self.run_case("dev", lambda cwd, i: (cwd / "demo.py").write_text(
            "ok = False" if i == 1 else "ok = True"))
        self.assertEqual(result["checks"], [False, True])
        self.assertEqual(result["phase"], "awaiting-human-review")
        self.assertEqual((self.root / "demo.py").read_text(), "user change")
        self.assertNotIn("user change", str(result))

    def test_explicit_verdict(self):
        with self.assertRaisesRegex(ValueError, "no progress"):
            self.run_case("studio", lambda cwd, i: (cwd / "draft.md").write_text("story"), "not PASS")

    def test_budget(self):
        self.args.calls = 2
        with self.assertRaisesRegex(ValueError, "budget"):
            self.run_case("research", lambda cwd, i: self.fail())

    def test_protected(self):
        with self.assertRaisesRegex(ValueError, "protected"):
            self.run_case("studio", lambda cwd, i: (cwd / ".env").touch())

    def test_preview(self):
        with patch.object(team, "new_run", side_effect=AssertionError):
            self.assertEqual(team.main(["/studio", "draft"]), 0)

    def test_research(self):
        result = self.run_case("research", lambda cwd, i: (cwd / "sources.md").write_text("ref"))
        self.assertEqual(result["calls"], 4)
        self.assertTrue(result["files"]["sources.md"])

    def test_local_tools(self):
        from omega_agent_tools.workspace import evidence, skills
        folder = self.root / "demo"
        folder.mkdir()
        file = folder / "SKILL.md"
        file.write_text("---\ndescription: 日本語の小説執筆\n---", encoding="utf8")
        self.assertEqual(skills(self.root, "小説")[0][1], "demo")
        self.assertEqual(evidence(file)["bytes"], file.stat().st_size)

    def test_relative_skills_root(self):
        from omega_agent_tools.workspace import skills
        folder = self.root / "using-git-worktrees"
        folder.mkdir()
        (folder / "SKILL.md").write_text("demo")
        self.assertEqual(skills(folder / "..", "worktree")[0][1], folder.name)

    def test_staged_change_blocked(self):
        def stage(cwd, attempt):
            (cwd / "note.md").write_text("draft")
            subprocess.run(["git", "add", "note.md"], cwd=cwd, check=True)
        with self.assertRaisesRegex(ValueError, "staged changes"):
            self.run_case("studio", stage)
