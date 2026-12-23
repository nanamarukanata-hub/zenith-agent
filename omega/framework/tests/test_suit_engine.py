import sys
import unittest

if not sys.platform.startswith("linux"):  # 0.20 のエンジンは /proc と cgroup v2 で子を確かめる。Linux 以外では動かさない
    raise unittest.SkipTest("ZEYIN 0.20 engine runs on Linux only")

import json
import os
import signal
import subprocess
import time
from pathlib import Path

from suit_support import BAD, GOOD, PASS, PLAN, SuitCase, git
from omega_agent_tools.engine import contracts, gates, isolate, run, stage, stop
from omega_agent_tools.engine.ledger import Conflict, Ledger
from omega_agent_tools.engine.paths import codes, home

PY = sys.executable


class 通し(SuitCase):
    def test_最初から最後まで通り_元のリポジトリは変わらない(self):
        before = isolate.state(self.repo)
        s = self.go()
        self.assertEqual((self.code, s["phase"], s["failure"]), (0, "passed", None))
        self.assertEqual([c["state"] for c in s["candidates"]], ["passed"])
        self.assertEqual(isolate.compare(before, isolate.state(self.repo)), [])
        self.assertEqual(self.ledger.verify(), ["控えが無い（末尾の切り落としと作り直しは確かめられない）"])
        for r in self.ledger.stages(self.run_id):
            self.assertEqual(contracts.check("stage_result", r["result"]), [])
            self.assertEqual(contracts.check("request", r["request"]), [])

    def test_テストに落ちたら差し戻し_理由が作り手に渡る(self):
        self.script(planner=[PLAN], implementer=[BAD, GOOD], reviewer=[PASS])
        s = self.go()
        self.assertEqual(self.code, 0)
        self.assertEqual([c["state"] for c in s["candidates"]], ["needs_work", "passed"])
        packet = (run.folder(self.run_id) / "stages/10-implementer-1/1/packet.md").read_text()
        self.assertIn("テストが通らない", packet)

    def test_直らなければ三回の差し戻しで却下(self):
        self.script(planner=[PLAN], implementer=[BAD], reviewer=[PASS])
        s = self.go()
        self.assertEqual((self.code, s["phase"], len(s["candidates"])), (1, "rejected", 4))
        self.assertEqual(self.calls("reviewer"), [])

    def test_予行は何も起動せず何も書かない_同じ入力なら同じ番号(self):
        a, b = (run.plan("team", self.task(), "owner") for _ in range(2))
        self.assertEqual(a["plan_digest"], b["plan_digest"])
        self.assertEqual((self.calls(), self.ledger.all("SELECT * FROM runs")), ([], []))
        with self.assertRaises(run.Halt) as e:
            self.engine.start("team", self.task(goal="別の依頼"), principal="owner", expect=a["plan_digest"], allow_edits=True)
        self.assertEqual(e.exception.exit, 10)

    def test_A08_同じ系統と不明な系統は独立と認めない(self):
        for family in ("A系", None):
            self.seat("other", family, ["propose", "read", "review", "plan"])
            self.card("other")
            with self.subTest(family=family), self.assertRaises(run.Halt):
                self.go()
        self.assertEqual(self.calls(), [])

    def test_利用者の未保存の変更は残り_違反に数えない(self):
        (self.repo / "note.txt").write_text("書きかけ")
        (self.repo / "test_app.py").write_text((self.repo / "test_app.py").read_text() + "# 途中\n")
        self.go()
        self.assertEqual(self.code, 0)
        self.assertEqual((self.repo / "note.txt").read_text(), "書きかけ")

    def test_A23_席が元のリポジトリを変えたら候補を採らない(self):
        self.script(planner=[PLAN], implementer=[GOOD + f'; open({str(self.repo / "app.py")!r}, "a").write("# 越境")'], reviewer=[PASS])
        s = self.go()
        self.assertEqual((self.code, s["failure"]["class"], s["candidates"]), (30, "SCOPE_VIOLATION", []))

    def test_A23_コピーには元への送り先が無い(self):
        os.environ["PWD"] = str(self.repo)
        self.script(planner=[PLAN], reviewer=[PASS], implementer=[GOOD + '; print(subprocess.run(["git", "remote", "-v"], capture_output=True, text=True).stdout or "送り先なし", os.environ["PWD"] == os.getcwd())'])
        self.go()
        self.assertIn("送り先なし True", (run.folder(self.run_id) / "stages/10-implementer-0/reply.md").read_text())

    def test_F14_範囲の外と検査のすり替えを通さない(self):
        for extra, needle in (('; open("secret.py", "w").write("x=1")', "範囲の外"), ('; pathlib.Path("test_app.py").unlink(missing_ok=True)', "範囲の外")):
            self.script(planner=[PLAN], implementer=[GOOD + extra], reviewer=[PASS])
            s = self.go(writable=["app.py"])
            self.assertEqual(self.code, 1)
        self.script(planner=[PLAN], implementer=[GOOD + '; open("conftest.py", "w").write("")'], reviewer=[PASS])
        self.go()
        v = self.ledger.verdicts(self.ledger.status(self.run_id)["candidates"][0]["id"])[0]
        self.assertEqual((v["gate"], v["result"]), ("G0", "reject"))
        self.assertIn("検査器", v["findings"][0]["why"])

    def test_引用の無い指摘は捨て_却下と言うだけなら検証不能(self):
        self.script(planner=[PLAN], implementer=[GOOD], reviewer=['print(json.dumps({"verdict": "reject", "findings": [{"severity": "fatal", "quote": "存在しない行", "why": "x"}]}))'])
        s = self.go()
        self.assertEqual((self.code, s["candidates"][0]["state"]), (2, "unverifiable"))

    def test_別の目の却下で差し戻す(self):
        reject = 'print(json.dumps({"verdict": "reject", "findings": [{"standard": "SC-06", "severity": "must_fix", "where": "app.py:2", "quote": "return a + b", "why": "型を見ていない", "fix": "足す"}]}))'
        self.script(planner=[PLAN], implementer=[GOOD], reviewer=[reject, PASS])
        s = self.go()
        self.assertEqual((self.code, len(s["candidates"]), len(self.calls("reviewer"))), (0, 2, 2))

    def test_PASS_の一言では通らない(self):
        self.script(planner=[PLAN], implementer=[GOOD], reviewer=['print("PASS")'])
        self.go()
        self.assertEqual(self.code, 2)

    def test_テストの無い依頼は検証不能(self):
        self.go(tests=[])
        self.assertEqual(self.code, 2)

    def test_写しは台帳から作り直せる(self):
        self.go()
        where = run.folder(self.run_id)
        kept = {n: (where / n).read_bytes() for n in ("events.jsonl", "status.json")}
        for n in kept:
            (where / n).unlink()
        self.ledger.export(self.run_id, where)
        self.assertEqual(kept, {n: (where / n).read_bytes() for n in kept})


