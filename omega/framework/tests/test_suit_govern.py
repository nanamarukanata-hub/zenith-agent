import sys
import unittest

if not sys.platform.startswith("linux"):  # 0.20 のエンジンは /proc と cgroup v2 で子を確かめる。Linux 以外では動かさない
    raise unittest.SkipTest("ZEYIN 0.20 engine runs on Linux only")

import json
import os
import shutil
import subprocess
from datetime import datetime

from suit_support import PASS, PLAN, SuitCase, later
from omega_agent_tools.cockpit import packet, seats
from omega_agent_tools.engine import contracts, gates, paths, run
from omega_agent_tools.engine.ledger import Conflict
from omega_agent_tools.govern import approval, audit, policy, protected, redact

SHA = "a" * 64


class 契約(unittest.TestCase):
    def test_見本どおりに通り_落ちる(self):
        for e in paths.load("contracts/examples.yaml")["examples"]:
            with self.subTest(contract=e["contract"], why=e["why"]):
                problems = contracts.check(e["contract"], e["data"])
                self.assertEqual(e["ok"], not problems, problems)

    def test_語彙が一致し_自動再試行は一時障害だけ(self):
        defs, raw = contracts.load()["$defs"], paths.codes()["raw"]
        self.assertEqual(set(defs["failure"]["properties"]["class"]["enum"]), set(paths.codes()["exit"]))
        self.assertEqual(set(defs["event"]["properties"]["type"]["enum"]), set(raw["event_types"]))
        for name in ("candidate", "effect"):
            self.assertEqual(defs[name]["properties"]["state"]["enum"], raw[f"{name}_states"])
        self.assertEqual([c["name"] for c in raw["exit_codes"] if c["auto_retry"]], ["SEAT_TEMPORARY"])
        self.assertEqual(([k for k, v in paths.codes()["exit"].items() if v == 20], len(paths.codes()["exit"]), len(raw["run_states"])), (["PROVIDER_ERROR"], 24, 8))

    def test_初期値が契約に合う(self):
        self.assertEqual(contracts.check("policy", paths.load("governance/policy.yaml")), [])
        for s in gates.severities().values():
            self.assertEqual(contracts.check("standard", s), [])
        for name in ("claude", "codex", "opencode", "openclaw", "deepseek", "agy", "hermes"):
            self.assertEqual(contracts.check("seat", paths.load(f"seats/{name}.yaml")), [])


