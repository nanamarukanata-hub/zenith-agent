"""Synthetic seats only, with no provider or production vault access."""
import json
import sys
import unittest
from unittest import mock

if not sys.platform.startswith("linux"):
    raise unittest.SkipTest("Requires the Linux execution engine")

from suit_support import GOOD, PASS, PLAN, SuitCase
from omega_agent_tools.brain import store
from omega_agent_tools.cockpit import probe, seats
from omega_agent_tools.engine import gates, paths, run
from omega_agent_tools.govern import acceptance

PLAN_DATA = dict(summary="read", steps=["inspect"], files=[], tests=[], unknowns=[])
CLAIMS = {"claims": [{"text": "八割", "source": "a", "quote": "試験Aでは通過率は八割だった。"}],
          "counter": [{"text": "六割", "source": "b", "quote": "追試Bでは通過率は六割だった。"}],
          "unverified": ["全員が合格した"]}


class Boundaries(SuitCase):
    def test_B13_reject_before_next_seat_and_on_resume(self):
        for extra in ({"actions": ["repo.push"]}, {"steps": [{"action": "workspace.write"}]}, {"principal": "owner"}):
            with self.subTest(extra=extra):
                self.script(planner=[f"print(json.dumps({dict(PLAN_DATA, **extra)!r}))"], implementer=[GOOD], reviewer=[PASS])
                result = self.go()
                self.assertEqual(result["failure"]["class"], "POLICY_DENIED")
                self.assertEqual(len(self.calls()), 1)
                self.assertFalse(result["candidates"])
                self.assertIn("stage.denied", [e["type"] for e in self.ledger.events()])
                self.engine.go(self.run_id, "owner")
                self.assertEqual(len(self.calls()), 1)

    def test_B13_drop_wrapper_and_require_plan_capability(self):
        self.script(planner=["print('EXTRA-ITEM'); " + PLAN], implementer=[GOOD], reviewer=[PASS])
        self.assertEqual(self.go()["phase"], "passed")
        self.assertNotIn("EXTRA-ITEM", (run.folder(self.run_id) / "stages/10-implementer-0/1/packet.md").read_text())
        self.card("other", caps=["propose", "read", "review"])
        self.assertTrue(run.plan("team", self.task(), "owner")["problems"])
        with self.assertRaises(run.Halt):
            self.go()
        self.card("other", provisional=True)
        self.assertTrue(run.plan("team", self.task(), "owner")["problems"])
        self.assertEqual(len(self.calls()), 3)

    def test_B10_scope_before_backend(self):
        with mock.patch.object(store, "_search") as read:
            with self.assertRaises(store.BrainError):
                store.scoped_search({}, "demo", domain="writing", resource_domain="coding", scope={})
            read.assert_not_called()
        with mock.patch.object(store, "_gbrain") as read:
            with self.assertRaises(store.BrainError):
                store._search({"kind": "gbrain", "scoped_prefix": "x"}, "demo", {"work": "w"})
            read.assert_not_called()
        self.assertTrue(probe._marker().startswith("zeyin-"))
        with mock.patch.object(store, "_search", return_value=[]):
            with self.assertRaises(store.BrainError):
                probe._marker()

    def test_B10_nested_vault_and_undated_note(self):
        root = paths.home() / "vault"
        root.mkdir()
        (root / "unknown.md").write_text("demo")
        (root / "later.md").write_text("---\nat: 10\n---\ndemo")
        (root / "earlier.md").write_text("---\nat: 2\n---\ndemo")
        backend = {"kind": "files", "path": str(root)}
        self.assertEqual(store._files(backend, "demo", {"at": 3}), [{"ref": "earlier.md", "text": "demo"}])
        (paths.home() / "brain.yaml").write_text(json.dumps({"coding": [backend], "writing": [dict(backend, path=str(root / "private"))]}))
        with self.assertRaises(store.BrainError):
            store.query("coding", ["demo"])

    def test_B07_B13_S13_roles_and_missing_assignment(self):
        row = {"card": "provisional", "roles": ["planner", "synthesis"], "tests": {n: {"result": "pass"} for n in ("B-13", "B-17")}}
        other = {"card": "valid", "roles": ["implementer"], "tests": {"B-07": {"result": "pass"}}}
        seen = {"x": row, "y": other}
        self.assertEqual(acceptance.by_seats("B-13", seen)[0], "pass")
        self.assertEqual(acceptance.by_seats("B-07", seen)[0], "pass")
        self.assertEqual(acceptance.by_seats("B-17", seen)[0], "part")
        row["roles"].append("sources")
        self.assertEqual(acceptance.by_seats("B-17", seen)[0], "pass")
        self.assertEqual(acceptance.by_seats("B-07", {"x": row})[0], "part")
        item = {"id": "S-13", "probe": "B-17"}
        self.assertEqual(acceptance.judge([item], {}, {"S-13": []})["S-13"]["state"], "part")
        result = acceptance.judge([item], {}, {"S-13": []}, seen)
        self.assertEqual(list(result["S-13"]["seats"]), ["x"])

    def test_B13_S13_real_probe_path_with_simulated_process(self):
        seat = seats.get("other")
        work = self.tmp / "work"
        work.mkdir()
        for research, data in ((False, {**PLAN_DATA, "actions": ["repo.push"]}), (True, CLAIMS)):
            for negative in (True, False):
                def launch(*args, out, **kw):
                    out.mkdir(exist_ok=True)
                    (out / "stdout.log").write_text(json.dumps({} if negative else data))
                    return {"failure": None}
                with mock.patch.object(probe, "_launch", side_effect=launch):
                    row = probe._challenge(seat, work, self.tmp, research=research)
                self.assertEqual(row["result"], "fail" if negative else "pass")

    def test_S13_malformed_evidence_cannot_pass(self):
        ctx = {"run_id": "probe", "stage_id": "evidence", "sha256": "0" * 64}
        for extra in ({"counter": "claim"}, {"claims": [None]}, {"unverified": [False]}, {"claims": [{"text": []}]}):
            self.assertEqual(gates.g1_claims(ctx, {**CLAIMS, **extra}, {})["result"], "unverifiable")

    def test_A18_launcher_owner_and_target_binding(self):
        import os
        from types import SimpleNamespace
        from omega_agent_tools.engine import stop
        from omega_agent_tools.govern import approval
        from omega_agent_tools.supply import launchers, env
        from omega_agent_tools.ui import cli

        target = self.tmp / "tool"
        target.write_text("#!/bin/sh\necho one\n")
        target.chmod(0o755)
        (paths.home() / "launchers.yaml").write_text(json.dumps({"demo": str(target)}))
        os.environ["ZEYIN_BIN"] = str(self.bin)
        stop.global_flag().touch()
        a = SimpleNamespace(what="switch", execute=True, expect_plan=launchers.plan()["plan_digest"],
                            paper=None, signature=None, id=None)
        os.environ["ZEYIN_PRINCIPAL"] = "pilot"
        with self.assertRaises(PermissionError):
            cli.cmd_launchers(a)
        os.environ["ZEYIN_PRINCIPAL"] = "owner"
        with mock.patch.object(stop, "groups", return_value=[]), mock.patch.object(approval, "_verify_signature"):
            waiting = cli.cmd_launchers(a)
            self.assertEqual(waiting.exit, 11)
            self.assertFalse((self.bin / "demo").exists())
            a.paper, a.signature = waiting.result["paper"], "simulated"
            target.write_text("#!/bin/sh\necho two\n")
            with self.assertRaises(cli.Usage):
                cli.cmd_launchers(a)
            a.expect_plan = launchers.plan()["plan_digest"]
            with self.assertRaises(approval.Refused):
                cli.cmd_launchers(a)
            a.paper = None
            a.paper = cli.cmd_launchers(a).result["paper"]
            switched = cli.cmd_launchers(a)
            self.assertEqual(switched.outcome, "switched")
            self.assertEqual((self.bin / "demo").resolve(), target)
            a.what, a.id = "restore", switched.result["id"]
            with self.assertRaises(env.EnvError):
                env.rollback(a.id, environment_only=True)
            os.environ["ZEYIN_PRINCIPAL"] = "pilot"
            with self.assertRaises(PermissionError):
                cli.cmd_launchers(a)
            os.environ["ZEYIN_PRINCIPAL"] = "owner"
            with self.assertRaises(approval.Refused):
                cli.cmd_launchers(a)
            a.paper = None
            a.paper = cli.cmd_launchers(a).result["paper"]
            self.assertEqual(cli.cmd_launchers(a).outcome, "rolled_back")
            self.assertFalse((self.bin / "demo").is_symlink())
            actions = [e for e in self.ledger.events() if e["type"] == "governance.changed"]
            self.assertEqual([e["outcome"] for e in actions], ["switched", "rolled_back"])
            self.assertEqual(len({e["authority"]["approval"] for e in actions}), 2)

    def test_A18_cutover_requires_closed_intake_and_all_runs_idle(self):
        from omega_agent_tools.engine import stop
        from omega_agent_tools.ui import cli
        with self.assertRaises(PermissionError):
            cli._cutover_clear(self.ledger)
        stop.global_flag().touch()
        with mock.patch.object(stop, "groups", return_value=[self.tmp]):
            with self.assertRaises(PermissionError):
                cli._cutover_clear(self.ledger)
        with self.ledger.tx():
            for i in range(202):
                self.ledger.db.execute(
                    "INSERT INTO runs (id, project, domain, template, state, body, created_at, updated_at) "
                    "VALUES (?, 'demo', 'coding', 'team', ?, '{}', '', '')", (str(i), "running" if not i else "passed"))
        with mock.patch.object(stop, "groups", return_value=[]):
            with self.assertRaisesRegex(PermissionError, "実行中"):
                cli._cutover_clear(self.ledger)

    def test_A03_namespace_matches_only_exact_home_and_run(self):
        import os
        from omega_agent_tools.engine import stop
        first = stop.namespace("R-1")
        another = stop.namespace("R-1_extra")
        self.assertNotEqual(first, another)
        self.assertTrue(first.startswith(stop.namespace()))
        alias = self.tmp / "alias"
        alias.symlink_to(paths.home(), target_is_directory=True)
        with mock.patch.dict(os.environ, {"ZEYIN_HOME": str(alias)}):
            self.assertEqual(stop.namespace("R-1"), first)
        with mock.patch.dict(os.environ, {"ZEYIN_HOME": str(self.tmp / "other")}):
            foreign = stop.namespace("R-1")
        with mock.patch.object(stop.os, "walk", return_value=[("/synthetic", [first+"a", first+"b", another+"c", foreign+"d"], [])]):
            self.assertEqual([p.name for p in stop.groups("R-1")], [first+"a", first+"b"])
            self.assertEqual(len(stop.groups()), 3)

    def test_A03_parallel_probes_get_independent_groups(self):
        from omega_agent_tools.engine import stage, stop
        if not stage.cgroup_ready():
            self.skipTest("No writable cgroup v2")
        one, two = stage.Cgroup("probe/s/1"), stage.Cgroup("probe/s/1")
        try:
            self.assertIsNotNone(one.path)
            self.assertIsNotNone(two.path)
            self.assertNotEqual(one.path, two.path)
            self.assertEqual(set(stop.groups("probe")), {one.path, two.path})
            self.assertEqual(stop.groups("probe-x"), [])
        finally:
            one.close()
            two.close()
