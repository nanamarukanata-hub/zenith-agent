"""配布先ごとの状態（dist status）。最新の束・最後の照合・最後の受領を突き合わせ、埋まっていない配布先を出す。"""
import sys
import unittest

if not sys.platform.startswith("linux"):  # 0.20 のエンジンは /proc と cgroup v2 で子を確かめる。Linux 以外では動かさない
    raise unittest.SkipTest("ZEYIN 0.20 engine runs on Linux only")

import json
import os
import shutil
import subprocess
from pathlib import Path

import yaml

from suit_support import SuitCase
from omega_agent_tools.engine import paths
from omega_agent_tools.engine.ledger import Ledger
from omega_agent_tools.supply import dist

ROOT = str(Path(__file__).resolve().parents[1])


class 配布の状態(SuitCase):
    def setUp(self):
        super().setUp()
        (paths.home() / "targets.yaml").write_text(yaml.safe_dump({"targets": [
            {"id": "aa", "name": "読み戻せる先", "delivery": "auto", "verify": "direct"},
            {"id": "bb", "name": "読み戻せない先", "delivery": "manual", "verify": "receipt"},
            {"id": "cc", "name": "まだの先", "delivery": None, "verify": "receipt"}]}, allow_unicode=True))
        self.src = self.tmp / "skills" / "hello"
        self.src.mkdir(parents=True)
        (self.src / "SKILL.md").write_text("---\nname: hello\ndescription: say hello\n---\nSay hello.\n")

    def test_照合と受領と未作成を見分け_束を作り直すと古いと出す(self):
        a = dist.build("aa", [self.src])
        b = dist.build("bb", [self.src], vessel="claude")
        deployed = self.tmp / "deployed"
        shutil.copytree(Path(a["folder"]) / "skills", deployed)
        dist.note("aa", dist.verify(Path(a["folder"]), deployed))
        dist.receipt(Ledger(), "bb", b["bundle_id"], f"番号は {b['bundle_id'][:16]} です")
        got = dist.status()
        self.assertEqual({r["id"]: r["state"] for r in got["rows"]}, {"aa": "一致", "bb": "受領", "cc": "未作成"})
        self.assertEqual((got["ok"], got["open"]), (False, ["cc"]))

        (self.src / "SKILL.md").write_text("---\nname: hello\ndescription: say hello twice\n---\nSay hello twice.\n")
        dist.build("aa", [self.src])
        self.assertEqual({r["id"]: r["state"] for r in dist.status()["rows"]}["aa"], "古い", "前の束で照合しただけ")

    def test_置いた先に余分があれば不一致(self):
        a = dist.build("aa", [self.src])
        deployed = self.tmp / "deployed"
        shutil.copytree(Path(a["folder"]) / "skills", deployed)
        (deployed / "stray").mkdir()
        (deployed / "stray" / "SKILL.md").write_text("x")
        self.assertEqual(dist.note("aa", dist.verify(Path(a["folder"]), deployed))["state"], "不一致")

    def test_読み戻せる先は_正本から作り直して照合し_配らない(self):
        deployed = self.tmp / "deployed"
        deployed.mkdir()
        targets = yaml.safe_load((paths.home() / "targets.yaml").read_text())
        targets["targets"][0] |= {"source": str(self.src.parent), "deployed": str(deployed)}
        (paths.home() / "targets.yaml").write_text(yaml.safe_dump(targets, allow_unicode=True))
        got = {r["id"]: r for r in dist.check()["rows"]}
        self.assertEqual((got["aa"]["state"], got["aa"]["missing"]), ("不一致", ["hello"]))
        self.assertEqual((got["bb"]["state"], got["cc"]["state"]), ("対象外", "対象外"))
        self.assertEqual(list(deployed.iterdir()), [], "照合だけで、配らない")
        shutil.copytree(self.src, deployed / "hello")
        self.assertEqual(dist.check("aa")["rows"][0]["state"], "一致")
        self.assertEqual({r["id"]: r["state"] for r in dist.status()["rows"]}["aa"], "一致")

    def auto(self, deployed):
        targets = yaml.safe_load((paths.home() / "targets.yaml").read_text())
        targets["targets"][0] |= {"source": str(self.src.parent), "deployed": str(deployed)}
        (paths.home() / "targets.yaml").write_text(yaml.safe_dump(targets, allow_unicode=True))

    def test_足りない物を足し_違う物を置き換え_余分と検査に掛かった物は触らない_戻せる(self):
        deployed = self.tmp / "deployed"
        (deployed / "hello").mkdir(parents=True)
        (deployed / "hello" / "SKILL.md").write_text("old")
        (deployed / "mine").mkdir()
        (deployed / "mine" / "SKILL.md").write_text("席が自分で足した物")
        (self.src.parent / "fresh").mkdir()
        (self.src.parent / "fresh" / "SKILL.md").write_text("---\nname: fresh\ndescription: new\n---\nNew.\n")
        (self.src.parent / "leaky").mkdir()
        (self.src.parent / "leaky" / "SKILL.md").write_text("---\nname: leaky\ndescription: x\n---\nkey = ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8" + "\n")
        self.auto(deployed)
        preview = dist.deliver("aa")
        self.assertEqual((preview["add"], preview["replace"], [b["name"] for b in preview["blocked"]], preview["extra"]), (["fresh"], ["hello"], ["leaky"], ["mine"]))
        self.assertEqual((deployed / "hello" / "SKILL.md").read_text(), "old", "予行は何も変えない")
        with self.assertRaises(dist.DistError):
            dist.deliver("aa", execute=True, expect="0" * 64)  # 予行の番号と違えば配らない
        got = dist.deliver("aa", execute=True, expect=preview["plan_digest"])
        self.assertEqual((sorted(got["done"]), got["failed"]), (["fresh", "hello"], None))
        self.assertFalse((deployed / "leaky").exists())
        self.assertEqual((deployed / "mine" / "SKILL.md").read_text(), "席が自分で足した物")
        self.assertIn("Say hello", (deployed / "hello" / "SKILL.md").read_text())
        back = dist.undeliver(got["id"])
        self.assertEqual((sorted(back["restored"]), back["changed_since"]), (["fresh", "hello"], []))
        self.assertEqual(((deployed / "hello" / "SKILL.md").read_text(), (deployed / "fresh").exists()), ("old", False))

    def test_命令で配るには本人の承認が要り_使えば消え_台帳に残る(self):
        from omega_agent_tools.govern import approval
        deployed = self.tmp / "deployed"
        deployed.mkdir()
        self.auto(deployed)
        cli = lambda *argv: subprocess.run([sys.executable, "-m", "omega_agent_tools.ui.cli", *argv, "--json"], capture_output=True, text=True, cwd=self.tmp,
                                          env={k: v for k, v in os.environ.items() if k != "ZEYIN_PRINCIPAL"} | {"PYTHONPATH": ROOT, "ZEYIN_PRINCIPAL": "pilot"}, stdin=subprocess.DEVNULL)
        waiting = cli("dist", "deliver", "--target", "aa", "--execute")
        self.assertEqual(waiting.returncode, 11, "R-022：承認が無ければ配らない")
        digest = json.loads(waiting.stdout)["result"]["plan_digest"]
        self.assertIn(f"--sha256 {digest}", json.loads(waiting.stdout)["diagnostics"][0]["next_action"])
        self.assertEqual(list(deployed.iterdir()), [])
        ledger = Ledger()
        approval.grant(ledger, "dist.deliver", "aa", principal="owner", request_sha256=digest, proof="試験")
        ledger.close()
        done = cli("dist", "deliver", "--target", "aa", "--execute")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        got = json.loads(done.stdout)["result"]
        self.assertEqual((got["done"], got["after"]["state"]), (["hello"], "一致"))
        back = cli("dist", "rollback", got["id"], "--execute")
        self.assertEqual(back.returncode, 0, back.stdout + back.stderr)
        self.assertEqual(cli("dist", "deliver", "--target", "aa", "--execute").returncode, 11, "承認は1回で消える")
        events = [(e["object"]["kind"], e["outcome"], e["authority"]["rule"], bool(e["authority"]["approval"])) for e in Ledger().events() if e["type"] == "machine.changed"]
        self.assertEqual(events, [("dist", "delivered", "R-022", True), ("dist", "rolled_back", "R-044", False)])
        self.assertEqual([p for p in Ledger().verify() if "控えが無い" not in p], [], "監査の鎖が切れていない")

    def test_手で配る先へは自動で配らない(self):
        with self.assertRaises(dist.DistError):
            dist.deliver("bb", execute=True)

    def test_命令は埋まっていなければ1を返す(self):
        run = subprocess.run([sys.executable, "-m", "omega_agent_tools.ui.cli", "dist", "status", "--json"], capture_output=True, text=True, cwd=self.tmp,
                             env=os.environ | {"PYTHONPATH": ROOT}, stdin=subprocess.DEVNULL)
        got = json.loads(run.stdout)
        self.assertEqual((run.returncode, got["result"]["open"]), (1, ["aa", "bb", "cc"]))


if __name__ == "__main__":
    unittest.main()
