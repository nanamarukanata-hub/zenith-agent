import sys
import unittest
from unittest.mock import patch

if not sys.platform.startswith("linux"):
    raise unittest.SkipTest("Linux engine")

import json
from suit_support import SuitCase, GOOD, BAD, PASS, PLAN
from omega_agent_tools.ui import cli, repl, mcp
from omega_agent_tools.engine import run


class DeskTests(SuitCase):
    def test_history_and_plan(self):
        self.script(planner=[PLAN], implementer=[BAD, GOOD], reviewer=[PASS])
        self.go()
        result = cli.call("history", [self.run_id])
        self.assertEqual([c["state"] for c in result.result["candidates"]], ["needs_work", "passed"])
        self.assertEqual(result.result["candidates"][1]["gates"][-1]["result"], "pass")
        self.assertEqual(mcp._argv("zeyin_history", {"run": self.run_id}), ["history", "--", self.run_id])
        self.assertEqual(run.verify(self.ledger, self.run_id)["exit"], 0)
        path = run.folder(self.run_id) / "plan.json"
        plan = json.loads(path.read_text())
        plan["tests"] = []
        path.write_text(json.dumps(plan))
        self.assertEqual(run.verify(self.ledger, self.run_id)["exit"], 2)

    def test_one_shot(self):
        desk = repl.Desk()
        out = cli.Out({"plan_digest": "digest", "stages": [{"write": True}]}, outcome="preview", next=[{"command": "team", "args": []}])
        with patch.object(cli, "call", side_effect=[out, cli.Out()]) as call, patch("builtins.input", return_value=""), patch("builtins.print"):
            desk.handle("/code --execute")
            call.assert_called_once_with("team", ["--", "--execute"])
            desk.handle("/do")
            desk.handle("/edit")
            desk.handle("/edit")
            self.assertEqual(call.call_count, 2)
            call.assert_called_with("team", ["--execute", "--expect-plan", "digest", "--allow-edits", "--", "--execute"])

    def test_cast(self):
        desk = repl.Desk()
        desk.pending = object()
        with patch.object(desk, "dispatch") as dispatch, patch("builtins.input", return_value=""), patch("builtins.print"):
            desk.handle("/use writer=other")
            self.assertIsNone(desk.pending)
            desk.handle("/write scene")
            dispatch.assert_called_once_with("studio", ["--seat=writer=other", "--", "scene"])
            desk.handle("/use reset")
            self.assertFalse(desk.roles)
