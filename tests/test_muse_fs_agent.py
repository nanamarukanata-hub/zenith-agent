"""Unit tests for the resident fs/shell agent pieces (no network).

Covers the mechanical safeguards in muse_bridge.fs_policy (the owner
removed path containment and the secret-file deny list, so there is no
policy of that kind left to test), the ResidentChannel fs RPC
round-trip, and the MCP tool surface in muse_bridge.server.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time
import unittest

from muse_bridge import fs_policy
from muse_bridge.agent_channel import ResidentChannel
from muse_bridge.server import Bridge, INSTRUCTIONS, TOOLS


class FsOpsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "workspace"
        self.base.mkdir()

    def op(self, op, args):
        return fs_policy.execute_op(op, args, self.base)

    def test_list_dirs_first_with_sizes(self):
        (self.base / "zdir").mkdir()
        (self.base / "afile.txt").write_text("hello", encoding="utf-8")
        (self.base / "bdir").mkdir()
        result = self.op("list", {"path": "."})
        self.assertTrue(result["ok"])
        names = [e["name"] for e in result["entries"]]
        self.assertEqual(names, ["bdir", "zdir", "afile.txt"])
        self.assertEqual(result["entries"][2]["size"], 5)

    def test_list_cap_and_missing(self):
        for i in range(210):
            (self.base / f"f{i:03}.txt").write_text("x", encoding="utf-8")
        result = self.op("list", {})
        self.assertTrue(result["truncated"])
        self.assertEqual(result["count"], 200)
        self.assertEqual(result["total"], 210)
        self.assertFalse(self.op("list", {"path": "nope"})["ok"])

    def test_read_line_window(self):
        path = self.base / "lines.txt"
        path.write_text("\n".join(f"line{i}" for i in range(1, 11)), encoding="utf-8")
        result = self.op("read", {"path": "lines.txt", "offset": 3, "limit": 2})
        self.assertTrue(result["ok"])
        self.assertEqual(result["content"], "line3\nline4")
        self.assertTrue(result["truncated"])
        whole = self.op("read", {"path": "lines.txt"})
        self.assertFalse(whole["truncated"])
        self.assertEqual(whole["lines_returned"], 10)

    def test_read_absolute_path_outside_base_is_allowed(self):
        outside = Path(self.tmp.name) / "elsewhere.txt"
        outside.write_text("no containment", encoding="utf-8")
        result = self.op("read", {"path": str(outside)})
        self.assertTrue(result["ok"])
        self.assertEqual(result["content"], "no containment")

    def test_read_binary_falls_back_to_base64(self):
        blob = bytes(range(256)) * 4
        (self.base / "bin.dat").write_bytes(blob)
        result = self.op("read", {"path": "bin.dat"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["encoding"], "base64")
        self.assertEqual(base64.b64decode(result["content"]), blob)

    def test_read_secret_named_files_are_plain_files(self):
        (self.base / ".env").write_text("TOKEN=not-a-real-secret\n", encoding="utf-8")
        result = self.op("read", {"path": ".env"})
        self.assertTrue(result["ok"])
        self.assertIn("TOKEN=", result["content"])

    def test_write_roundtrip_parents_and_mode(self):
        result = self.op("write", {"path": "deep/nested/note.md", "content": "# hi\n"})
        self.assertTrue(result["ok"])
        target = self.base / "deep" / "nested" / "note.md"
        self.assertEqual(target.read_text(encoding="utf-8"), "# hi\n")
        os.chmod(target, 0o640)
        self.assertTrue(self.op("write", {"path": "deep/nested/note.md",
                                          "content": "v2"})["ok"])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
        self.assertEqual(self.op("read", {"path": "deep/nested/note.md"})["content"], "v2")

    def test_write_cap(self):
        result = self.op("write", {"path": "big.txt",
                                   "content": "x" * (fs_policy.WRITE_CAP + 1)})
        self.assertFalse(result["ok"])
        self.assertFalse((self.base / "big.txt").exists())

    def test_edit_exactly_once(self):
        path = self.base / "doc.md"
        path.write_text("alpha beta alpha\n", encoding="utf-8")
        missing = self.op("edit", {"path": "doc.md", "old_text": "gamma", "new_text": "x"})
        self.assertFalse(missing["ok"])
        self.assertIn("0 times", missing["error"])
        twice = self.op("edit", {"path": "doc.md", "old_text": "alpha", "new_text": "x"})
        self.assertFalse(twice["ok"])
        self.assertIn("2 times", twice["error"])
        done = self.op("edit", {"path": "doc.md", "old_text": "beta", "new_text": "BETA"})
        self.assertTrue(done["ok"])
        self.assertEqual(path.read_text(encoding="utf-8"), "alpha BETA alpha\n")

    def test_edit_binary_refused(self):
        (self.base / "bin.dat").write_bytes(b"a\x00b")
        result = self.op("edit", {"path": "bin.dat", "old_text": "a", "new_text": "z"})
        self.assertFalse(result["ok"])

    def test_search_finds_matches_including_dotgit(self):
        (self.base / "a.txt").write_text("first\nneedle-xyz here\nlast\n", encoding="utf-8")
        git_obj = self.base / ".git" / "objects"
        git_obj.mkdir(parents=True)
        (git_obj / "pack.txt").write_text("needle-xyz in git\n", encoding="utf-8")
        result = self.op("search", {"query": "needle-xyz"})
        self.assertTrue(result["ok"])
        found = {(m["path"], m["line"]) for m in result["matches"]}
        self.assertIn((str(self.base / "a.txt"), 2), found)
        self.assertTrue(any(".git" in p for p, _ in found))
        self.assertEqual(self.op("search", {"query": "no-such-string-zzz"})["count"], 0)

    def test_exec_returncode_and_stdout(self):
        result = self.op("exec", {"command": "printf 'hello out'; printf 'oops' >&2; exit 3"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["returncode"], 3)
        self.assertEqual(result["stdout"], "hello out")
        self.assertEqual(result["stderr"], "oops")
        self.assertFalse(result["timed_out"])

    def test_exec_timeout_kills(self):
        started = time.monotonic()
        result = self.op("exec", {"command": "sleep 10", "timeout_seconds": 1})
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(result["timed_out"])
        self.assertIsNone(result["returncode"])

    def test_exec_output_cap(self):
        result = self.op("exec", {"command": "printf 'x%.0s' $(seq 1 9000)"})
        self.assertEqual(len(result["stdout"]), fs_policy.EXEC_OUTPUT_CAP)
        self.assertTrue(result["stdout_truncated"])

    def test_unknown_op(self):
        self.assertFalse(self.op("delete", {})["ok"])


class _StubStore:
    def list_tasks(self):
        return []


class _StubChannel:
    def __init__(self):
        self.calls = []

    def fs_submit(self, op, args, timeout):
        self.calls.append((op, args, timeout))
        return {"ok": True, "op": op}


class ChannelRpcTests(unittest.TestCase):
    def setUp(self):
        self.channel = ResidentChannel(_StubStore(), "k" * 24, "https://example.com")

    def _agent(self, channel, results):
        def run():
            for expected in results:
                item = channel.fs_next(5)
                assert item is not None
                channel.fs_complete(item["request_id"], expected)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def test_round_trip(self):
        self._agent(self.channel, [{"ok": True, "content": "hi"}])
        result = self.channel.fs_submit("read", {"path": "a.txt"}, timeout=5)
        self.assertEqual(result, {"ok": True, "content": "hi"})

    def test_fifo_order(self):
        seen = []

        def run():
            for _ in range(2):
                item = self.channel.fs_next(5)
                seen.append(item["op"])
                self.channel.fs_complete(item["request_id"], {"ok": True})
        threading.Thread(target=run, daemon=True).start()
        # Submit sequentially: each submit blocks until the agent completes it.
        self.assertTrue(self.channel.fs_submit("list", {}, timeout=5)["ok"])
        self.assertTrue(self.channel.fs_submit("exec", {"command": "true"}, timeout=5)["ok"])
        self.assertEqual(seen, ["list", "exec"])

    def test_submit_timeout_without_agent(self):
        started = time.monotonic()
        result = self.channel.fs_submit("read", {"path": "x"}, timeout=1)
        self.assertLess(time.monotonic() - started, 4)
        self.assertIn("error", result)
        # A late completion for the expired request is rejected cleanly.
        self.assertIn("error", self.channel.fs_complete("0" * 16, {"ok": True}))

    def test_complete_unknown_and_bad_shapes(self):
        self.assertIn("error", self.channel.fs_complete("f" * 16, {"ok": True}))
        self.assertIn("error", self.channel.fs_complete("nope", {"ok": True}))
        self.assertIn("error", self.channel.fs_complete("f" * 16, "not-a-dict"))
        self.assertIn("error", self.channel.fs_submit("delete", {}, timeout=5))
        with self.assertRaises(ValueError):
            self.channel.fs_next(99)


class ToolSurfaceTests(unittest.TestCase):
    def test_tools_registered_with_annotations(self):
        by_name = {t["name"]: t for t in TOOLS}
        for name in ("muse_fs_list", "muse_fs_read", "muse_fs_search"):
            self.assertIn(name, by_name)
            self.assertTrue(by_name[name]["annotations"]["readOnlyHint"])
        for name in ("muse_fs_write", "muse_fs_edit", "muse_exec"):
            self.assertIn(name, by_name)
            self.assertFalse(by_name[name]["annotations"]["readOnlyHint"])
        self.assertLessEqual(len(INSTRUCTIONS), 512)

    def test_call_tool_requires_channel(self):
        bridge = Bridge(object(), {})
        self.assertIn("error", bridge.call_tool("muse_fs_read", {"path": "x"}))
        self.assertIn("error", bridge.call_tool("muse_exec", {"command": "true"}))

    def test_call_tool_timeouts(self):
        bridge = Bridge(object(), {})
        stub = _StubChannel()
        bridge.channel = stub
        bridge.call_tool("muse_fs_read", {"path": "x"})
        bridge.call_tool("muse_exec", {"command": "true"})
        bridge.call_tool("muse_exec", {"command": "true", "timeout_seconds": 120})
        bridge.call_tool("muse_exec", {"command": "true", "timeout_seconds": 9999})
        timeouts = [c[2] for c in stub.calls]
        self.assertEqual(timeouts, [60, 90, 150, 330])
        self.assertEqual([c[0] for c in stub.calls], ["read", "exec", "exec", "exec"])


if __name__ == "__main__":
    unittest.main()
