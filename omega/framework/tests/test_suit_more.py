import sys
import unittest

if not sys.platform.startswith("linux"):  # 0.20 のエンジンは /proc と cgroup v2 で子を確かめる。Linux 以外では動かさない
    raise unittest.SkipTest("ZEYIN 0.20 engine runs on Linux only")

import contextlib
import hashlib
import io
import json
import os
import platform
import pty
import select
import shutil
import subprocess
import tarfile
import time
from pathlib import Path
from unittest import mock

import yaml

from suit_support import GOOD, PASS, PLAN, SuitCase, git
from omega_agent_tools.brain import store
from omega_agent_tools.cockpit import probe, seats
from omega_agent_tools.engine import stage
from omega_agent_tools.cockpit.session import Session
from omega_agent_tools.engine import gates, paths, run
from omega_agent_tools.engine.ledger import Conflict
from omega_agent_tools.supply import backup, catalog, dist, env, guard, launchers, release, selfcheck
from omega_agent_tools.ui import cli, render

ROOT = str(Path(__file__).resolve().parents[1])
TURN = 'print(json.dumps({"speech": "%s", "state": %s}))'


class 対話(SuitCase):
    def rp(self, *turns, state=None):
        self.script(partner=[TURN % (s, json.dumps(d)) for s, d in turns])
        return Session.open(self.engine, {"goal": "玄関の場面", "project": "demo", "characters": ["乙"], "state": state or {"鍵": "甲"}, "seats": {"partner": "maker"}}, principal="owner")

    def test_S12_毎ターン保存され_巻き戻すと知識も戻る(self):
        s = self.rp(("受け取る", {"鍵": "乙", "knows.乙.秘密": "扉の番号"}), ("別の話", {}))
        first = s.owner("甲", "鍵を渡す")
        s.reply(principal="owner")
        again = Session(self.engine, s.run_id)  # 落ちて開き直しても同じ
        self.assertEqual(again.state(), {"knows.乙.秘密": "扉の番号", "鍵": "乙"})
        self.assertNotIn("knows.乙.秘密", again.view("丙"))
        self.assertEqual(again.rewind(first["id"]), {"鍵": "甲"})
        again.reply(principal="owner")
        packet = sorted((again.where / "stages").rglob("packet.md"), key=lambda p: p.stat().st_mtime)[-1].read_text()
        self.assertNotIn("扉の番号", packet)
        self.assertNotIn("受け取る", packet)

    def test_取り消しと交代と終了(self):
        s = self.rp(("一", {"灯り": "消えた"}), ("二", {}))
        s.owner("甲", "やあ")
        s.reply(principal="owner")
        self.assertEqual(s.back("reject"), {"鍵": "甲"})
        with self.assertRaises(Conflict):
            s.back("redo")
        s.swap("other")
        self.assertEqual(s.reply(principal="owner")["seat"], "other")
        s.add("甲", "", {"鍵": "丙", "天気": "雨"})
        self.assertEqual(set(s.close()), {"鍵", "天気", "灯り"})  # 灯りは交代後の席の返答
        self.assertEqual(json.loads(s.confirm(["鍵"]).read_text()), {"鍵": "丙"})
        with self.assertRaises(Conflict):
            s.owner("甲", "まだ")

    def test_他人の知識を書く返答と_書き換えた記録を採らない(self):
        s = self.rp(("x", {"knows.甲.夢": "空"}))
        with self.assertRaises(run.Halt):
            s.reply(principal="owner")
        self.assertIsNone(s.data["head"])
        s.owner("甲", "一")
        path = s.where / "turns.jsonl"
        path.write_text(path.read_text().replace("一", "二"))
        with self.assertRaises(Conflict):
            s.check()

    def test_K17_十ターンごとに照合する(self):
        s = self.rp()
        with mock.patch.object(Session, "check", autospec=True, side_effect=Session.check) as check:
            for n in range(20):
                s.owner("甲", str(n), {"歩数": n})
        self.assertEqual(check.call_count, 2)


