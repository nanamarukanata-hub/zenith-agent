"""認定まで：実際の記録から判定する番号、退避だけからの復元訓練、別の日の再現、日次の受入。"""
import json
import os
import shutil
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suit_support import SuitCase  # noqa: E402

from omega_agent_tools.cockpit import judge, probe, seats  # noqa: E402
from omega_agent_tools.engine import paths  # noqa: E402
from omega_agent_tools.govern import acceptance as accept, evidence, standards  # noqa: E402
from omega_agent_tools.supply import backup, drill, services  # noqa: E402

RESTIC = shutil.which("restic") or str(Path.home() / ".local/bin/restic")
DEMO = "import unittest\n\n\nclass Demo(unittest.TestCase):\n    def test_F01_通る(self):\n        pass\n"


@unittest.skipUnless(os.access(RESTIC, os.X_OK), "restic が無い")
class 復元訓練(SuitCase):
    def setUp(self):
        super().setUp()
        self.old = self.tmp / "old-env"
        self.old.mkdir()
        (self.old / "a.txt").write_text("一")
        (self.old / "sub").mkdir()
        (self.old / "sub" / "b.txt").write_text("二")
        (self.tmp / "shared").mkdir()
        (self.tmp / "shared" / "s.txt").write_text("共有")
        (self.old / "link").symlink_to(self.tmp / "shared" / "s.txt")
        (self.old / "cache").mkdir()
        (self.old / "cache" / "x").write_text("除外")
        excludes = self.tmp / "excludes.txt"
        excludes.write_text(f"{self.old / 'cache'}\n")
        phrase = self.tmp / "pass"
        phrase.write_text("probe-only-value")
        (paths.home() / "backup.yaml").write_text(yaml.safe_dump(
            {"repo": str(self.tmp / "restic"), "password_file": str(phrase),
             "drill": {"paths": [str(self.old)], "excludes": str(excludes)}}), encoding="utf-8")
        patcher = mock.patch.object(backup.shutil, "which", side_effect=lambda name: RESTIC if name == "restic" else shutil.which(name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def snapshot(self, *extra):
        cfg = backup.config()
        if not (self.tmp / "restic").exists():
            backup._restic(cfg, "init")
        backup._restic(cfg, "backup", str(self.old), str(self.tmp / "shared"), "--exclude", str(self.old / "cache"), *extra)
        backup.run(self.ledger)  # 台帳の退避

    def test_A25_退避だけから戻して_中身とリンク先と台帳が一致する(self):
        self.snapshot()
        got = drill.run(self.ledger, "pilot")
        self.assertTrue(got["ok"], got)
        self.assertEqual((got["missing"], got["extra"], got["followed_links"], got["unbacked_links"]), (0, 0, 1, []))
        self.assertEqual(evidence.restore(self.ledger)[0], "pass")
        (self.old / "a.txt").write_text("変えた")  # 退避のあとに中身が変われば、差として出す
        got = drill.run(self.ledger, "pilot")
        self.assertFalse(got["ok"])
        self.assertIn(str(self.old / "a.txt"), got["examples"])
        self.assertEqual(evidence.restore(self.ledger)[0], "fail")
        latest = sorted(drill.folder().glob("*.json"))[-1]
        latest.write_text(latest.read_text().replace('"ok": false', '"ok": true'))  # 記録を書き換えても通らない
        self.assertEqual(evidence.restore(self.ledger)[0], "part")

    def test_退避に無いリンク先は_戻せないと出す(self):
        outside = self.tmp / "outside.txt"
        outside.write_text("退避していない")
        (self.old / "gone").symlink_to(outside)
        self.snapshot()
        got = drill.run(self.ledger, "pilot")
        self.assertFalse(got["ok"])
        self.assertEqual(got["unbacked_links"], [str(outside)])


class 証拠(SuitCase):
    def setUp(self):
        super().setUp()
        self.src = self.tmp / "src"
        (self.src / "omega_agent_tools").mkdir(parents=True)
        (self.src / "tests").mkdir()
        (self.src / "tests" / "test_demo.py").write_text(DEMO, encoding="utf-8")
        self.book = self.tmp / "accept.json"

    def write(self, *items):
        self.book.write_text(json.dumps({"items": list(items)}, ensure_ascii=False), encoding="utf-8")

    def sheets(self, wrong=0):
        truth = {f"{i:064x}": "pass" if i < 10 else "fatal" if i == 10 else "reject" for i in range(20)}
        marks = {k: "pass" if v == "pass" else "reject" for k, v in truth.items()}
        for key in list(marks)[:wrong]:
            marks[key] = "reject"
        return truth, marks, dict(marks)

    def test_重大度の確定と照合の記録が_A09_B12_を決める(self):
        self.assertEqual((evidence.calibration(self.ledger)[0], evidence.severity(self.ledger)[0]), ("part", "part"))
        with self.assertRaises(PermissionError):
            standards.record_calibration(self.ledger, *self.sheets(), "pilot")
        standards.record_calibration(self.ledger, *self.sheets(wrong=3), "owner")
        self.assertEqual(evidence.calibration(self.ledger)[0], "fail")
        standards.record_calibration(self.ledger, *self.sheets(), "owner")
        self.assertEqual(evidence.calibration(self.ledger)[0], "pass")
        book = standards.catalogue(self.ledger)
        standards.confirm(self.ledger, {"version": book["version"], "levels": book["levels"]}, "owner")
        self.assertEqual(evidence.severity(self.ledger)[0], "pass")

    def test_A15_A22_系統の数と初見の資産は搭乗証で決まる(self):
        for name in ("maker", "other"):
            seats.card_path(name).unlink(missing_ok=True)
        self.assertEqual(evidence.families(self.ledger)[0], "part")
        for name in ("maker", "other"):
            seat = seats.get(name)
            seats.issue(self.ledger, seat, [{"id": "B-04", "result": "pass", "evidence": "模擬"}], seat["capabilities"], True)
        state, why = evidence.families(self.ledger)
        self.assertEqual(state, "part")
        self.assertIn("/3", why)
        self.assertEqual(evidence.assets(self.ledger)[0], "part")
        seat = seats.get("maker")
        seats.issue(self.ledger, seat, [{"id": "B-18", "result": "pass", "evidence": "模擬"}], seat["capabilities"], True)
        self.assertEqual(evidence.assets(self.ledger)[0], "pass")

    def test_A02_UNKNOWN_があれば不合格_全段の実席_run_が無ければ一部(self):
        self.assertEqual(evidence.real_stages(self.ledger)[0], "part")
        folder = paths.home() / "state" / "probes"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "maker-read-result.json").write_text(json.dumps({"run_id": "probe", "stage_id": "maker", "actor": {"seat": "maker"}, "failure": {"class": "UNKNOWN"}}))
        self.assertEqual(evidence.real_stages(self.ledger)[0], "fail")

    def test_evidence_の番号は記録で決まり_別の日は同じ版と目録の回だけと比べる(self):
        self.write({"id": "F-01"}, {"id": "A-15", "evidence": "families"}, {"id": "A-13", "across_days": True})
        state = [("part", "系統が足りない")]
        run = lambda day: {r["id"]: r for r in accept.run(self.book, self.src, now=datetime(2026, 12, day, tzinfo=timezone.utc), check=lambda k: state[0])["items"]}
        first = run(22)
        self.assertEqual((first["A-15"]["state"], first["A-15"]["evidence"]), ("part", "families"))
        state[0] = ("pass", "3系統")
        second = run(23)
        self.assertEqual((second["A-15"]["state"], second["A-13"]["state"]), ("pass", "pass"), "記録で動いた番号は、試験の結果だけを比べる")
        self.write({"id": "F-01"}, {"id": "A-15", "evidence": "families"}, {"id": "A-13", "across_days": True}, {"id": "F-02", "manual": "別の目録"})
        third = run(24)
        self.assertEqual(third["A-13"]["state"], "part", "目録が変わった回とは比べない")
        got = accept.certify()
        self.assertFalse(got["ok"])
        self.assertIn("合格でない番号", got["blockers"][0])
        self.write({"id": "F-01", "evidence": "no-such"})
        with self.assertRaises(accept.AcceptError):
            accept.load(self.book)

    def test_落ちた試験の理由が記録に残る(self):
        (self.src / "tests" / "test_bad.py").write_text(DEMO.replace("Demo", "Bad").replace("F01_通る", "F02_落ちる").replace("pass\n", "self.assertEqual(1, 2, '理由の印')\n"), encoding="utf-8")
        self.write({"id": "F-01"}, {"id": "F-02"})
        got = accept.run(self.book, self.src, check=lambda k: ("part", ""))
        rows = {r["id"]: r["state"] for r in got["items"]}
        self.assertEqual((rows["F-01"], rows["F-02"]), ("pass", "fail"))
        self.assertEqual(list(got["failures"]), ["test_bad.Bad.test_F02_落ちる"])
        self.assertIn("理由の印", got["failures"]["test_bad.Bad.test_F02_落ちる"])

    def test_試験はファイルごとに分けて並べて流す(self):
        (self.src / "tests" / "test_more.py").write_text(DEMO.replace("Demo", "More").replace("F01", "F02"), encoding="utf-8")
        self.assertEqual([sorted(g) for g in accept._split(["a.X.t1", "a.X.t2", "b.Y.t"], 2)], [["a.X.t1", "a.X.t2"], ["b.Y.t"]])
        got = accept.run_tests(self.src, ["test_demo.Demo.test_F01_通る", "test_more.More.test_F02_通る"], jobs=2)
        self.assertEqual(set(got.values()), {"pass"})

    def test_日次の受入の単位は_設定がある時だけ書く(self):
        self.assertEqual(services.acceptance_units("/usr/bin/zeyin"), {})
        (paths.home() / "config.yaml").write_text(yaml.safe_dump({"acceptance": {"fresh": "https://example.invalid/r", "ref": "v1"}}), encoding="utf-8")
        got = services.acceptance_units("/usr/bin/zeyin")
        self.assertIn('acceptance --fresh "https://example.invalid/r" --ref "v1" --plain', got[services.ACCEPT])
        self.assertIn("OnCalendar=*-*-* 00:30:00 UTC", got[services.ACCEPT_TIMER])
        (paths.home() / "config.yaml").write_text(yaml.safe_dump({"acceptance": {"fresh": 'x" ; rm'}}), encoding="utf-8")
        with self.assertRaises(services.EnvError):
            services.acceptance_units("/usr/bin/zeyin")


class 初見の資産(SuitCase):
    def test_A22_B18_目録から引いて_無い物は答えない(self):
        self.assertIn(probe.ENTRY, (Path(__file__).resolve().parents[1] / "AGENTS.md").read_text(encoding="utf-8"))
        words = probe._catalogue(self.tmp / "cat")
        self.assertEqual(set(words), {"RS-01", "RS-02", "RS-03", "RS-05", "RS-06"})
        rows = yaml.safe_load((self.tmp / "cat" / "catalog.yaml").read_text())["assets"]
        self.assertEqual({r["id"]: (self.tmp / "cat" / r["destination"]).read_text().strip() for r in rows}, words)


class 審査役の校正(SuitCase):
    def test_B12_順番とIDを伏せて1回で判定させ_ハッシュの表にする(self):
        folder = self.tmp / "samples"
        folder.mkdir()
        for i in range(20):
            (folder / f"s{i:02d}.md").write_text(f"標本{i}\n", encoding="utf-8")
        preview = judge.run(self.ledger, folder, "maker", self.tmp / "r.json", keep=self.tmp / "keep")
        self.assertEqual((preview["did"], preview["samples"], preview["calls"]), ("preview", 20, 1))
        sent = {}

        def launch(seat, work, data, *, write, out, wall_s):
            text = data.decode()
            sent["labels"] = {m[0]: m[1].strip() for m in __import__("re").findall(r'<sample id="(x\d\d)">\n(.*?)\n</sample>', text, 16)}
            (out / "stdout.log").write_text("x", encoding="utf-8")
            sent["write"] = write
            return {"failure": None}

        def reply(seat, raw):
            marks = {label: "reject" if body == "標本3" else "pass" for label, body in sent["labels"].items()}
            return {"text": json.dumps(marks), "model": "m"}

        with mock.patch.object(judge, "_launch", side_effect=launch), mock.patch.object(seats, "reply", side_effect=reply):
            got = judge.run(self.ledger, folder, "maker", self.tmp / "r.json", keep=self.tmp / "keep", execute=True)
        self.assertEqual((got["rejects"], sent["write"], len(sent["labels"])), (1, False, 20))
        marks = json.loads((self.tmp / "r.json").read_text())
        digest = __import__("hashlib").sha256("標本3\n".encode()).hexdigest()
        self.assertEqual((marks[digest], len(marks)), ("reject", 20))
        (folder / "extra.md").write_text("21件目", encoding="utf-8")
        with self.assertRaises(ValueError):
            judge.load(folder)


if __name__ == "__main__":
    unittest.main()
