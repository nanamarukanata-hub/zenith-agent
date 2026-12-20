from omega_agent_tools.harness.z7 import ROOT, load, gate, build, sha, dump
import unittest


class Tests(unittest.TestCase):
    def setUp(self):
        self.t = load(ROOT / "task.json")
        self.t["tools"] = ["read", "delete", "publish"]

    def pack(self, **kw):
        return build(self.t, count=len, **kw)

    def test_matrix(self):
        for profile in load(ROOT / "profiles.json"):
            for path in (ROOT / "plugins").glob("*.json"):
                self.t["plugin"] = path.stem
                s, _ = self.pack(model=profile)
                self.assertIn(self.t["goal"], s)
                self.assertNotIn("publish", s)

    def test_pin(self):
        self.t["sources"][0]["text"] = "X" * 2000
        with self.assertRaises(ValueError):
            self.pack()

    def test_omit(self):
        self.t["sources"].append(dict(id="S2", text="log" * 1800))
        s, m = self.pack()
        self.assertEqual(m["omitted"], ["S2"])
        self.assertIn("駅員", s)

    def test_alias(self):
        self.t["sources"].append(dict(id="S2", text=self.t["sources"][0]["text"]))
        self.assertEqual(self.pack()[1]["aliases"], {"S2": "S1"})

    def test_review(self):
        s, _ = self.pack(review="sample")
        self.assertIn('"tools":[]', s)
        self.assertIn("sample", s)

    def test_gate(self):
        v = dict(
            task=sha(dump(self.t)),
            sha256=sha("answer"),
            checks=[
                {"criterion": c, "pass": True, "evidence": "line 1"}
                for c in self.t["accept"]
            ],
        )
        gate(self.t, "answer", v)
        with self.assertRaises(ValueError):
            gate(self.t, "changed", v)
        v["checks"].pop()
        with self.assertRaises(ValueError):
            gate(self.t, "answer", v)

    def test_bound(self):
        with self.assertRaises(ValueError):
            self.pack(budget=4)


class Integration(unittest.TestCase):
    def test_large_input_bounded(self):
        t = load(ROOT / "task.json")
        t["sources"] += [
            dict(id="log" + str(i), text="履歴" + str(i) * 55) for i in range(300)
        ]
        calls = []

        def counter(text):
            calls.append(len(text))
            return len(text.encode())

        s, m = build(t, count=counter, budget=3000)
        self.assertLessEqual(len(s.encode()), 3000)
        self.assertEqual(len(m["omitted"]) + len(m["kept"]), 301)
        self.assertLess(sum(calls), 150000)
        self.assertIn("S1", m["kept"])

    def test_cli_roundtrip(self):
        import tempfile, contextlib, io
        from pathlib import Path
        from omega_agent_tools.orchestrator import main

        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(
            io.StringIO()
        ):
            src, snap, restored, out = [str(Path(d) / s) for s in ("t", "s", "r", "o")]
            self.assertEqual(main(["harness", "init", "--out", src]), 0)
            self.assertEqual(main(["/z7", "checkpoint", src, "--out", snap]), 0)
            self.assertEqual(main(["z7", "restore", snap, "--out", restored]), 0)
            self.assertEqual(load(src), load(restored))
            args = [
                "/harness",
                "pack",
                restored,
                "--bytes",
                "--budget",
                "6000",
                "--out",
                out,
            ]
            self.assertEqual(main(args), 0)
            self.assertEqual(main(args), 2)
            self.assertIn(load(src)["goal"], Path(out).read_text(encoding="utf-8"))

    def test_invalid_task(self):
        t = load(ROOT / "task.json")
        t["accept"] = "unstructured"
        with self.assertRaises(ValueError):
            build(t, count=len)

    def test_constraints(self):
        t = load(ROOT / "task.json")
        t["required"] = ["必須語句"]
        t["forbidden"] = ["禁止語句"]
        s, m = build(t, count=len)
        self.assertIn("必須語句", s)
        self.assertIn("禁止語句", s)