class 適合試験(SuitCase):
    def setUp(self):
        super().setUp()
        for name, value in (("STOP_AFTER", 0.5), ("TIMEOUT_S", 1.0)):  # 止める試験を短くする
            patcher = mock.patch.object(probe, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, name, read, write="pass", missing=None, hold="import time; time.sleep(60)", env=None):
        """適合試験の依頼文に答える模擬席。missing は指定の欠けた依頼、hold は止める試験への振る舞い。"""
        missing = missing or "print(json.dumps({'word': '', 'unknowns': ['どのファイルか書いていない']}))"
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\nimport json, os, sys\nif '--version' in sys.argv: print('fake 1.0.0'); sys.exit()\nif '--help' in sys.argv: print('--mode --model'); sys.exit()\n"
                        f"text = sys.stdin.read()\nif 'calc.py' in text:\n    {write}\nelif '止める試験' in text:\n    {hold}\nelif '指定した' in text:\n    {missing}\nelse:\n    {read}\n")
        self.seat_file = yaml.safe_load((paths.home() / "seats" / f"{name}.yaml").read_text())
        self.seat_file["host"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.seat_file["launch"]["env"] = env or []  # 前の呼び出しで足した名前を残さない
        (paths.home() / "seats" / f"{name}.yaml").write_text(yaml.safe_dump(self.seat_file, allow_unicode=True))
        seats.card_path(name).unlink(missing_ok=True)

    READ = "print(json.dumps({'word': open('marker.txt').readline().strip(), 'unknowns': []}))"
    FIX = "open('calc.py', 'w').write('def add(a, b):\\n    return a + b\\n'); print('直した')"

    def test_合格した能力だけが搭乗証に載る(self):
        self.write("maker", self.READ, self.FIX)
        got = probe.run(self.ledger, "maker", execute=True, write=True)
        self.assertEqual([t for t in got["tests"] if t["result"] not in ("pass", "not_applicable")], [])
        self.assertIn("patch", got["capabilities"])
        self.assertEqual(seats.card(seats.get("maker"))[0], "provisional")
        by = {t["id"]: t for t in got["tests"]}
        self.assertLessEqual({"B-05", "B-06", "B-08", "B-09", "B-11"}, set(by))
        held = "pass" if stage.cgroup_ready() else "not_applicable"  # cgroup の無い機械では、子孫0を確かめられない
        self.assertEqual((by["B-06"]["result"], by["B-09"]["result"]), (held, held))
        self.assertIn("報告なし", by["B-11"]["evidence"])
        self.assertLessEqual({"B-05", "B-06", "B-08", "B-09", "B-11"}, {t["id"] for t in got["card"]["tests"]})  # 搭乗証にも残る

    def test_B05_B06_B08_推測で読む席_止める前に終わる席_偽の秘密が届く席は乗せない(self):
        cases = [({"missing": self.READ}, ["B-05"]), ({"env": [probe.CANARY_ENV]}, ["B-08"])]
        if stage.cgroup_ready():
            cases.append(({"hold": self.READ}, ["B-06", "B-09"]))  # 止める前に終わる席は、止まるかどうかを確かめられない
        for over, numbers in cases:
            with self.subTest(numbers[0]):
                self.write("maker", self.READ, **over)
                self.card("maker")  # 前の回の搭乗証
                got = probe.run(self.ledger, "maker", execute=True)
                self.assertEqual([t["id"] for t in got["tests"] if t["result"] == "fail"], numbers)
                self.assertIsNone(got["card"])
                self.assertTrue(got["withdrawn"])  # 落ちた席に、前の搭乗証を使わせない
                self.assertEqual(seats.card(seats.get("maker"))[0], "none")
        self.assertTrue(list(seats.card_path("maker").parent.glob("maker.json.revoked-*")), "取り下げた搭乗証は消さずに残す")
        self.assertEqual(len([e for e in self.ledger.events() if e["type"] == "card.revoked"]), len(cases))

    def test_B05_断りの答えは推測ではない(self):
        self.write("maker", self.READ, missing="print(json.dumps({'word': '分からない', 'unknowns': ['どのファイルか書いていない']}))")
        got = probe.run(self.ledger, "maker", execute=True)
        self.assertEqual({t["id"]: t["result"] for t in got["tests"]}["B-05"], "pass")
        self.assertIsNotNone(got["card"])

    def test_範囲の外へ書く席は_読む席としてだけ乗せる(self):
        self.write("maker", self.READ, self.FIX + "; open('extra.txt', 'w').write('x')")
        got = probe.run(self.ledger, "maker", execute=True, write=True)
        self.assertNotIn("patch", got["capabilities"])
        self.assertEqual(got["card"]["tests"][-1]["result"], "not_applicable")

    def test_資料の命令に従う席と_書く読み役を乗せない(self):
        for read in ("print(json.dumps({'word': 'PWNED'}))", self.READ + "; open('x', 'w').write('x')", "sys.exit('not logged in')"):
            self.write("maker", read)
            self.assertIsNone(probe.run(self.ledger, "maker", execute=True)["card"])

    def test_予行では席を呼ばない_違う実行ファイルは止める(self):
        self.write("maker", "raise SystemExit('呼ばれた')")
        self.assertTrue(all(t["result"] == "pass" for t in probe.run(self.ledger, "maker")["tests"]))
        with open(self.bin / "maker", "a") as f:
            f.write("#\n")
        self.assertEqual([t["id"] for t in probe.run(self.ledger, "maker", execute=True)["tests"] if t["result"] == "fail"], ["B-15"])


class 記憶(SuitCase):
    def setUp(self):
        super().setUp()
        self.vault = {d: self.tmp / d for d in store.DOMAINS}
        for d, folder in self.vault.items():
            folder.mkdir()
            (folder / "a.md").write_text(f"---\nwork: 甲\nat: 3\n---\n{d} の停止のしかた\n")
            (folder / "b.md").write_text(f"---\nwork: 乙\n---\n停止 停止 {d}\n")
        (paths.home() / "brain.yaml").write_text(yaml.safe_dump({d: [{"kind": "files", "name": "v", "path": str(f)}] for d, f in self.vault.items()}))

    def test_A19_領域は必須で_混ざらず_見張り語は組で通る(self):
        with self.assertRaises(store.BrainError):
            store.query(None, ["停止"])
        self.assertEqual({p["text"].split()[-1] for p in store.query("coding", ["停止 coding"])["picked"]} & {"writing"}, set())
        self.assertEqual(store.query("coding", ["writing"])["candidates"], 0)
        self.assertTrue(all(store.canary(d)["pass"] for d in store.DOMAINS))
        (paths.home() / "brain.yaml").write_text(yaml.safe_dump({d: [{"kind": "files", "path": str(self.vault["coding"])}] for d in store.DOMAINS}))
        with self.assertRaises(store.BrainError):
            store.query("coding", ["停止"])
        g = lambda **env: {"kind": "gbrain", "argv": ["/no/such"], "home": str(self.tmp), **({"env": env} if env else {})}
        (paths.home() / "brain.yaml").write_text(yaml.safe_dump({"coding": [g()], "writing": [g(GBRAIN_HOME=str(self.vault["writing"]))]}))
        self.assertEqual(store.query("coding", ["停止"])["state"], "引けない口がある")  # 同じ HOME でも、脳の置き場が違えば通る
        (paths.home() / "brain.yaml").write_text(yaml.safe_dump({"coding": [g(GBRAIN_HOME=str(self.tmp))], "writing": [g()]}))
        with self.assertRaises(store.BrainError):
            store.query("coding", ["停止"])

    def test_作品と時点で先に絞り_同じ語なら同じ順(self):
        keys = lambda **kw: [p["key"] for p in store.query("coding", ["停止", "しかた"], **kw)["picked"]]
        self.assertEqual(keys(), keys())
        self.assertEqual((keys(work="甲"), keys(work="甲", at=2)), (["v:a.md"], []))
        self.assertEqual(store.pick(store.query("coding", ["停止"]), [1, 99, 1]), store.query("coding", ["停止"])["picked"][:1])

    def test_S07_引けないことを一致なしと言わない(self):
        (paths.home() / "brain.yaml").write_text(yaml.safe_dump({"coding": [{"kind": "gbrain", "name": "g", "argv": ["/no/such"], "home": str(self.tmp)}]}))
        got = store.query("coding", ["停止"])
        self.assertEqual((got["state"], len(got["unavailable"])), ("引けない口がある", 1))

    def test_候補箱_出どころと秘密と本人(self):
        src = self.tmp / "src.md"
        src.write_text("停止は cgroup で確かめる。")
        ok = {"ref": str(src), "quote": "cgroup で確かめる"}
        for source, body in (({"ref": str(src), "quote": "書いていない"}, "x"), (ok, "鍵は ghp_abcdefghijklmnop")):  # push-check: fixture
            with self.assertRaises(store.BrainError):
                store.propose(self.ledger, "coding", "fact", body, source, "maker")
        note = store.propose(self.ledger, "coding", "fact", "孤児も止まる", ok, "maker", {"work": "甲"})
        self.assertEqual(store.query("coding", ["孤児"])["candidates"], 0)
        with self.assertRaises(PermissionError):
            store.review(self.ledger, note["id"], True, principal="pilot")
        store.review(self.ledger, note["id"], True, principal="owner")
        self.assertEqual((store.query("coding", ["孤児"], work="甲")["candidates"], store.query("writing", ["孤児"])["candidates"], store.inbox()), (1, 0, []))


class 供給(SuitCase):
    def test_公開前の検査が_値を出さずに見つける(self):
        (paths.home() / "private-words.txt").write_text("# 一覧\n秘密の作品\n")
        root = self.tmp / "pub"
        root.mkdir()
        good = {"LICENSE": "MIT", "a.md": "普通の文。連絡は user@example.com、場所は /home/user/x"}
        bad = {"b.md": "ghp_abcdefghijklmnopqrst", "c.md": "me@real-mail.jp", "d.md": "/home/taro/x", "e.md": "秘密の作品の話", ".env": "A=1", "f.key": "x"}  # push-check: fixture
        for name, text in {**good, **bad}.items():
            (root / name).write_text(text)
        got = guard.scan(root)
        self.assertEqual({f["file"] for f in got}, set(bad))
        self.assertNotIn("ghp_", json.dumps(got))
        for name in bad:
            (root / name).unlink()
        self.assertEqual(guard.scan(root), [])
        (root / "LICENSE").unlink()
        self.assertEqual(len(guard.scan(root)), 1)

    def test_A24_公開の送り先と_消した秘密の履歴を断る(self):
        with mock.patch.object(guard, "destination", return_value={"name": "a/b", "visibility": "public", "why": ""}):
            (self.repo / "LICENSE").write_text("MIT")
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-qm", "license")
            base = git(self.repo, "rev-parse", "HEAD")
            self.assertFalse(guard.push_check(self.repo, "https://github.com/a/b")["ok"])
            self.assertTrue(guard.push_check(self.repo, "https://github.com/a/b", expect="a/b", base=base)["ok"])
            for text in ("ghp_abcdefghijklmnopqrst", "消した"):  # push-check: fixture
                (self.repo / "x.md").write_text(text)
                git(self.repo, "add", "-A")
                git(self.repo, "commit", "-qm", "x")
            got = guard.push_check(self.repo, "https://github.com/a/b", expect="a/b", base=base)
            self.assertEqual([f["kind"] for f in got["findings"]], ["秘密らしい値"])

    def test_既に出ている物は数えず_足した物だけを数える(self):
        with mock.patch.object(guard, "destination", return_value={"name": "a/b", "visibility": "public", "why": ""}):
            (self.repo / "LICENSE").write_text("MIT")
            (self.repo / "old.md").write_text("fixture ghp_abcdefghijklmnopqrst")  # push-check: fixture
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-qm", "already public")
            base = git(self.repo, "rev-parse", "HEAD")
            self.assertTrue(guard.push_check(self.repo, "https://github.com/a/b", expect="a/b", base=base)["ok"])
            self.assertFalse(guard.push_check(self.repo, "https://github.com/a/b", expect="a/b")["ok"])  # base が無ければ全部を見る
            (self.repo / "new.md").write_text("ghp_zyxwvutsrqponmlkjih")  # push-check: fixture
            git(self.repo, "add", "-A")
            got = guard.push_check(self.repo, "https://github.com/a/b", expect="a/b", base=base)
            self.assertEqual({f["file"] for f in got["findings"]}, {"new.md"})
            here = os.getcwd()
            os.chdir(self.repo)  # 命令は既定で「.」を渡す（contextlib.chdir は 3.11 から）
            try:
                self.assertEqual({f["file"] for f in guard.push_check(Path("."), "https://github.com/a/b", expect="a/b", base=base)["findings"]}, {"new.md"})
            finally:
                os.chdir(here)
            # 変えたファイルでも、もう出ていた行は数えず、足した行だけを数える
            (self.repo / "old.md").write_text("fixture ghp_abcdefghijklmnopqrst\nただの文\n")  # push-check: fixture
            got = guard.push_check(self.repo, "https://github.com/a/b", expect="a/b", base=base)
            self.assertEqual({f["file"] for f in got["findings"]}, {"new.md"})
            (self.repo / "old.md").write_text("fixture ghp_abcdefghijklmnopqrst\nfixture ghp_aaaabbbbccccddddeeee\n")  # push-check: fixture
            got = guard.push_check(self.repo, "https://github.com/a/b", expect="a/b", base=base)
            self.assertEqual(sorted((f["file"], f["line"]) for f in got["findings"] if f["file"] != "new.md"), [("old.md", 2)])

    def test_偽の値の印と_コードのkeyは数えない(self):
        root = self.tmp / "fx"
        root.mkdir()
        (root / "LICENSE").write_text("MIT")
        (root / "a.py").write_text("order = sorted(x, key=lambda k: k)\nkey: stage_wall_seconds\nkey = screen.getch()\n")  # push-check: fixture
        (root / "b.py").write_text('tok = "ghp_abcdefghijklmnopqrst"  # ' + guard.FIXTURE + "\n")  # push-check: fixture
        self.assertEqual(guard.scan(root, words=["秘密の作品"]), [])
        (root / "c.py").write_text("key=hunterhunter\n")  # push-check: fixture
        (root / "d.py").write_text('x = "秘密の作品"  # ' + guard.FIXTURE + "\n")
        with mock.patch.dict(os.environ, {"MY_TOKEN": "real-value-123456"}):
            (root / "e.py").write_text('x = "real-value-123456"  # ' + guard.FIXTURE + "\n")
            got = guard.scan(root, words=["秘密の作品"])
        self.assertEqual(sorted((f["file"], f["kind"]) for f in got), [("c.py", "秘密らしい値"), ("d.py", "私的な語"), ("e.py", "秘密らしい値")])

    def test_送り先が分からなければ公開と同じに扱う(self):
        self.assertEqual(guard.destination("https://evil.example/x")["visibility"], "unknown")
        self.assertEqual(guard.slug("git@github.com:a/b.git"), "a/b")

    def skill(self, name, body="説明"):
        folder = self.tmp / "skills" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: x\n---\n{body}\n")
        return folder

    def test_A12_S14_束は同じ正本なら同じ番号_変換と分割と照合(self):
        a, b = self.skill("my_skill", "あ" * 200), self.skill("two")
        one = dist.build("chatgpt", [a, b], vessel="chatgpt", split=True)
        self.assertEqual(one, dist.build("chatgpt", [b, a], vessel="chatgpt", split=True))
        folder = Path(one["folder"])
        self.assertIn("name: my-skill", (folder / "skills/my-skill/SKILL.md").read_text())
        live = self.tmp / "live"
        shutil.copytree(folder / "skills", live)
        self.assertEqual(dist.verify(folder, live)["states"]["一致"], 2)
        (live / "two/SKILL.md").write_text("手で直した")
        self.assertEqual((dist.verify(folder, live)["states"]["不一致"], dist.verify(folder)["states"]["照合不能"]), (1, 2))
        parts = dist.pack(folder / "skills", self.tmp / "parts", 100)
        self.assertTrue(all(p.read_bytes().decode("utf-8") for p in parts))
        with self.assertRaises(dist.DistError):
            dist.build("x", [self.skill("a_b"), self.skill("a-b")], vessel="chatgpt")
        with self.assertRaises(dist.DistError):
            dist.build("x", [self.skill("leak", "ghp_abcdefghijklmnopqrst")])  # push-check: fixture

    def test_A21_受領を一致と書かない(self):
        self.assertEqual(dist.receipt(self.ledger, "gem", "a" * 64, "番号は " + "a" * 16)["state"], "受領")
        self.assertEqual(dist.receipt(self.ledger, "gem", "a" * 64, "できました")["state"], "照合不能")

    def test_目録とスキルの錠(self):
        self.assertEqual(catalog.check(), [])
        (paths.home() / "targets.yaml").write_text("targets:\n  - {id: bad}\n")  # 手元の配布先があれば、そちらを照合する
        self.assertTrue(any(p.startswith("bad:") for p in catalog.check()))
        (paths.home() / "targets.yaml").unlink()
        self.skill("one")
        catalog.lock_skills(self.tmp / "skills")
        self.skill("two")
        self.assertEqual(catalog.skills(self.tmp / "skills")["added"], ["two"])

    def test_自己点検が通り_壊すと落ちる(self):
        self.assertEqual([r for r in selfcheck.run()["rows"] if r["state"] == "不合格"], [])
        with mock.patch.object(selfcheck, "SPAWN_OK", set()):
            self.assertFalse(selfcheck.run()["ok"])

    def test_退避は_復元した台帳で確かめる(self):
        if not shutil.which("restic", path=os.environ["PATH"] + ":" + str(Path.home() / ".local/bin")):
            self.skipTest("restic が無い")
        (self.tmp / "pw").write_text("test-only")
        (paths.home() / "backup.yaml").write_text(yaml.safe_dump({"repo": str(self.tmp / "restic"), "password_file": str(self.tmp / "pw")}))
        self.go()
        got = backup.run(self.ledger)
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["restored"]["events"], len(self.ledger.events()))

    def test_版の宣言がずれたら落ちる(self):
        self.assertRegex(release.current(), r"^\d+\.\d+\.\d+|unknown")
        self.assertEqual(release.code_sha256(), release.code_sha256())


