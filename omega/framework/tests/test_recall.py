import unittest, contextlib, io, sqlite3, json, tempfile
from pathlib import Path
from omega_agent_tools.retrieval import local
from omega_agent_tools.orchestrator import main
from omega_agent_tools.harness.z7 import build

FIXTURE = Path(__file__).resolve().parents[1] / "evals" / "passages.json"


class Recall(unittest.TestCase):
    def setUp(self):
        self.rows = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        local.index(self.db, "demo", self.rows)

    def test_boundaries(self):
        local.index(
            self.db, "other", [dict(ref="leak", episode=0, kind="canon", text="封筒")]
        )
        for cutoff, expected in [
            (2, set()),
            (3, {"C1"}),
            (4, {"C1", "S1"}),
            (5, {"C1", "C2", "S1"}),
        ]:
            hits = local.search(self.db, "demo", "封筒", cutoff, ["canon", "save"])
            self.assertEqual({h["ref"] for h in hits}, expected)
        self.assertEqual(
            local.search(self.db, "demo", "封筒", 1, ["if"])[0]["ref"], "I1"
        )

    def test_update(self):
        self.assertEqual(local.index(self.db, "demo", self.rows)["unchanged"], 8)
        self.rows[0]["text"] = "置換"
        self.assertEqual(local.index(self.db, "demo", self.rows)["indexed"], 1)
        self.assertFalse(local.search(self.db, "demo", "歯擦音", 0, ["reference"]))

    def test_atomic(self):
        with self.assertRaises(ValueError):
            local.index(self.db, "demo", [self.rows[0], self.rows[0]])
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM evidence").fetchone()[0], 8
        )

    def test_incompatible(self):
        class E:
            key = "test"

        with self.assertRaisesRegex(ValueError, "Re-index"):
            local.search(self.db, "demo", "歌", 3, ["reference"], encoder=E())

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(
            io.StringIO()
        ), contextlib.redirect_stderr(io.StringIO()):
            args = ["--project", "demo", "--db", str(Path(tmp) / "index.db")]
            task = Path(tmp) / "task.json"
            self.assertEqual(main(["recall", "index", str(FIXTURE), *args]), 0)
            cmd = [
                "/recall",
                "search",
                "封筒",
                "--through",
                "3",
                "--plugin",
                "fiction",
                "--z7-out",
                str(task),
                *args,
            ]
            self.assertEqual(main(cmd), 0)
            self.assertEqual(main(cmd), 2)
            packed, stats = build(
                json.loads(task.read_text(encoding="utf8")), count=len
            )
            self.assertEqual(stats["kept"], ["C1"])
            self.assertNotIn("司書", packed)

    def test_nfkc(self):
        self.assertEqual(local.tokens("ＰＹＴＨＯＮ"), local.tokens("python"))
