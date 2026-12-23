import json
import sys
import unittest
from unittest.mock import patch

if not sys.platform.startswith("linux"):
    raise unittest.SkipTest("Linux engine")

from suit_support import SuitCase
from omega_agent_tools.cockpit import seats
from omega_agent_tools.engine import decisions, run, stop
from omega_agent_tools.engine.ledger import Conflict
from omega_agent_tools.ui import cli, tui


class Decisions(SuitCase):
    def ready(self):
        s = self.go()
        self.assertEqual(s["phase"], "passed", s["failure"])
        self.cid = s["candidates"][-1]["id"]
        self.ids = [s["id"] for s in decisions.checklist(self.ledger.candidate(self.cid), self.ledger)]
        return self.cid

    def review(self):
        return decisions.review(self.ledger, self.run_id, self.cid, self.ids, [], principal="owner")

    def test_required_once_and_atomic(self):
        cid = self.ready()
        self.assertEqual(cli.call("status", []).result["decisions"][0]["gate"], "G3")
        with self.assertRaises(Conflict):
            self.ledger.adopt(cid)
        for ids in (self.ids[:-1], self.ids + [self.ids[0]], self.ids + ["unknown"]):
            with self.assertRaises(Conflict):
                decisions.review(self.ledger, self.run_id, cid, ids, [], principal="owner")
        with self.assertRaises(PermissionError):
            decisions.review(self.ledger, self.run_id, cid, self.ids, [], principal="bridge")
        with patch.object(self.ledger, "event", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.review()
        self.assertIsNone(self.ledger.review(cid))
        self.review()
        self.assertEqual(cli.call("status", []).result["decisions"][0]["gate"], "G4")
        with self.assertRaises(Conflict):
            self.review()
        self.ledger.adopt(cid)
        self.assertEqual([v["gate"] for v in self.ledger.verdicts(cid)], ["G0", "G1", "G2", "G3", "G4"])
        self.assertEqual(run.verify(self.ledger, self.run_id)["exit"], 0)
        self.assertEqual(cli.call("status", []).result["decisions"], [])

    def test_reject_is_final(self):
        cid = self.ready()
        decisions.review(self.ledger, self.run_id, cid, self.ids[1:], self.ids[:1], principal="owner")
        self.assertEqual(self.ledger.candidate(cid)["state"], "rejected")
        self.assertEqual(self.ledger.review(cid)["marks"][self.ids[0]], "reject")
        with self.assertRaises(Conflict):
            self.ledger.adopt(cid)

    def test_rejected_ancestor_never_returns(self):
        chain = []
        for _ in range(3):
            chain.append(self.ready())
            self.review()
            self.ledger.adopt(self.cid)
        self.ledger.reject(chain[1])
        self.ledger.reject(chain[2])
        self.assertEqual(self.ledger.one("SELECT candidate FROM heads")[0], chain[0])

    def test_stop_and_review_integrity(self):
        self.ready()
        self.review()
        stop.global_flag().touch()
        with self.assertRaises(Conflict):
            self.ledger.adopt(self.cid)
        stop.reopen()
        self.ledger.db.execute("UPDATE reviews SET body='{}'")
        with self.assertRaises(Conflict):
            self.ledger.adopt(self.cid)

    def test_review_reply_cannot_be_replaced_by_another_pass(self):
        self.ready()
        (run.folder(self.run_id) / "stages/20-reviewer-0/reply.md").write_text('{"verdict":"pass","findings":[],"extra":true}')
        self.assertEqual(run.verify(self.ledger, self.run_id)["exit"], 2)

    def test_changed_plan_never_launches(self):
        rid = self.engine.start("team", self.task(), principal="owner", allow_edits=True)
        path = run.folder(rid) / "plan.json"
        plan = json.loads(path.read_text())
        plan["tests"] = []
        path.write_text(json.dumps(plan))
        self.assertNotEqual(self.engine.go(rid, "owner"), 0)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.ledger.run(rid)["failure"]["class"], "CONTRACT_VIOLATION")

    def test_card_replay_and_damage(self):
        path = seats.card_path("maker")
        old = path.read_bytes()
        seat = seats.get("maker")
        path.write_text("{")
        self.assertEqual(seats.card(seat)[0], "none")
        path.write_bytes(old)
        seats.withdraw(self.ledger, "maker")
        path.write_bytes(old)
        self.assertEqual(seats.card(seat)[0], "none")
        self.card("maker")
        self.assertEqual(seats.card(seat)[0], "valid")
        seat["pilot"]["family"] = "Changed"
        self.assertEqual(seats.card(seat)[0], "none")

    def test_status_past_window_and_narrow_display(self):
        self.ready()
        with self.ledger.tx():
            for i in range(205):
                self.ledger.db.execute("INSERT INTO runs SELECT ?,project,domain,template,'failed',0,1,body,NULL,created_at,updated_at FROM runs WHERE id=?",
                                       (str(i), self.run_id))
        self.assertIn(self.run_id, cli.call("status", []).result["awaiting_owner"])
        self.assertEqual(tui.wrap(["試験入力"], 1), list("試験入力"))

    def test_standards_are_explicit_and_version_bound(self):
        from omega_agent_tools.govern import standards
        self.ready()
        self.review()
        proposed = standards.catalogue(self.ledger)
        self.assertFalse(proposed["confirmed"])
        with self.assertRaises(PermissionError):
            standards.confirm(self.ledger, proposed, "pilot")
        with self.assertRaises(Conflict):
            standards.confirm(self.ledger, {**proposed, "levels": {}}, "owner")
        self.assertTrue(standards.confirm(self.ledger, proposed, "owner")["confirmed"])
        with self.assertRaises(Conflict):
            self.ledger.adopt(self.cid)

    def test_calibration(self):
        from omega_agent_tools.govern.standards import calibrate
        truth = {f"{i:064x}": "fatal" if not i else "reject" if i < 10 else "pass" for i in range(20)}
        good = {k: "reject" if v == "fatal" else v for k, v in truth.items()}
        self.assertTrue(calibrate(truth, good, good)["ok"])
        drift = {**good, f"{2:064x}": "pass"}
        self.assertFalse(calibrate(truth, good, drift)["ok"])
        miss = {**good, f"{0:064x}": "pass"}
        self.assertFalse(calibrate(truth, miss, miss)["ok"])
        with self.assertRaises(ValueError):
            calibrate(truth, {}, good)

    def test_source_is_local_and_frozen(self):
        source = self.tmp / "article.txt"
        source.write_text("blue ocean")
        task = self.task(sources=[{"path": str(source)}])
        preview = run.plan("team", task, "owner")
        source.write_text("green ocean")
        with self.assertRaises(run.Halt):
            self.engine.start("team", task, principal="owner", expect=preview["plan_digest"], allow_edits=True)
        rid = self.engine.start("team", task, principal="owner", allow_edits=True)
        source.unlink()
        self.assertEqual(self.engine.go(rid, "owner"), 0)
        self.assertEqual(run.verify(self.ledger, rid)["exit"], 0)
        (run.folder(rid) / "sources.json").write_text("{}")
        self.assertEqual(run.verify(self.ledger, rid)["exit"], 2)

    def test_domain_refused_before_read(self):
        with self.assertRaises(run.Halt):
            run.sources_for({"sources": [{"path": "absent.txt", "data_class": "writing"}]}, "coding")

    def test_gate_tamper_before_review(self):
        self.ready()
        row = self.ledger.one("SELECT n,body FROM verdicts WHERE gate='G2'")
        data = json.loads(row["body"])
        data["judge"]["name"] = "replacement"
        self.ledger.db.execute("UPDATE verdicts SET body=? WHERE n=?", (json.dumps(data), row["n"]))
        with self.assertRaises(Conflict):
            self.review()

    def test_version_and_stop_target(self):
        from omega_agent_tools import __version__
        from omega_agent_tools.supply import release
        self.assertEqual(__version__, release.current())
        self.assertEqual(cli.call("status", []).result["version"], __version__)
        with self.assertRaises(ValueError):
            stop.stop("../")