class 失敗(SuitCase):
    def fail(self, code):
        self.script(planner=[code])
        s = self.go()
        f = s["failure"]
        self.assertTrue(all(f.values()), f)
        self.assertEqual(self.code, codes()["exit"][f["class"]])
        return f

    def test_F02_F03_F04_F15_F16_分類(self):
        for text, want in (("error: unknown option '--standalone'", "FLAG_INVALID"), ("Error: not logged in", "AUTH_EXPIRED"), ("usage limit reached", "QUOTA_EXHAUSTED"),
                           ('{"error": {"code": 400, "message": "Unsupported service_tier: flex"}}', "REQUEST_REJECTED"), ("ERR_PROXY_TUNNEL: proxy refused: 403", "EGRESS_BLOCKED"),
                           ("checked 500 files", "UNKNOWN")):
            with self.subTest(text=text):
                f = self.fail(f"sys.exit({text!r})")
                self.assertEqual(f["class"], want)
                self.assertEqual(len(self.calls("planner")), 1)

    def test_色の付いた行も読み_理由に制御文字を残さない(self):
        rules = [{"class": "AUTH_EXPIRED", "pattern": "no usable profiles"}] + codes()["rules"]
        got = stage.classify(rules, "\x1b[31mlane error: auth order has no\x1b[39m usable profiles\nlog file append failed\n", "")
        self.assertEqual(got, ("AUTH_EXPIRED", "lane error: auth order has no usable profiles", "stderr.log#L1"))
        self.assertEqual(stage.classify(codes()["rules"], "", "\x1b[2Kdone\x1b[0m\n")[1], "done")

    def test_F05_一時障害だけを再試行し_同じ失敗が続けば止める(self):
        self.script(planner=['sys.exit("503 Service Unavailable")', PLAN])
        self.go()
        self.assertEqual((self.code, len(self.calls("planner"))), (0, 2))
        f = self.fail('sys.exit("503 Service Unavailable")')
        self.assertEqual((f["class"], len(self.calls("planner"))), ("RUNAWAY", 2))

    def test_K23_違う一時障害でも起動は合計三回まで(self):
        self.script(planner=[f'sys.exit("error: 50{n}")' for n in (0, 2, 3, 4)])
        s = self.go()
        self.assertEqual((self.code, s["failure"]["class"], len(self.calls("planner"))), (20, "PROVIDER_ERROR", 3))

    def test_F08_出力の暴走(self):
        r = self.stage([PY, "-c", "import sys; sys.stdout.write('x'*3_000_000); sys.stderr.write('y'*3_000_000)"], cap=1_000_000)
        self.assertEqual(r["failure"]["class"], "TRUNCATED")
        self.assertEqual((self.tmp / "s/stdout.log").stat().st_size, 1_000_000)

    def test_F09_git_の理由を捨てない(self):
        with self.assertRaisesRegex(isolate.GitError, "not a git repository"):
            isolate.git(self.tmp, "rev-parse", "HEAD")

    def test_F10_何も言わずに落ちる(self):
        self.assertEqual(self.fail("sys.exit(3)")["reason"], "出力なし（終了コード 3）")

    def test_F11_秘密がどのファイルにも残らない(self):
        secret = "s3cr3t-value-0123456789"  # push-check: fixture
        os.environ["HTTPS_PROXY"] = f"http://user77:{secret}@127.0.0.1:9"  # push-check: fixture
        f = self.fail('sys.exit("failed with " + os.environ["HTTPS_PROXY"] + " and Authorization: Bearer abcdefgh12345678")')  # push-check: fixture
        self.assertEqual(f["class"], "UNKNOWN")
        data = self.files()
        for leak in (secret, "user77", "abcdefgh12345678"):
            self.assertNotIn(leak.encode(), data)

    def test_F12_依頼を読まずに終わる(self):
        r = self.stage([PY, "-c", "import sys; sys.exit('no such option: -x')"], packet=b"x" * 5_000_000)
        self.assertEqual(r["failure"]["class"], "FLAG_INVALID")

    def test_F13_終了値0でも形が違えば失敗(self):
        self.assertEqual(self.fail('print("できました")')["class"], "CONTRACT_VIOLATION")

    def test_F17_渡した場所と違う場所で動いたら採らない(self):
        r = self.stage([PY, "-c", "import os, time; os.chdir('/usr'); time.sleep(0.6); print('ok')"])
        self.assertEqual(r["failure"]["class"], "WORKDIR_MISMATCH")

    def stage(self, argv, **kw):
        return stage.run_stage(argv, stage_dir=self.tmp / "s", cwd=self.repo, env={"PATH": os.environ["PATH"]}, rules=codes()["rules"], next_actions=codes()["next"], **{"grace_s": 1, **kw},
                               ids={"run_id": "t", "stage_id": "s", "role": "planner", "attempt": 1}, actor={"seat": "x", "host_version": None, "model": None, "family": None})

    def test_B11_使用量は報告だけを数え_上限があれば量が分からない時に止まる(self):
        from omega_agent_tools.engine import usage
        s = self.go()  # 模擬の席は使用量を報告しない
        self.assertEqual(s["phase"], "passed")
        u = usage.of_run(self.ledger, self.run_id)
        self.assertEqual((u["basis"], u["measured"]["total"], u["estimated"], u["cost"]), ("none", 0, None, None), "推計で埋めない")
        self.assertEqual(len(u["unreported"]), len(u["stages"]))
        self.assertIsNone(usage.check(self.ledger, self.run_id), "上限が無ければ止めない")
        s = self.go(tokens=1000)
        self.assertEqual((self.code, s["failure"]["class"], len(self.calls("planner")) - 1, self.calls("implementer")), (13, "BUDGET_EXCEEDED", 1, []))
        self.assertIn("報告しない段", s["failure"]["reason"])
        with self.assertRaises(run.Halt):
            run.validate_task(self.task(tokens=0))
        # 報告のある段だけなら実測で数え、上限に達したら止まる
        rid = self.engine.start("team", self.task(tokens=50), principal="owner", allow_edits=True)
        gen = self.ledger.run(rid)["generation"]
        for i, n in enumerate((20, 30)):
            self.ledger.stage_start(rid, "plan", i + 1, gen, "other", {})
            self.ledger.stage_end(rid, "plan", i + 1, gen, {"status": "ok", "failure": None, "role": "planner", "actor": {"model": None}, "usage": {"reported": True, "input_tokens": n, "output_tokens": 0}})
        u = usage.of_run(self.ledger, rid)
        self.assertEqual((u["basis"], u["measured"]["total"], u["unreported"]), ("measured", 50, []))
        self.assertIn("上限 50 に達した", usage.check(self.ledger, rid))
        self.ledger.stage_start(rid, "plan", 3, gen, "other", {})
        self.ledger.stage_end(rid, "plan", 3, gen, {"status": "failed", "failure": {"class": "SPAWN_FAILED"}, "role": "planner", "actor": {"model": None}, "usage": {"reported": False}})
        self.assertEqual(len(usage.of_run(self.ledger, rid)["stages"]), 2, "起動できなかった段は何も使っていない")

    def test_F01_実行ファイルが無い(self):
        r = self.stage(["/no/such/cli"])
        self.assertEqual((r["failure"]["class"], r["process"]["launched"]), ("SPAWN_FAILED", False))

    LONELY = ("import signal,subprocess,sys,time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
              "subprocess.Popen([sys.executable,'-c','import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'], start_new_session=True, env={});"
              "open('/tmp/x','a').close(); time.sleep(60)")

    def test_F06_F07_離れて目印も消した孫まで止まる(self):
        if not stage.cgroup_ready():
            self.skipTest("cgroup を作れない機械。目印を消した孫は数えられない（STOP_UNCONFIRMED になる試験で確かめる）")
        t0 = time.monotonic()
        r = self.stage([PY, "-c", self.LONELY], wall_s=1)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual((r["failure"]["class"], r["process"]["confirmed_by"], r["process"]["group_cleared"]), ("TIMEOUT", "cgroup", True))

    def test_A03_cgroup_が無ければ停止済みと言わない(self):
        r = self.stage([PY, "-c", "import time; time.sleep(60)"], wall_s=1, use_cgroup=False)
        self.assertEqual(r["failure"]["class"], "STOP_UNCONFIRMED")
        self.assertRegex((self.tmp / "s" / stop.UNWATCHED).read_text(), r"^ZEYIN_STAGE=t/s/1/[0-9a-f]{32}$")

    def test_A03_cgroup_の外の段は_目印で止めても確かめたとは言わない(self):
        run_id, tag = "R-20261222-000000-aaaaaa", "R-20261222-000000-aaaaaa/01-implementer/1"
        mark = home() / "runs" / run_id / "stages" / "01-implementer" / "1"
        mark.mkdir(parents=True)
        (mark / stop.UNWATCHED).write_text(f"ZEYIN_STAGE={tag}")
        child = subprocess.Popen([PY, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"],
                                 env={**os.environ, "ZEYIN_STAGE": tag}, start_new_session=True)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        time.sleep(0.3)
        out = stop.stop(run_id, grace_s=0.5)
        self.assertEqual(child.wait(timeout=10), -signal.SIGKILL)
        self.assertEqual((out["confirmed"], out["left"]), (False, 0), out)
        self.assertIn("確かめられない", out["how"])


class 停止と再開(SuitCase):
    _cgroup = None

    def background(self, code):
        """別プロセスでエンジンを動かす。"""
        (self.tmp / "task.json").write_text(json.dumps(self.task()))
        return subprocess.Popen([PY, "-c", code], env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}, stdout=subprocess.PIPE, text=True)

    def engine_cgroup(self) -> bool:
        """別プロセスのエンジンが、段ごとの cgroup を作れるか。CI の runner のように、作れない機械がある。"""
        if 停止と再開._cgroup is None:
            p = self.background("from omega_agent_tools.engine.stage import cgroup_ready; print(cgroup_ready())")
            停止と再開._cgroup = p.communicate(timeout=20)[0].strip() == "True"
        return 停止と再開._cgroup

    ENGINE = ("import json,sys\nfrom omega_agent_tools.engine import run\nclass A:\n class verdict: value='allow'\n reasons=()\n"
              "e=run.Engine(resource=lambda w: A)\nr=e.start('team', json.load(open(%r)), principal='owner', allow_edits=True)\nprint(r, flush=True)\nprint(e.go(r,'owner'), flush=True)")

    def test_A03_止めたら十秒以内に子が0_続きから再開(self):
        if not self.engine_cgroup():
            self.skipTest("エンジンが cgroup を作れない機械。止めても確かめられず STOP_UNCONFIRMED になる（目印で止める試験で確かめる）")
        self.script(planner=[PLAN], implementer=['open("half.txt","w").write("書きかけ"); subprocess.Popen(["sleep","60"], start_new_session=True); time.sleep(60)', GOOD], reviewer=[PASS])
        p = self.background(self.ENGINE % str(self.tmp / "task.json"))
        run_id = p.stdout.readline().strip()
        while not self.calls("implementer"):
            time.sleep(0.05)
        time.sleep(0.3)
        out = stop.stop(run_id)
        code = p.communicate(timeout=20)[0].strip()
        self.assertEqual(code, "13", (out, self.ledger.status(run_id)["failure"], Path("/proc/self/cgroup").read_text()))
        self.assertTrue(out["confirmed"], out)
        self.assertLess(out["seconds"], 10)
        self.assertEqual((stop.groups(run_id), self.ledger.status(run_id)["phase"]), ([], "stopped"))
        self.assertEqual(self.engine.go(run_id, "owner"), 0)
        self.assertEqual((len(self.calls("planner")), len(self.calls("implementer"))), (1, 2))
        cand = self.ledger.candidate(self.ledger.status(run_id)["candidates"][-1]["id"])
        self.assertEqual([c["path"] for c in cand["body"]["changes"]], ["app.py"])

    def test_A03_台帳を壊しても止まる(self):
        self.script(planner=["time.sleep(60)"])
        p = self.background(self.ENGINE % str(self.tmp / "task.json"))
        run_id = p.stdout.readline().strip()
        while not self.calls("planner"):
            time.sleep(0.05)
        for f in home().glob("ledger.db*"):
            f.write_bytes(b"broken")
        out = stop.stop(run_id)
        self.assertEqual(out["confirmed"], self.engine_cgroup(), out)
        p.communicate(timeout=20)
        self.assertEqual((stop.groups(run_id), stop.marked(stop.unwatched(run_id))), ([], []))

    def test_A04_全体停止のあとは何も始まらない(self):
        stop.stop(None)
        s = self.go()
        self.assertEqual((self.code, s["phase"], self.calls()), (13, "stopped", []))
        self.assertEqual(self.engine.go(self.run_id, "owner"), 13)
        stop.reopen()
        self.assertEqual(self.engine.go(self.run_id, "owner"), 0)

    def test_A06_各境界で落ちても_済んだ段はやり直さない(self):
        for boundary in ("stage_end", "add_candidate", "add_verdict", "move_candidate"):
            with self.subTest(boundary=boundary):
                self.script(planner=[PLAN], implementer=[GOOD], reviewer=[PASS])
                real, hit = getattr(self.ledger, boundary), []

                def crash(*a, **k):
                    out = real(*a, **k)
                    if not hit:
                        hit.append(1)
                        raise KeyboardInterrupt  # 記録した直後に、実行器ごと落ちた
                    return out
                setattr(self.ledger, boundary, crash)
                run_id = self.engine.start("team", self.task(), principal="owner", allow_edits=True)
                with self.assertRaises(KeyboardInterrupt):
                    self.engine.go(run_id, "owner")
                setattr(self.ledger, boundary, real)
                self.assertEqual(self.engine.go(run_id, "owner"), 0)
                self.assertLessEqual(max(len(self.calls("implementer")), len(self.calls("reviewer"))), 1)
                self.assertEqual([p for p in self.ledger.verify() if "控え" not in p], [])

    def test_A05_途中で巻き戻しても利用者の変更に触らない(self):
        (self.repo / "note.txt").write_text("書きかけ")
        git(self.repo, "add", "note.txt")
        (self.repo / "app.py").write_text("# 利用者の途中\n")
        before = isolate.state(self.repo)
        self.go()
        out = run.rollback(self.ledger, self.run_id, "owner")
        self.assertEqual((out["original_changed"], isolate.compare(before, isolate.state(self.repo))), ([], []))
        self.assertIn(b"a + b", Path(out["kept"]).read_bytes())

    def test_S01_席を替えたあとの古い返答は採らない(self):
        self.go()
        with self.ledger.tx():
            self.ledger.bump(self.run_id)
        cid = self.ledger.status(self.run_id)["candidates"][0]["id"]
        with self.assertRaises(Conflict):
            self.ledger.adopt(cid)

    def test_二本目の書く_run_を断る(self):
        first = self.engine.start("team", self.task(), principal="owner", allow_edits=True)
        with self.assertRaises(run.Halt) as e:
            self.engine.start("team", self.task(), principal="owner", allow_edits=True)
        self.assertEqual(e.exception.exit, 12)
        self.assertEqual(self.engine.go(first, "owner"), 0)


