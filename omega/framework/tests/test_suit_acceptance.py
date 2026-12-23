"""受入試験の帳面：目録の番号ごとに試験を流し、流した回を全部残し、別の日の回と比べる。"""
import contextlib
import io
import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suit_support import SuitCase  # noqa: E402

from omega_agent_tools.govern import acceptance as accept  # noqa: E402
from omega_agent_tools.ui import cli  # noqa: E402

DEMO = '''import unittest


class Demo(unittest.TestCase):
    def test_F01_通る(self):
        pass

    def test_F02_落ちる(self):
        self.fail("わざと")

    def test_ほか(self):
        pass

    def test_飛ばす(self):
        self.skipTest("ここでは流さない")
'''


class 受入(SuitCase):
    def setUp(self):
        super().setUp()
        self.src = self.tmp / "src"
        (self.src / "omega_agent_tools").mkdir(parents=True)
        (self.src / "tests").mkdir()
        (self.src / "tests" / "test_demo.py").write_text(DEMO, encoding="utf-8")
        self.book = self.tmp / "accept.json"

    def write(self, *items):
        self.book.write_text(json.dumps({"items": list(items)}, ensure_ascii=False), encoding="utf-8")

    def day(self, d):
        return datetime(2026, 12, d, 3, 0, tzinfo=timezone.utc)

    def test_名前の番号で拾い_落ちた先は上へ伝わり_手と無いを分ける(self):
        self.write({"id": "F-01"}, {"id": "F-02"}, {"id": "A-01", "needs": ["F-01", "F-02"]}, {"id": "A-02", "needs": ["F-01"]},
                   {"id": "B-01", "tests": ["test_demo.Demo.test_ほか"], "live": "実物"}, {"id": "B-02", "manual": "本人待ち"},
                   {"id": "B-03"}, {"id": "B-04", "tests": ["test_demo.Demo.test_無い"]}, {"id": "B-05", "tests": ["test_demo.Demo.test_飛ばす"]})
        got = accept.run(self.book, self.src, principal="pilot", now=self.day(23))
        state = {r["id"]: r["state"] for r in got["items"]}
        self.assertEqual(state, {"F-01": "pass", "F-02": "fail", "A-01": "fail", "A-02": "pass", "B-01": "part", "B-02": "manual",
                                 "B-03": "missing", "B-04": "fail", "B-05": "part"})
        self.assertEqual(list({r["id"]: r for r in got["items"]}["F-01"]["tests"]), ["test_demo.Demo.test_F01_通る"])
        self.assertFalse(got["ok"])
        self.assertEqual(got["counts"], {"pass": 2, "fail": 3, "part": 2, "manual": 1, "missing": 1})
        self.assertTrue(Path(got["record"]).exists(), "落ちた回も残す")
        events = [e for e in self.ledger.events() if e["type"] == "acceptance.recorded"]
        self.assertEqual([(e["object"]["ref"], e["outcome"], e["actor"]["principal"]) for e in events], [(got["stamp"], "fail", "pilot")])

    def test_B系は_割り当てた席の全部の搭乗証にある実席の試験で決まる(self):
        from omega_agent_tools.engine import paths
        self.write({"id": "B-01", "tests": ["test_demo.Demo.test_ほか"], "probe": "B-01", "live": "実物"}, {"id": "B-05", "probe": "B-05", "live": "実物"})
        (paths.home() / "config.yaml").write_text("seats:\n  planner: other\n  implementer: maker\n  reviewer: other\n", encoding="utf-8")
        from omega_agent_tools.cockpit import seats
        for name in ("maker", "other"):  # 準備で出た搭乗証を消して、片方だけに出し直す
            seats.card_path(name).unlink(missing_ok=True)
        self.card("maker")
        got = {r["id"]: r for r in accept.run(self.book, self.src, record=False)["items"]}
        self.assertEqual(got["B-01"]["state"], "part")
        self.assertIn("other（搭乗証が無い）", got["B-01"]["reason"])
        self.assertEqual((got["B-01"]["seats"]["maker"]["result"], got["B-01"]["seats"]["other"]["result"]), ("pass", None))
        self.card("other", provisional=True)
        got = {r["id"]: r for r in accept.run(self.book, self.src, record=False)["items"]}
        self.assertEqual((got["B-01"]["state"], got["B-05"]["state"]), ("pass", "part"))
        self.assertIn("仮の搭乗証", got["B-01"]["reason"])
        self.assertIn("前の版の probe", got["B-05"]["reason"])  # 新しい試験の無い搭乗証は、確かめたことにしない
        failed = {"maker": {"card": "valid", "why": "", "tests": {"B-05": {"result": "fail", "evidence": "推測した"}}}}
        self.assertEqual(accept.by_seats("B-05", failed), ("fail", "実席で落ちた: maker"))
        self.assertEqual(accept.by_seats("B-05", {})[0], "part")
        self.write({"id": "B-01", "probe": "B1"})
        with self.assertRaises(accept.AcceptError):
            accept.run(self.book, self.src, record=False)

    def test_別の日の回と比べ_違えば失敗_消した回は分かる(self):
        self.write({"id": "F-01"}, {"id": "B-01", "tests": ["test_demo.Demo.test_ほか"]}, {"id": "A-13", "across_days": True})
        first = accept.run(self.book, self.src, now=self.day(22))
        self.assertEqual({r["id"]: r["state"] for r in first["items"]}["A-13"], "missing", "最初の日は比べる相手が無い")
        same_day = accept.run(self.book, self.src, now=self.day(22).replace(hour=5))
        self.assertEqual({r["id"]: r["state"] for r in same_day["items"]}["A-13"], "missing", "同じ日の回とは比べない")
        second = accept.run(self.book, self.src, now=self.day(23))
        row = {r["id"]: r for r in second["items"]}["A-13"]
        self.assertEqual((row["state"], row["against"]["day"]), ("pass", "2026-12-22"))
        # 試験が変わって結果が変われば、別の日と違うと出す
        (self.src / "tests" / "test_demo.py").write_text(DEMO.replace("    def test_ほか(self):\n        pass", "    def test_ほか(self):\n        self.fail('変わった')"), encoding="utf-8")
        third = accept.run(self.book, self.src, now=self.day(24))
        row = {r["id"]: r for r in third["items"]}["A-13"]
        self.assertEqual(row["state"], "fail")
        self.assertIn("B-01 pass→fail", row["reason"])
        seen = accept.history()
        self.assertEqual((len(seen["runs"]), seen["days"]), (4, ["2026-12-22", "2026-12-23", "2026-12-24"]))
        self.assertEqual(seen["items"]["B-01"], {"runs": 4, "pass": 3, "days": 3}, "合格した回だけを数えない")
        self.assertEqual(seen["missing_records"], [])
        # 搭乗証を見る番号は、日によって変わる実席の状態を含むので、試験の結果だけを比べる
        (self.src / "tests" / "test_demo.py").write_text(DEMO, encoding="utf-8")
        self.write({"id": "F-01"}, {"id": "B-01", "tests": ["test_demo.Demo.test_ほか"], "probe": "B-01", "live": "実物"}, {"id": "A-13", "across_days": True})
        no = {"maker": {"card": "none", "why": "搭乗証が無い", "tests": {}}}
        yes = {"maker": {"card": "valid", "why": "", "tests": {"B-01": {"result": "pass", "evidence": "実席"}}}}
        accept.run(self.book, self.src, now=self.day(25), seen=no)
        row = {r["id"]: r for r in accept.run(self.book, self.src, now=self.day(26), seen=yes)["items"]}["A-13"]
        self.assertEqual(row["state"], "pass")
        self.assertEqual(row["moved_by_cards"], ["B-01 part→pass"])
        self.assertIn("搭乗証で動いた番号", row["reason"])
        Path(first["record"]).unlink()  # 都合の悪い回を消しても
        self.assertEqual(accept.history()["missing_records"], [first["stamp"]], "台帳の鎖に残る番号から分かる")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["acceptance", "history", "--json"]), 1)

    def test_目録の誤りと置き場の誤りは流す前に止まる(self):
        for bad, word in [({"items": [{"id": "F-01"}, {"id": "F-01"}]}, "二度"), ({"items": [{"id": "A-01", "needs": ["F-09"]}]}, "目録に無い"),
                          ({"items": [{"id": "f1"}]}, "形"), ({"items": []}, "items")]:
            self.book.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(accept.AcceptError) as e:
                accept.run(self.book, self.src, record=False)
            self.assertIn(word, str(e.exception))
        self.write({"id": "F-01"})
        with self.assertRaises(accept.AcceptError):
            accept.run(self.book, self.tmp / "repo", record=False)
        with self.assertRaises(accept.AcceptError):
            accept.run(self.book, self.src, only=["Z-09"], record=False)
        self.assertFalse(accept.folder().exists(), "止まった回は流していないので残さない")

    def test_命令から流し_複製と目録の番号を残す(self):
        self.write({"id": "F-01"}, {"id": "A-01", "needs": ["F-01"]})
        os.environ["ZEYIN_PRINCIPAL"] = "pilot"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["acceptance", "--catalogue", str(self.book), "--source", str(self.src), "--only", "A-01", "--json"])
        self.assertEqual(code, 0)
        got = json.loads(out.getvalue())["result"]
        self.assertEqual(([r["id"] for r in got["items"]], got["only"], got["principal"]), (["F-01", "A-01"], ["A-01"], "pilot"), "needs の先も流す")
        self.assertEqual(len(got["catalogue"]["sha256"]), 64)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["acceptance", "--catalogue", str(self.book), "--json"]), 64, "置き場が無ければ使い方の誤り")



class 名前の重なり(unittest.TestCase):
    """辞書の同じ鍵と同じ名前の関数は、黙って後の物が勝つ。前の命令が消えても誰も気づかない（acceptance で一度起きた）。"""

    def test_命令の名前と_モジュールの関数の名前が重ならない(self):
        import ast
        from collections import Counter
        root = Path(cli.__file__).resolve().parents[1]
        for path in sorted(root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = Counter(n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
            self.assertEqual([k for k, v in names.items() if v > 1], [], f"{path.relative_to(root)} に同じ名前の定義が二つある")
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict):
                    keys = Counter(k.value for k in node.keys if isinstance(k, ast.Constant))
                    self.assertEqual([k for k, v in keys.items() if v > 1], [], f"{path.relative_to(root)}:{node.lineno} の辞書に同じ鍵が二つある")


if __name__ == "__main__":
    unittest.main()