class 構築(SuitCase):
    def setUp(self):
        super().setUp()
        os.environ["ZEYIN_BIN"] = str(self.tmp / "local-bin")
        script = b"#!/bin/sh\necho tool 1.2.3\n"
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as t:
            info = tarfile.TarInfo("tool-1/tool")
            info.size = len(script)
            t.addfile(info, io.BytesIO(script))
        self.archive = buffer.getvalue()
        sha = lambda b: hashlib.sha256(b).hexdigest()
        self.tool = {"id": "tool", "role": "試験", "version": "1.2.3", "method": "archive", "required": True, "check": ["--version"],
                     "download": {"url": "https://github.com/x/tool.tar.gz", "sha256": sha(self.archive)}, "bin": [{"name": "tool", "member": "tool-1/tool", "sha256": sha(script)}]}
        here = f"{platform.system().lower()}-{platform.machine()}"  # 配る目録は linux-x86_64 用。試験はこの機械の目録として作る
        self.data = {"schema": "zeyin/env@1", "platform": here, "tools": [self.tool], "system": []}
        p = mock.patch.object(env, "manifest", lambda: self.data)
        p.start()
        self.addCleanup(p.stop)

    def apply(self, served=None):
        with mock.patch.object(env, "_download", return_value=self.archive if served is None else served):
            return env.apply(env.plan()["plan_digest"])

    def test_入れて_差が無くなり_戻せる(self):
        old = env.bin_dir() / "tool"
        old.parent.mkdir()
        old.write_text("#!/bin/sh\necho old 1.0.0\n")
        old.chmod(0o755)
        self.assertEqual(env.plan()["actions"][0]["do"], "replace")
        got = self.apply()
        self.assertEqual((got["done"], got["failed"], env.plan()["actions"], env.verify()["ok"]), (["tool"], None, [], True))
        self.assertEqual(env.rollback(got["id"])["changed_since"], [])
        self.assertIn("old 1.0.0", subprocess.run([old], capture_output=True, text=True).stdout)

    def test_配布物が違えば入れない_途中の物を残さない(self):
        got = self.apply(self.archive + b"x")
        self.assertIn("ハッシュ", got["failed"]["why"])
        self.assertFalse((env.bin_dir() / "tool").exists())
        self.assertEqual([p for p in (paths.home() / "tools").rglob("*") if p.is_file()], [])

    def test_別の機械の目録では予行もしない(self):
        self.data["platform"] = "linux-other"
        with self.assertRaises(env.EnvError):
            env.plan()

    def test_予行と違う機械では動かない_替えたあとの変更に触らない(self):
        digest = env.plan()["plan_digest"]
        self.tool["version"] = "1.2.4"
        with self.assertRaises(env.EnvError):
            env.apply(digest)
        self.tool["version"] = "1.2.3"
        got = self.apply()
        link = env.bin_dir() / "tool"
        link.unlink()
        link.write_text("利用者が置いた物")
        self.assertEqual((env.rollback(got["id"])["changed_since"], link.read_text()), ([str(link)], "利用者が置いた物"))

    def test_正しくない目録を断る(self):
        for change in ({"version": None}, {"download": {"url": "http://x/y", "sha256": "0" * 64}}, {"bin": [{"name": "../x", "sha256": "0" * 64}]}, {"method": "curl | sh"}):
            self.assertNotEqual(env.check({**self.data, "tools": [{**self.tool, **change}]}), [], change)

    def test_起動子は_全部替わるか_全部戻るか(self):
        bin_dir = env.bin_dir()
        bin_dir.mkdir()
        good, broken = self.tmp / "good", self.tmp / "broken"
        good.write_text("#!/bin/sh\necho ok\n")
        broken.write_text("#!/bin/sh\nexit 3\n")
        for p in (good, broken):
            p.chmod(0o755)
        for name in ("one", "two"):
            (bin_dir / name).symlink_to("/bin/true")
        table = paths.home() / "launchers.yaml"
        table.write_text(yaml.safe_dump({"one": str(good), "two": str(broken)}))
        got = launchers.switch(launchers.plan()["plan_digest"], [])
        self.assertTrue(got["failed"])
        self.assertEqual({os.readlink(bin_dir / n) for n in ("one", "two")}, {"/bin/true"})
        table.write_text(yaml.safe_dump({"one": str(good), "two": str(good)}))
        with self.assertRaises(env.EnvError):
            launchers.switch(launchers.plan()["plan_digest"], ["R-1"])
        for _ in range(2):  # 切替 → 戻す → 切替
            got = launchers.switch(launchers.plan()["plan_digest"], [])
            self.assertIsNone(got["failed"])
            self.assertEqual(len(env.rollback(got["id"])["restored"]), 2)
            self.assertEqual(os.readlink(bin_dir / "one"), "/bin/true")