class 権限(unittest.TestCase):
    NOW = datetime.fromisoformat("2026-12-22T17:00:00+09:00")

    def d(self, action, approvals=(), **kw):
        return policy.decide(paths.load("governance/policy.yaml"), {"action": action, "principal": "pilot", **kw}, approvals, self.NOW)

    def test_判定表(self):
        run_ = {"profile": "edit", "capabilities": ["propose", "read", "patch"], "card": "valid", "role": "implementer"}
        table = [
            ("allow", "R-001", "run.stop", {"principal": "bridge"}), ("allow", "R-001", "run.stop", {"principal": "unknown"}),
            ("deny", "R-012", "brain.read", {**run_, "domain": "coding", "resource_domain": "writing"}),
            ("deny", "R-013", "brain.read", {**run_, "domain": "writing", "resource_domain": "coding"}),
            ("allow", "R-037", "brain.read", {**run_, "domain": "writing", "resource_domain": "writing"}), ("deny", "DEFAULT", "brain.read", run_),
            ("allow", "R-033", "workspace.write", {**run_, "path_zone": "worktree"}), ("deny", "R-014", "workspace.write", {**run_, "path_zone": "governed"}),
            ("deny", "DEFAULT", "workspace.write", {**run_, "role": "reviewer", "path_zone": "worktree"}),
            ("deny", "DEFAULT", "workspace.write", {**run_, "capabilities": ["propose", "read"], "path_zone": "worktree"}),
            ("deny", "PROFILE", "workspace.write", {**run_, "profile": "read", "path_zone": "worktree"}),
            ("deny", "R-016", "run.execute", {**run_, "card": "none", "target_kind": "disposable"}),
            ("deny", "R-017", "run.execute", {**run_, "target_kind": "registered", "protected_ready": False}),
            ("allow", "R-041", "run.execute", {**run_, "card": "provisional", "target_kind": "disposable"}),
            ("deny", "DEFAULT", "run.execute", {**run_, "card": "provisional", "target_kind": "registered", "protected_ready": True}),
            ("allow", "R-031", "run.execute", {**run_, "target_kind": "disposable", "protected_ready": False}),
            ("deny", "PROFILE", "repo.push", run_), ("deny", "R-015", "repo.push", {"principal": "bridge", "profile": "release"}),
            ("deny", "R-018", "repo.push", {"principal": "owner", "visibility_ready": False}), ("ask", "R-023", "repo.push", {"principal": "owner", "visibility_ready": True}),
            ("ask", "R-020", "provider.share", {**run_, "scope": "x"}), ("deny", "R-019", "provider.share", {**run_, "data_class": "secret"}),
            ("deny", "R-042", "provider.share", {**run_, "domain": "coding", "data_class": "writing"}), ("deny", "R-010", "protected.touch", {"principal": "owner"}),
            ("allow", "R-030", "run.preview", {"principal": "unknown", "profile": "preview"}),
            ("deny", "R-043", "run.execute", {**run_, "principal": "unknown", "target_kind": "disposable"}), ("deny", "R-043", "repo.push", {"principal": "unknown", "visibility_ready": True}),
        ]
        for want, rule, action, kw in table:
            with self.subTest(action=action, kw=kw):
                r = self.d(action, **kw)
                self.assertEqual((r["decision"], r["rule"]), (want, rule))

    def test_名乗りより席の中かどうかが先(self):
        self.assertEqual(policy.principal({"ZEYIN_STAGE": "r/s/1", "ZEYIN_PRINCIPAL": "owner"}, True), "pilot")
        self.assertEqual([policy.principal({}, True), policy.principal({}, False), policy.principal({"ZEYIN_PRINCIPAL": "root"}, True)], ["owner", "unknown", "unknown"])

    def test_承認は対象と期限と回数に結ばれる(self):
        ap = {"id": "AP-1", "action": "repo.push", "scope": "x", "request_sha256": SHA, "standing": False, "uses_left": 1, "expires_at": "2026-12-23T16:00:00+09:00"}
        ask = dict(principal="owner", visibility_ready=True, scope="x", request_sha256=SHA)
        self.assertEqual(self.d("repo.push", [ap], **ask)["approval"], "AP-1")
        for broken in ({"request_sha256": "b" * 64}, {"uses_left": 0}, {"expires_at": "2026-12-22T16:00:00+09:00"}, {"scope": "y"}, {"standing": True}):
            self.assertEqual(self.d("repo.push", [{**ap, **broken}], **ask)["decision"], "ask")


