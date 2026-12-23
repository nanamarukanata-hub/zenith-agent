"""zeyin mcp：MCP の入口。本人だけの操作を出さず、子は必ず bridge として動き、値が命令の旗に化けない。"""
import sys
import unittest

if not sys.platform.startswith("linux"):  # 0.20 のエンジンは /proc と cgroup v2 で子を確かめる。Linux 以外では動かさない
    raise unittest.SkipTest("ZEYIN 0.20 engine runs on Linux only")

import io
import json
import os
import subprocess
import unittest.mock
from pathlib import Path

from suit_support import SuitCase
from omega_agent_tools.ui import mcp

ROOT = str(Path(__file__).resolve().parents[1])


def talk(*messages) -> list[dict]:
    out = io.StringIO()
    mcp.serve(io.StringIO("".join(json.dumps(m) + "\n" for m in messages)), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


class 入口(SuitCase):
    def test_名乗りと道具_本人だけの操作は出さない(self):
        got = talk({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                   {"jsonrpc": "2.0", "method": "notifications/initialized"},
                   {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual([m["id"] for m in got], [1, 2], "通知には答えない")
        self.assertEqual((got[0]["result"]["serverInfo"]["name"], got[0]["result"]["protocolVersion"]), ("zeyin", "2025-06-18"))
        names = {t["name"] for t in got[1]["result"]["tools"]}
        self.assertIn("zeyin_stop", names, "止めるのは誰にでも")
        for owner_only in ("approve", "accept", "reject", "launchers", "control", "effect", "rule", "push"):
            self.assertFalse([n for n in names if owner_only in n], owner_only)

    def test_子は必ず_bridge(self):
        env = mcp.child_env({"ZEYIN_STAGE": "s1", "ZEYIN_PRINCIPAL": "owner", "PATH": "/bin"})
        self.assertEqual((env["ZEYIN_PRINCIPAL"], "ZEYIN_STAGE" in env, env["PATH"]), ("bridge", False, "/bin"))

    def test_値は旗に化けない_実行には予行の番号が要る(self):
        argv = mcp._argv("zeyin_team", {"task": "--execute", "repo": "-x", "test": ["python -m unittest"]})
        self.assertEqual(argv, ["team", "--repo=-x", "--test=python -m unittest", "--", "--execute"])
        with self.assertRaises(mcp.Refused):
            mcp._argv("zeyin_team", {"task": "t", "execute": True})
        with self.assertRaises(mcp.Refused):
            mcp._argv("zeyin_brain_query", {"terms": "x", "domain": "everything"})
        got = talk({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "zeyin_approve", "arguments": {}}})
        self.assertEqual(got[0]["error"]["code"], -32601)

    def test_席の中からは使えない(self):
        with self.assertRaises(mcp.Refused):
            mcp.call("zeyin_status", {}, env={"ZEYIN_STAGE": "s1"})
        with unittest.mock.patch.dict(os.environ, {"ZEYIN_STAGE": "s1"}):
            got = talk({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "zeyin_stop", "arguments": {"all": True}}})
        self.assertTrue(got[0]["result"]["isError"])
        self.assertIn("ZEYIN_STAGE", got[0]["result"]["content"][0]["text"])

    def test_呼ぶと封筒が返る(self):
        got = talk({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "zeyin_runbook", "arguments": {"name": "stop"}}})
        result = got[0]["result"]
        self.assertFalse(result["isError"], result)
        envelope = json.loads(result["content"][0]["text"])
        self.assertEqual((envelope["command"], envelope["exit_code"]), ("runbook", 0))
        self.assertIn("最初の1手", envelope["result"]["text"])

    def test_各_CLI_への登録の書き方(self):
        run = subprocess.run([sys.executable, "-m", "omega_agent_tools.ui.cli", "mcp", "config", "--host", "codex", "--json"], capture_output=True, text=True,
                             cwd=self.tmp, env=os.environ | {"PYTHONPATH": ROOT}, stdin=subprocess.DEVNULL)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("[mcp_servers.zeyin]", json.loads(run.stdout)["result"]["config"])
        self.assertIn("omega_agent_tools.ui.mcp", mcp.config("claude"))
        with self.assertRaises(ValueError):
            mcp.config("nowhere")


if __name__ == "__main__":
    unittest.main()