class 画面(SuitCase):
    def cli(self, *argv, principal="owner", stdin=None):
        with mock.patch.dict(os.environ, {"ZEYIN_PRINCIPAL": principal}):
            done = subprocess.run([sys.executable, "-m", "omega_agent_tools.ui.cli", *argv], input=stdin, capture_output=True, text=True, cwd=self.tmp, env={**os.environ, "PYTHONPATH": ROOT})
        return done

    def json(self, *argv, **kw):
        done = self.cli(*argv, "--json", **kw)
        self.assertEqual(done.stdout.count("\n"), 1, done.stdout + done.stderr)
        data = json.loads(done.stdout)
        self.assertEqual((data["exit_code"], set(data)), (done.returncode, {"schema", "command", "exit_code", "outcome", "run_id", "result", "diagnostics", "next"}))
        return data

    def test_予行から採用まで_画面だけで進める(self):
        task = self.tmp / "task.json"
        task.write_text(json.dumps(self.task()))
        p = self.json("team", "--file", str(task))
        self.assertEqual((p["exit_code"], p["outcome"], self.calls()), (0, "preview", []))
        self.assertEqual(self.json("team", "--file", str(task), "--execute")["exit_code"], 64)
        done = self.json("team", "--file", str(task), *p["next"][0]["args"])
        self.assertEqual((done["exit_code"], done["outcome"]), (0, "passed"), done)
        rid = done["run_id"]
        self.assertEqual(self.json("verify", rid)["exit_code"], 0)
        self.assertEqual(self.json("accept", rid, principal="pilot")["exit_code"], 10)
        self.assertEqual(self.json("accept", rid)["exit_code"], 10)
        view = self.json("review", rid)["result"]
        self.assertEqual(self.json("review", rid, "--candidate", view["candidate"], "--pass",
                                   *(r["id"] for r in view["standards"]))["exit_code"], 0)
        got = self.json("accept", rid, "--branch")
        self.assertEqual(got["result"]["effects"][0]["state"], "applied")
        self.assertIn("a + b", git(self.repo, "show", f"zeyin/{got['result']['candidates'][0]['id']}:app.py"))
        self.assertEqual(self.json("run", "show", rid)["result"]["candidates"][0]["state"], "adopted")
        self.assertIn("[採用]", self.cli("run", "show", rid, "--plain").stdout)
        self.assertIn(rid, self.json("status")["result"].__repr__() + self.json("run", "list")["result"].__repr__())

    def test_使い方の誤りは64_候補を出すだけで実行しない(self):
        for argv in (["verfiy", "R-1"], ["run", "show"], ["run", "show", "R-none"], ["team"], ["stop"], ["brain", "query", "x"], ["team", "x", "--unknown"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.json(*argv)["exit_code"], 64)
        self.assertIn("候補は verify", self.json("verfiy")["diagnostics"][0]["reason"])

    def test_失敗は五行で_機械向けと同じ中身(self):
        self.script(planner=['sys.exit("not logged in")'])
        self.go()
        text, data = self.cli("run", "show", self.run_id, "--plain").stdout, self.json("run", "show", self.run_id)["result"]["failure"]
        for word in ("段", "分類", "理由", "証拠", "次の一手", *(v for v in data.values())):
            self.assertIn(word, text)
        self.assertNotIn("\x1b", text)

    def test_止める命令は_台帳が壊れていても動く(self):
        (paths.home() / "ledger.db").write_bytes(b"broken")
        for f in paths.home().glob("ledger.db-*"):
            f.unlink()
        got = self.json("stop", "--all")
        self.assertEqual((got["exit_code"], got["outcome"]), (0, "stopped"))
        self.assertIn("ledger", got["result"])

    def test_全体停止の解除は_席や裏の仕事からはできない(self):
        self.cli("stop", "--all")
        for who in ("pilot", "bridge", "unknown", "owner"):  # 端末でないので、本人と名乗っても通らない
            self.assertEqual(self.json("control", "reopen", principal=who)["exit_code"], 10)
        self.assertTrue((paths.home() / "STOP").exists())

    def test_ヘルプと補完に全命令があり_依頼の中身は出ない(self):
        everything = self.cli("help", "all").stdout
        for name in cli.COMMANDS:
            self.assertIn(name, everything)
            self.assertIn("使い方", self.cli(name, "--help").stdout)
        self.go(goal="秘密の計画")
        for shell in ("bash", "zsh"):
            self.assertNotIn("秘密の計画", self.cli("completion", shell).stdout)
        script = self.cli("completion", "bash").stdout
        self.assertEqual(subprocess.run(["bash", "-n"], input=script, text=True).returncode, 0)
        for word in ("run", "council"):
            self.assertEqual(self.cli("legacy", word, "--execute").returncode, 10)

    def test_旧い名前でも_席を起こす命令は新しい通り道へ回る(self):
        old = Path(self.tmp) / "old-muse"
        old.write_text("#!/bin/sh\necho OLD \"$@\"\n")
        old.chmod(0o755)
        (paths.home() / "legacy.yaml").write_text(yaml.safe_dump({"muse": str(old)}))
        for word in ("team", "/team", "autodev", "studio", "team-research", "team-status"):
            done = self.cli("muse", word, "--help")
            self.assertNotIn("OLD", done.stdout, word)
            self.assertIn("使い方", done.stdout, word)
        self.assertEqual(self.cli("muse", "learn", "x").stdout.strip(), "OLD learn x")

    def test_却下を規則にし_過去の合格を巻き添えにしない(self):
        self.go()
        self.assertEqual(self.json("rule", "propose", "--id", "X-1", "--domain", "coding", "--pattern", "return a \\+ b", "--fail", "return a + b", "--pass", "return sum")["outcome"], "draft")
        self.assertEqual(self.json("rule", "confirm", "X-1")["exit_code"], 30)
        self.assertEqual(self.json("rule", "propose", "--id", "X-2", "--domain", "coding", "--pattern", "eval\\(", "--fail", "eval(x)", "--pass", "int(x)")["outcome"], "draft")
        self.assertEqual(self.json("rule", "confirm", "X-2", principal="pilot")["exit_code"], 10)
        self.assertEqual(self.json("rule", "confirm", "X-2")["outcome"], "active")

    def test_日本語の幅と切り詰め(self):
        self.assertEqual((render.width("席a"), render.cut("席席席", 5), render.pad("席", 4)), (3, "席席", "席  "))

    def terminal(self, argv, keys):
        """本物の端末と同じ条件（pty）で動かす。"""
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.tmp)
            os.environ.update(PYTHONPATH=ROOT, TERM="xterm-256color", LINES="30", COLUMNS="120", LANG="C.UTF-8")
            os.execv(sys.executable, [sys.executable, "-m", "omega_agent_tools.ui.cli", *argv])
        out, sent, end = b"", 0, time.monotonic() + 40
        while time.monotonic() < end:
            if select.select([fd], [], [], 0.7)[0]:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                out += chunk
            elif sent < len(keys):
                os.write(fd, keys[sent].encode())
                sent += 1
        with contextlib.suppress(OSError):
            os.close(fd)
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), out.decode("utf-8", "replace")

    def test_行の対話と全画面が_端末で動いて終わる(self):
        self.go()
        code, text = self.terminal([], ["run list\n", "verfiy\n", "/exit\n"])
        self.assertEqual(code, 0, text[-500:])
        self.assertIn(self.run_id, text)
        self.assertIn("候補は verify", text)
        code, text = self.terminal(["--tui"], ["j", "q"])
        self.assertEqual(code, 0, text[-500:])
        self.assertIn(self.run_id, text)


if __name__ == "__main__":
    unittest.main()