class 承認(SuitCase):
    def test_A18_本人以外と段3の素通りを断る(self):
        for who in ("pilot", "bridge", "scheduler", "unknown"):
            with self.assertRaises(approval.Refused):
                approval.grant(self.ledger, "provider.share", "x", principal=who, proof="会話", standing=True)
        for action in approval.TIER3:
            with self.assertRaises(approval.Refused):
                approval.grant(self.ledger, action, "x", principal="owner", request_sha256=SHA, proof="会話で許可")
        with self.assertRaises(approval.Refused):
            approval.grant(self.ledger, "dist.deliver", "x", principal="owner", request_sha256=SHA, proof=" ")
        self.assertEqual(self.ledger.approvals(), [])

    @unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen が無い")
    def test_A18_署名は本人の鍵だけ_使い回せない_対象を変えられない(self):
        for name in ("phone", "other"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.tmp / name)], check=True)
        paper = approval.request_strong("repo.push", "github/x", SHA)

        def sign(key):
            sig = paper.with_name(paper.name + ".sig")
            sig.unlink(missing_ok=True)
            subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(self.tmp / key), "-n", approval.NAMESPACE, str(paper)], check=True, capture_output=True)
            return sig
        ask = dict(principal="owner", request_sha256=SHA, paper=paper)
        with self.assertRaisesRegex(approval.Refused, "登録されていない"):
            approval.grant(self.ledger, "repo.push", "github/x", signature=sign("phone"), **ask)
        approval.signers().write_text("owner " + (self.tmp / "phone.pub").read_text())
        with self.assertRaisesRegex(approval.Refused, "合わない"):
            approval.grant(self.ledger, "repo.push", "github/x", signature=sign("other"), **ask)
        with self.assertRaisesRegex(approval.Refused, "違う"):
            approval.grant(self.ledger, "repo.push", "github/y", signature=sign("phone"), **ask)
        body = approval.grant(self.ledger, "repo.push", "github/x", signature=sign("phone"), **ask)
        with self.assertRaisesRegex(approval.Refused, "使用済み"):
            approval.grant(self.ledger, "repo.push", "github/x", signature=sign("phone"), **ask)
        self.ledger.consume(body["id"])
        with self.assertRaises(Conflict):
            self.ledger.consume(body["id"])

    def test_外部の席は許可が出るまで待ち_常設なら段ごとに止まらない(self):
        for name, fam, caps in (("maker", "A系", ["propose", "read", "patch", "plan"]), ("other", "B系", ["propose", "read", "review", "plan"])):
            self.seat(name, fam, caps, external=True)
            self.card(name)
        s = self.go()
        self.assertEqual((self.code, s["phase"], self.calls()), (11, "waiting", []))
        for name in ("maker", "other"):
            approval.grant(self.ledger, "provider.share", run.share_scope(seats.get(name), "coding", "internal"), principal="owner", proof="会話 12/22", standing=True)
        self.assertEqual(self.engine.go(self.run_id, "owner"), 0)
        self.assertIn("approval.requested", [e["type"] for e in self.ledger.events(self.run_id)])

    def test_S05_許可が消えたら_投入した時の許可では動かない(self):
        self.seat("other", "B系", ["propose", "read", "review", "plan"], external=True)
        self.card("other")
        ap = approval.grant(self.ledger, "provider.share", run.share_scope(seats.get("other"), "coding", "internal"), principal="owner", proof="会話", standing=True)
        run_id = self.engine.start("team", self.task(), principal="owner", allow_edits=True)
        self.ledger.revoke(ap["id"])
        self.assertEqual((self.engine.go(run_id, "owner"), self.calls()), (11, []))

    def test_S15_古い退避を戻すと_承認は出し直し_動いていた_run_は今の世代で止まる(self):
        from omega_agent_tools.engine.ledger import Ledger
        from omega_agent_tools.supply import backup
        self.seat("other", "B系", ["propose", "read", "review", "plan"], external=True)
        self.card("other")
        ap = approval.grant(self.ledger, "provider.share", run.share_scope(seats.get("other"), "coding", "internal"), principal="owner", proof="会話", standing=True)
        run_id = self.engine.start("team", self.task(), principal="owner", allow_edits=True)
        before = self.ledger.run(run_id)
        self.assertIn(before["state"], backup.MOVING)
        copy = self.tmp / "restored.db"
        self.ledger.snapshot(copy)  # 退避の写し：承認が生きていて、run が動いている時点
        sealed = backup.seal(copy, "snap-1")
        self.assertEqual((sealed["revoked"], sealed["stopped"]), ([ap["id"]], [run_id]))
        restored = Ledger(copy)
        self.addCleanup(restored.close)
        self.assertEqual(restored.approvals(), [], "退避の時点で生きていた承認は、戻しても使えない（本人が出し直す）")
        got = restored.run(run_id)
        self.assertEqual((got["state"], got["generation"], got["exit_code"]), ("stopped", before["generation"] + 1, 13))
        with self.assertRaises(Conflict):
            restored.move_run(run_id, "running", generation=before["generation"])  # 古い世代の結果は採らない
        self.assertEqual([p for p in restored.verify() if "控えが無い" not in p], [], "始め直した記録も鎖に通る")
        self.assertEqual(json.loads(restored.one("SELECT value FROM meta WHERE key=?", ("restored",))["value"])["snapshot"], "snap-1")
        self.assertEqual([a["id"] for a in self.ledger.approvals()], [ap["id"]], "今の台帳には触らない")

    def test_出どころ不明と予約は実行できない_搭乗証が無ければ動かない(self):
        self.go(principal="unknown")
        self.assertEqual((self.code, self.calls()), (10, []))
        seats.card_path("other").unlink()
        s = self.go()
        self.assertEqual((s["failure"]["class"], self.calls()), ("CARD_INVALID", []))
        self.assertIn("stage.denied", [e["type"] for e in self.ledger.events(self.run_id)])


