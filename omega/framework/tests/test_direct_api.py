"""Exercise the real HTTP adapters without vendor clients, accounts or internet."""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from omega_agent_tools import orchestrator, providers, sync


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append((self.path, self.headers.get("Authorization"), raw))
        if self.path.startswith("/redirect"):
            self.send_response(307)
            self.send_header("Location", "/other")
            self.end_headers()
            return
        message = self.server.queue.pop(0) if self.server.queue else {"content": "回答"}
        data = json.dumps({"choices": [{"message": message}], "usage": {
            "prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


class DirectApiTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.calls, self.server.queue = [], []
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%s" % self.server.server_port
        env = patch.dict(os.environ, ZENITH_BASE_URL=self.base + "/v1/",
                         ZENITH_API_KEY="test-private", ZENITH_MODEL="fixture", ZENITH_PROVIDER="")
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch("subprocess.Popen", side_effect=AssertionError("vendor process")), \
                patch.object(orchestrator, "executable_for", side_effect=AssertionError("vendor probe")):
            self.assertEqual(orchestrator.main(list(args)), code, err.getvalue())
        self.assertNotIn("test-private", out.getvalue() + err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_preview_and_advisory(self):
        self.assertFalse(self.cli("run", "test")["executed"])
        self.assertNotIn(self.base, str(self.cli("apis")))
        self.assertFalse(self.server.calls)
        for command in ("run", "/novel", "/design", "/ultrareview", "/swarm", "/plan"):
            plan = self.cli(command, "日本語", "--execute", "--model", "override")
            self.assertTrue(plan["single_model"])
            self.assertEqual(plan["results"][0]["output"], "回答")
            path, key, raw = self.server.calls[-1]
            self.assertEqual((path, key), ("/v1/chat/completions", "Bearer test-private"))
            self.assertIn("日本語".encode(), raw)
            self.assertNotIn("tools", json.loads(raw))
            self.assertEqual(json.loads(raw)["model"], "override")
        self.assertEqual(len(self.server.calls), 6)

    def test_tool_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            args = ["workflow", "edit", "--cwd", str(root), "--execute"]
            self.cli(*args, code=2)
            self.assertFalse(self.server.calls)
            self.server.queue.append({"tool_calls": [{"type": "function", "id": "one",
                "function": {"name": "write_file", "arguments": json.dumps({"path":"note.txt","text":"完成"})}}]})
            plan = self.cli(*args, "--share-workspace", "--allow-edits", "--session-dir", str(Path(tmp)/"journal"))
            self.assertEqual((root/"note.txt").read_text(encoding="utf-8"), "完成")
            self.assertEqual(plan["results"][0]["usage"]["total_tokens"], 12)
            self.assertEqual(len(self.server.calls), 2)
            self.assertEqual(json.loads(self.server.calls[-1][2])["messages"][-1]["role"], "tool")

    def test_no_vendor_key_reuse(self):
        os.environ.pop("ZENITH_API_KEY")
        os.environ["OPENAI_API_KEY"] = "other"
        os.environ["ZENITH_BASE_URL"] = self.base + "/v1/chat/completions"
        self.cli("api", "ask", "--execute")
        self.cli("/code", "check", "--execute", "--share-workspace")
        self.cli("interview", "question", "--execute")
        self.assertEqual(len(self.server.calls), 3)
        for path, key, raw in self.server.calls:
            self.assertIsNone(key)
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(json.loads(raw)["model"], "fixture")

    def test_bad_config_and_consent(self):
        for url in ("http://api.example", "https://a:b@example.org", "https://example.org/?x=1",
                    "https://example.org/#fragment", "https://[", "http://localhost.example.org", ""):
            os.environ["ZENITH_BASE_URL"] = url
            self.cli("run", "x", "--execute", code=2)
        os.environ["ZENITH_BASE_URL"] = "https://api.example.org/v1"
        self.cli("run", "x", "--execute", code=2)
        os.environ.pop("ZENITH_API_KEY")
        self.cli("run", "x", "--allow-billable", "--execute", code=2)
        self.assertFalse(self.server.calls)

    def test_redirect_no_retry(self):
        os.environ["ZENITH_BASE_URL"] = self.base + "/redirect"
        self.cli("run", "task", "--execute", code=2)
        self.assertEqual(len(self.server.calls), 1)

    def test_overrides(self):
        self.assertEqual(self.cli("run","x","--provider","openrouter")["model"],"openrouter/free")
        self.assertEqual(self.cli("run","x","--agent","codex")["stages"][0]["agent"],"codex")
        self.cli("run","x","--provider","custom","--agent","codex",code=2)
        os.environ["ZENITH_PROVIDER"] = "ollama"
        self.assertEqual(self.cli("run","x")["provider"], "ollama")
        self.assertEqual(sync.parse(b"# Title\r\n\r\nbody\r\n"), ("Title","body"))
