import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from omega_agent_tools.orchestrator import main


class LearningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "example"
        env = patch.dict(os.environ, ZENITH_LEARN_HOME=tmp.name, ZENITH_SKILLS_MODULE="")
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *args, project="demo"):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["learn", "--project", project, *args]), 0)
        return out.getvalue() if args[0] == "draft" else json.loads(out.getvalue())

    @patch("omega_agent_tools.learning.urlopen")
    def test_local_first(self, http):
        (self.root / "SKILL.md").write_text("audio")
        self.assertTrue(self.run_cli("find", "audio", "--root", str(self.root), "--public")["local"])
        self.run_cli("find", "missing", "--root", str(self.root))
        http.assert_not_called()

    @patch("omega_agent_tools.learning.urlopen")
    def test_remote(self, http):
        http.return_value.__enter__.return_value.read.side_effect = [
            b'{"skills":[{"id":"a/b"}]}', b'{"items":[{"full_name":"c/d"}]}']
        result = self.run_cli("find", "audio", "--root", str(self.root), "--public")
        self.assertEqual(result["untrusted_candidates"], {"skills": ["a/b"], "github": ["c/d"]})

    @patch("omega_agent_tools.learning.urlopen")
    @patch("omega_agent_tools.learning.subprocess.run")
    def test_official_skills_module(self, run, http):
        os.environ["ZENITH_SKILLS_MODULE"] = "/opt/skills/dist/index.mjs"
        run.return_value.stdout = b'["example/repo@audio"]'
        http.return_value.__enter__.return_value.read.return_value = b'{"items":[]}'
        data = self.run_cli("find", "audio production", "--root", str(self.root), "--public")
        self.assertEqual(run.call_args.args[0][-1], "audio production")
        self.assertEqual(data["untrusted_candidates"]["skills"], ["example/repo@audio"])

    @patch.dict(os.environ, ZENITH_RURI_MODEL="model", ZENITH_MEM0_PYTHON="mem-python")
    @patch("omega_agent_tools.orchestrator.subprocess.run")
    def test_mem0_worker(self, run):
        run.return_value.returncode = 0
        self.assertEqual(main(["mem0", "--project", "demo", "list"]), 0)
        self.assertEqual(run.call_args.args[0][:2], ["mem-python", "-I"])

    def test_mem0(self):
        self.file.write_text('{"results":[{"id":"one","memory":"ok"}]}')
        self.run_cli("import-mem0", "mix", str(self.file), "one")
        self.assertEqual(self.run_cli("show", "mix")["latest_memory_candidate"]["body"], "ok")
        self.assertFalse(self.run_cli("show", "mix", project="other")["recent"])

    def test_curate(self):
        for body in ("a", "a", "b"):
            self.run_cli("memory", "mix", body)
        self.assertEqual(len(self.run_cli("curate", "mix")["review_only"]), 2)
        self.assertEqual(len(self.run_cli("show", "mix")["recent"]), 3)

    def test_gate(self):
        for action in [("draft", "mix"), ("pass", "mix", "ok", "--proof", str(self.file))]:
            with self.assertRaises(SystemExit):
                self.run_cli(*action)
        self.run_cli("fail", "mix", "missing input")
        self.assertEqual(self.run_cli("show", "mix")["last_failure"], "missing input")

    def test_proposal(self):
        for n in range(5):
            self.file.write_text(str(n))
            args = ("pass", "mix", "check audio", "--proof", str(self.file), "--change", str(n % 2))
            self.run_cli(*args)
        with self.assertRaises(SystemExit):
            self.run_cli(*args)
        self.assertIn("check audio", self.run_cli("draft", "mix"))
        self.run_cli("fail", "mix", "regression")
        with self.assertRaises(SystemExit):
            self.run_cli("draft", "mix")