class 監査(SuitCase):
    def test_A17_五種の改竄を見つける(self):
        self.go()
        store = audit.Checkpoints()
        self.ledger.checkpoint(store)
        self.assertEqual(self.ledger.verify(store), [])
        events = self.ledger.events()
        point, _ = store.last(self.ledger.id)
        forged = [{**events[2], "outcome": "x"}]
        rebuilt = []
        for e in events:
            rebuilt.append(audit.link({k: v for k, v in e.items() if k not in ("seq", "prev", "hash")} | {"outcome": "別"}, rebuilt[-1] if rebuilt else None))
        for name, bad in (("書き換え", events[:2] + forged + events[3:]), ("削除", events[:2] + events[3:]), ("入れ替え", [events[0], events[2], events[1], *events[3:]]),
                          ("切り落とし", events[:-2]), ("作り直し", rebuilt)):
            with self.subTest(name=name):
                self.assertNotEqual(audit.verify(bad, point), [])
        self.assertEqual((audit.verify(events[:-2]), audit.verify(rebuilt)), ([], []))

    def test_控えの偽造を見つける(self):
        store = audit.Checkpoints()
        self.ledger.checkpoint(store)
        path = store.folder / f"{self.ledger.id}.jsonl"
        path.write_text(path.read_text().replace('"count":', '"count":1'))
        self.assertIn("控えの署名が合わない", self.ledger.verify(store))

    def test_A16_全操作に発端と主体と規則がある(self):
        self.go()
        kinds = [e["type"] for e in self.ledger.events(self.run_id)]
        self.assertEqual(kinds[0], "run.created")
        for kind in ("stage.requested", "stage.authorized", "stage.result", "candidate.state", "gate.verdict"):
            self.assertIn(kind, kinds)
        for e in self.ledger.events(self.run_id):
            self.assertEqual(contracts.check("event", e), [])

    def test_退避した写しは鎖に通る(self):
        self.go()
        from omega_agent_tools.engine.ledger import Ledger
        self.ledger.snapshot(self.tmp / "copy.db")
        copy = Ledger(self.tmp / "copy.db")
        self.assertEqual(copy.events(), self.ledger.events())
        self.assertEqual([p for p in copy.verify() if "控え" not in p], [])
        copy.close()


class 保護と秘密(SuitCase):
    def test_A20_別名でもリンクでも保護対象を断る(self):
        guarded = self.tmp / "guarded"
        shutil.copytree(self.repo, guarded)
        (self.tmp / "alias").symlink_to(guarded)
        (paths.home() / "protected.yaml").write_text(json.dumps({"protected": [{"id": "g", "name": "守る物", "match": {"paths": [str(guarded)], "patterns": ["night[ _-]?bridge"]}}]}))
        before = sorted(p.name for p in guarded.rglob("*"))
        for over in ({"repo": str(guarded)}, {"repo": str(self.tmp / "alias")}, {"goal": f"{guarded}/x を直す"}, {"goal": "Night Bridge を再起動する"}):
            with self.subTest(over=over), self.assertRaises(run.Halt) as e:
                self.go(**over)
            self.assertEqual(e.exception.exit, 10)
        self.assertEqual((self.calls(), before), ([], sorted(p.name for p in guarded.rglob("*"))))

    def test_手元の一覧があれば仮置きは外れ_無ければ実行を止める(self):
        local = paths.home() / "protected.yaml"
        local.unlink(missing_ok=True)
        self.assertEqual(([p["id"] for p in protected.entries()], protected.ready()), (["local"], False))
        local.write_text(json.dumps({"protected": [{"id": "svc", "name": "稼働系", "match": {"patterns": ["svc"]}}]}))
        self.assertEqual(([p["id"] for p in protected.entries()], protected.ready()), (["svc"], True))
        local.write_text(json.dumps({"protected": [{"id": "none", "name": "守る物は無い", "match": {"paths": []}}]}))
        self.assertTrue(protected.ready())

    def test_秘密の形と実値(self):
        env = {"HTTPS_PROXY": "http://bob12345:pa%24sw0rd@p:1", "PATH": "/bin", "MY_TOKEN": "tok-abcdefgh"}  # push-check: fixture
        got = redact.secret_values(env)
        self.assertEqual(set(got), {"bob12345", "pa%24sw0rd", "pa$sw0rd", "tok-abcdefgh"})
        text, n = redact.mask("x pa$sw0rd https://u:longpw@h/ ghp_abcdefghijkl 普通の文", got)  # push-check: fixture
        self.assertEqual(text, "x [伏せ字] https://[伏せ字]@h/ [伏せ字] 普通の文")

    def test_執筆の資料はコーディングのパケットに入らない(self):
        base = [packet.discipline(), packet.role("planner"), packet.part("task", "t", "x", trust="owner")]
        kw = dict(run_id="r", stage_id="s", role_name="planner", seat="x", level="L1", writable=[], wall_s=1, form="plan")
        for data_class in ("writing", "secret"):
            with self.assertRaises(packet.Refused):
                packet.build(base + [packet.part("source", "a", "本文", data_class, "untrusted")], domain="coding", **kw)
        with self.assertRaises(packet.Refused):
            packet.build(base[1:], domain="coding", **kw)
        self.assertEqual(packet.build(base, domain="coding", **kw), packet.build(base[::-1], domain="coding", **kw))

    def test_見張り用の偽の秘密がどこにも出ない(self):
        os.environ["CANARY_TOKEN"] = "canary-0f3b9a7c55d1"
        self.script(planner=['print(os.environ.get("CANARY_TOKEN", "見えない")); ' + PLAN], implementer=['open("app.py","w").write("def add(a, b):\\n    return a + b\\n"); print(1)'], reviewer=[PASS])
        self.go()
        self.assertEqual(self.code, 0)
        self.assertIn("見えない", (run.folder(self.run_id) / "stages/00-planner/reply.md").read_text())
        self.assertNotIn(b"canary-0f3b9a7c55d1", self.files())