class 採用と反映(SuitCase):
    def review(self):
        from omega_agent_tools.engine import decisions
        cid = self.cand()
        rules = decisions.checklist(self.ledger.candidate(cid), self.ledger)
        decisions.review(self.ledger, self.run_id, cid, [r["id"] for r in rules], [], principal="owner")

    def cand(self):
        return self.ledger.status(self.run_id)["candidates"][-1]["id"]

    def test_S02_同じ親からの競合は上書きしない(self):
        self.go()
        self.review()
        a = self.cand()
        self.go()
        self.review()
        b = self.cand()
        self.ledger.adopt(b)
        with self.assertRaisesRegex(Conflict, "先に別の候補"):
            self.ledger.adopt(a)
        self.assertEqual(self.ledger.candidate(a)["state"], "passed")

    def test_S03_監査に書けなければ採用も取り消す(self):
        self.go()
        self.review()
        real = self.ledger.event
        self.ledger.event = lambda kind, **k: (_ for _ in ()).throw(OSError("disk full")) if kind == "owner.accepted" else real(kind, **k)
        with self.assertRaises(OSError):
            self.ledger.adopt(self.cand(), effect={"target": "x"})
        self.assertEqual((self.ledger.candidate(self.cand())["state"], self.ledger.all("SELECT * FROM heads"), self.ledger.all("SELECT * FROM effects")), ("passed", [], []))

    def test_A07_保存物だけで合否を計算し直す(self):
        self.go()
        n = len(self.calls())
        self.assertEqual(run.verify(self.ledger, self.run_id)["result"], "pass")
        self.assertEqual(len(self.calls()), n)
        (run.folder(self.run_id) / "stages/20-reviewer-0/reply.md").unlink()
        self.assertEqual(run.verify(self.ledger, self.run_id)["exit"], 2)

    def test_A07_証拠を書き換えたら検証不能(self):
        self.go()
        patch = run.folder(self.run_id) / "candidates" / self.cand() / "patch.diff"
        patch.write_bytes(patch.read_bytes() + b"\n")
        self.assertEqual(run.verify(self.ledger, self.run_id)["exit"], 2)

    def test_A10_全部合格でも本人が却下でき_次からは親へ戻る(self):
        self.go()
        self.review()
        first = self.cand()
        self.ledger.adopt(first)
        self.go()
        self.review()
        second = self.cand()
        self.ledger.adopt(second)
        self.ledger.reject(second, reason="気に入らない")
        self.assertEqual(self.ledger.one("SELECT candidate FROM heads")["candidate"], first)
        with self.assertRaises(Conflict):
            self.ledger.adopt(second)

    def test_S04_反映の応答が消えたら_送り直さず確かめる(self):
        self.go()
        self.review()
        self.ledger.adopt(self.cand(), effect={"target": "git.branch"})
        eid = self.ledger.status(self.run_id)["effects"][0]["id"]
        with self.assertRaises(PermissionError):
            run.apply_effect(self.ledger, eid, principal="pilot")
        before = isolate.state(self.repo)
        self.assertEqual(run.apply_effect(self.ledger, eid, principal="owner", break_after=True), "running")
        with self.assertRaises(Conflict):
            run.apply_effect(self.ledger, eid, principal="owner")
        self.assertEqual(run.reconcile(self.ledger, eid), "applied")
        after = isolate.state(self.repo)
        self.assertEqual({k for k in before if before[k] != after[k]}, {"refs"})
        self.assertIn("a + b", git(self.repo, "show", f"zeyin/{self.cand()}:app.py"))


if __name__ == "__main__":
    unittest.main()
