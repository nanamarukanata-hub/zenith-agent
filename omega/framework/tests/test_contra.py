import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from omega_agent_tools.contra import audit


class ContraTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def note(self, name, value, extra=""):
        path = self.root / (name + ".md")
        path.write_text(f"---\nkey: cost\nclaim: {value}\n{extra}\n---\n", encoding="utf8")
        return path

    def test_numeric_and_date(self):
        p = self.note("old", "32K", "checked: 2025-01-01")
        before = p.read_bytes()
        self.note("new", "112.5K")
        report = audit(self.root, today=date(2025, 4, 1))
        self.assertEqual([i["kind"] for i in report["issues"]], ["stale", "numeric-change"])
        self.assertEqual(p.read_bytes(), before)

    def test_assumptions(self):
        self.note("alpha", "free", "assumption: trial")
        self.note("beta", "paid")
        self.assertEqual(audit(self.root)["issues"][0]["kind"], "check-assumptions")

    def test_invalid_and_hidden(self):
        self.note("bad", "[")
        self.note(".private", "hidden")
        report = audit(self.root)
        self.assertEqual(report["skipped"], ["bad.md"])
        self.assertEqual(report["claims"], 0)

    def test_scope(self):
        row = dict(work="a", world="if", key="x", value="a", verified=True, source="s")
        data = [dict(row, **{"from": 1, "until": 4}), dict(row, **{"from": 3, "value": "b"}),
                dict(row, **{"from": 1, "verified": False}), dict(row, **{"from": 1, "world": "other"})]
        (self.root / "ledger.md").write_text("```zenith-canon\n" + json.dumps(data) + "\n```")
        self.assertEqual(audit(self.root)["claims"], 0)
        self.assertEqual(audit(self.root, "a", "if", 2)["claims"], 1)
        self.assertEqual(audit(self.root, "a", "if", 3)["issues"][0]["kind"], "conflict")
        self.assertFalse(audit(self.root, "a", "if", 4)["issues"])

    def test_snapshot_and_ghost(self):
        from omega_agent_tools.contra import snapshot
        self.note("old", "free", "checked: 2025-01-01")
        self.note("recent", "paid", "checked: 2025-03-01")
        report = audit(self.root, today=date(2025, 3, 2))
        path = self.root / "review"
        snapshot(report, path)
        self.assertIn("old.md", (path / "GHOST.md").read_text(encoding="utf8"))
        with self.assertRaises(FileExistsError):
            snapshot(report, path)