class 席(SuitCase):
    def test_版と実行ファイルとモデルと人格のどれが変わっても失効(self):
        self.assertEqual(seats.card(seats.get("maker"))[0], "valid")
        me = self.tmp / "persona.md"
        me.write_text("a")
        for over in ({"host": {"version": "1.0.1"}}, {"pilot": {"model": "別"}}, {"persona": {"target": str(me), "format": "markdown"}}):
            self.seat("maker", "A系", ["propose", "read", "patch", "plan"], **over)
            self.assertEqual(seats.card(seats.get("maker"))[0], "none", over)
        self.seat("maker", "A系", ["propose", "read", "patch", "plan"])
        self.assertEqual(seats.card(seats.get("maker"))[0], "valid")
        (self.bin / "maker").write_text((self.bin / "maker").read_text() + "\n#")
        self.assertIn("実行ファイル", seats.card(seats.get("maker"))[2])

    def test_モデルか絶対パスが無ければ起動しない_ヘルプに無い旗も(self):
        for over in ({"pilot": {"model": None}}, {"host": {"binary": "maker"}}):
            self.seat("maker", "A系", ["propose", "read", "patch"], **over)
            with self.assertRaises(seats.SeatError):
                seats.launch_argv(seats.get("maker"), write=False, workdir=self.repo)
        seat = seats.get("other")
        with self.assertRaises(seats.SeatError) as e:
            seats.check_flags(seat, ["x", "--standalone"], "usage: --mode --model")
        self.assertEqual(e.exception.name, "FLAG_INVALID")
        seat["launch"]["verified_flags"] = ["--standalone"]
        seats.check_flags(seat, ["x", "--standalone"], "")

    def test_架空の席は定義だけで足して外せる(self):
        self.seat("third", "C系", ["propose", "read", "plan"])
        self.card("third")
        self.go(seats={"planner": "third", "implementer": "maker", "reviewer": "other"})
        self.assertEqual((self.code, len([c for c in self.calls() if c.startswith("third ")])), (0, 1))
        (paths.home() / "seats/third.yaml").unlink()
        self.assertNotIn("third", seats.all_seats())

    def test_core_に席の名前を書いていない(self):
        root = paths.Path(run.__file__).resolve().parents[1]
        for name in ("engine", "govern", "cockpit"):
            for path in (root / name).rglob("*.py"):
                for word in ("opencode", "openclaw", "claude", "codex"):
                    self.assertNotIn(word, path.read_text().lower().replace(".claude/", ""), path)

    def test_ウェブ器の返答は札で照合する(self):
        parts = [packet.discipline(), packet.role("planner"), packet.part("task", "t", "x", trust="owner")]
        request, data = packet.build(parts, run_id="R-1", stage_id="s", role_name="planner", seat="web", level="L0", domain="coding", writable=[], wall_s=1, form="plan")
        out = packet.export(request, data, self.tmp / "hand")
        tag = out.read_text().strip().splitlines()[-1].split(": ", 1)[1]
        self.assertEqual(packet.import_reply(self.tmp / "hand", tag + "\n答え")[1], "答え")
        for bad in ("答え", tag.replace("R-1", "R-2") + "\n答え", tag[:-1] + "0\n答え", tag + "\n"):
            with self.assertRaises(packet.Refused):
                packet.import_reply(self.tmp / "hand", bad)


if __name__ == "__main__":
    unittest.main()
