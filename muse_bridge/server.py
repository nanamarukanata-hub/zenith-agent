"""MCP-compatible HTTP server for the Muse <-> ChatGPT bridge.

Transport: HTTP JSON-RPC 2.0 at ``POST /mcp`` (MCP-style
``initialize`` / ``tools/list`` / ``tools/call`` / ``ping``), plus
``GET /health``.  This is intentionally a small, stdlib-only
implementation of the MCP tool surface that ChatGPT's developer-mode
/ Plugins connector and generic MCP clients (Claude, Codex) speak;
it is not a full MCP SDK server.

Auth, in order of preference for ChatGPT:
- OAuth 2.1 (see ``muse_bridge/oauth.py``): when a public URL and
  an approval key are configured, ``/mcp`` accepts OAuth access
  tokens and answers unauthenticated calls with 401 plus a
  ``WWW-Authenticate`` challenge pointing at the RFC 9728
  protected-resource metadata, so an OAuth-aware client can
  discover, register, authorize and exchange tokens itself.
- Legacy Bearer token: when ``MUSE_BRIDGE_TOKEN`` is set (or
  ``--token-file`` points at a 0600 file), every ``/mcp`` request
  must carry ``Authorization: Bearer <token>`` or it gets 401.
  ChatGPT's connector does not offer a Bearer-header option, so
  this path is for generic MCP clients and local checks, not for
  ChatGPT itself.
- Secure MCP Tunnel: for a private server with no public URL, the
  tunnel client forwards to this server's loopback address and
  ChatGPT authenticates at the tunnel, not at this server (see
  docs).  When no token is configured the server refuses to start
  unless ``--allow-no-auth`` is given, and then it binds loopback
  only.

Tools (see TOOLS for schemas):
- muse_send_instruction, muse_get_status, muse_get_result,
  muse_list_sessions, muse_get_session, muse_run_tests,
  muse_get_diff, muse_approve, muse_complete_task (Muse-side CLI
  also uses this via the same JSON-RPC path).
- muse_fs_list, muse_fs_read, muse_fs_search, muse_fs_write,
  muse_fs_edit, muse_exec: direct file and shell access on the Muse
  VM. These are relayed over the ResidentChannel to the VM-side fs
  agent (``muse_bridge/vm_fs_agent.py``), which executes them and
  returns the results; the bridge itself never touches VM files.

Execution model: ``muse_send_instruction`` with an auto-classified
instruction runs the bounded action immediately (test run or git
read) and marks the task done; anything else is stored as
``awaiting_muse`` (or ``needs_approval`` / refused) so Muse can
execute it and complete it with ``muse_complete_task``.  The server
itself never runs arbitrary shell from an instruction string.
"""

from __future__ import annotations

import html
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .policy import checkout_for, classify, load_repos
from .agent_channel import ResidentChannel
from . import gpt_connector, muse_cli_adapter
import threading
from .store import TaskStore

VERSION = "0.1.0"

TOOLS = [
    {"name": "muse_send_instruction", "description": "Send a development instruction to Muse for a repo. Returns task_id and session_id. Auto actions (tests, git status/diff) run immediately; other instructions are queued as awaiting_muse for Muse to execute and complete.", "inputSchema": {"type": "object", "properties": {"repo": {"type": "string"}, "instruction": {"type": "string"}, "session_id": {"type": "string"}}, "required": ["repo", "instruction"]}},
    {"name": "muse_get_status", "description": "Get a task's status and recent log lines.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]}},
    {"name": "muse_get_result", "description": "Get a completed task's result, diff and test results.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]}},
    {"name": "muse_list_sessions", "description": "List Render Bridge work-order sessions ONLY (not your personal muse.ai conversations). For actual Muse sessions use muse_remote_threads.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_get_session", "description": "Get one session with its task history, so work can continue from the previous turn.", "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}}, "required": ["session_id"]}},
    {"name": "muse_run_tests", "description": "Run pytest for a repo checkout (bounded, read-only apart from test artifacts in tmp).", "inputSchema": {"type": "object", "properties": {"repo": {"type": "string"}, "test_path": {"type": "string"}}, "required": ["repo"]}},
    {"name": "muse_get_diff", "description": "Get git status and diff for a repo checkout (read-only).", "inputSchema": {"type": "object", "properties": {"repo": {"type": "string"}}, "required": ["repo"]}},
    {"name": "muse_approve", "description": "Approve or reject a needs_approval task. Approval alone does not execute it; Muse review is still required before execution.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}, "decision": {"type": "string", "enum": ["approve", "reject"]}}, "required": ["task_id", "decision"]}},
    {"name": "muse_remote_status", "description": "Check actual personal Muse agent authentication and VM reachability through installed muse-cli; returns no credentials.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_remote_threads", "description": "List actual personal muse.ai conversations via authenticated muse-cli threads; does NOT read local bridge work-order sessions.", "inputSchema": {"type": "object", "properties": {"include_archived": {"type": "boolean"}}}},
    {"name": "muse_dispatch_approved", "description": "Send one previously approved bridge task directly to the personal muse.ai agent through muse-cli. Never means code completion; CLI must be authenticated.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]}},
    {"name": "muse_pair_begin", "description": "ONE-TIME pairing for permanent outbound resident Muse VM channel, without personal Muse cookies. Authenticated ChatGPT creates a short-lived pairing code; enter it once in Muse. Existing tasks remain approval-gated.", "inputSchema": {"type": "object", "properties": {"label": {"type": "string"}}}},
    {"name": "muse_agent_status", "description": "Read-only status for the cookie-free resident Muse courier connection. Connection presence is estimated from actual authenticated courier requests, not a guarantee of VM availability.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_gpt_status", "description": "Read-only readiness of Muse-to-GPT OpenAI Responses API connector; does not reveal keys or prove API billing.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_complete_task", "description": "Muse-side completion: attach a result, diff and test results to a task and mark it done (or failed). Used by Muse after executing an awaiting_muse instruction.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}, "result": {"type": "string"}, "diff": {"type": "string"}, "test_results": {"type": "string"}, "failed": {"type": "boolean"}}, "required": ["task_id", "result"]}},
    {"name": "muse_fs_list", "description": "List a directory on the Muse VM via the resident fs agent. Paths may be absolute, ~-relative, or relative to ~/workspace.", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}}},
    {"name": "muse_fs_read", "description": "Read a UTF-8 text file on the Muse VM (line window: offset/limit, defaults 1/400). Non-UTF-8 files come back base64-encoded.", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, "required": ["path"]}},
    {"name": "muse_fs_search", "description": "Search file contents on the Muse VM (ripgrep or grep regex), optionally under a path. Returns up to 100 matches.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "path": {"type": "string"}}, "required": ["query"]}},
    {"name": "muse_fs_write", "description": "Create or overwrite a text file on the Muse VM via the resident fs agent (atomic write, max 128KB).", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}},
    {"name": "muse_fs_edit", "description": "Edit a text file on the Muse VM: replace old_text with new_text; old_text must occur exactly once.", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}}, "required": ["path", "old_text", "new_text"]}},
    {"name": "muse_exec", "description": "Run a shell command on the Muse VM via /bin/bash -c (non-interactive), cwd defaults to ~/workspace. Returns returncode and capped stdout/stderr. Timeout defaults to 60s, max 300s.", "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}, "cwd": {"type": "string"}, "timeout_seconds": {"type": "integer"}}, "required": ["command"]}},
]

# ChatGPT treats tools without readOnlyHint as writes (confirmation
# required); read-only tools are marked so they can run without it.
_READ_ONLY_TOOLS = {"muse_get_status", "muse_get_result", "muse_list_sessions",
                    "muse_get_session", "muse_get_diff", "muse_remote_status",
                    "muse_remote_threads", "muse_agent_status", "muse_gpt_status",
                    "muse_fs_list", "muse_fs_read", "muse_fs_search"}

# MCP file/shell tools -> ResidentChannel fs RPC op names.
_FS_OPS = {"muse_fs_list": "list", "muse_fs_read": "read",
           "muse_fs_search": "search", "muse_fs_write": "write",
           "muse_fs_edit": "edit", "muse_exec": "exec"}
for _tool in TOOLS:
    _tool["annotations"] = {"readOnlyHint": _tool["name"] in _READ_ONLY_TOOLS}

# Shown to the client in `initialize` (kept under 512 chars so the
# whole text is self-contained for ChatGPT's plugin instructions).
INSTRUCTIONS = (
    "Muse Bridge: send_instruction queues work; approve authorizes changes. "
    "pair_begin pairs the Muse VM resident agent; agent_status checks last "
    "contact. fs_list, fs_read and fs_search read files on the VM; "
    "fs_write and fs_edit modify them; exec runs shell commands on the VM. "
    "get_status and get_result read task outputs. Muse replies do not "
    "prove code changes."
)


def _run(cmd: list[str], cwd: str, timeout: int = 300) -> dict:
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"returncode": -1, "stdout": "", "stderr": "timeout"}
    except OSError as exc:
        return {"returncode": -1, "stdout": "", "stderr": str(exc)}
    return {"returncode": proc.returncode, "stdout": proc.stdout[-8000:], "stderr": proc.stderr[-8000:]}


class Bridge:
    def __init__(self, store: TaskStore, repos: dict[str, str], default_checkout: str | Path | None = None):
        self.store = store
        self.repos = repos
        self.default_checkout = default_checkout
        self._dispatch_lock = threading.Lock()
        self.channel: ResidentChannel | None = None

    def _checkout(self, repo: str) -> str | None:
        return checkout_for(repo, self.repos, self.default_checkout)

    def call_tool(self, name: str, args: dict) -> dict:
        if name == "muse_pair_begin":
            if self.channel is None:
                return {"error": "resident channel requires configured OAuth"}
            return self.channel.begin_pair(args.get("label", "muse-vm"))
        if name == "muse_agent_status":
            return self.channel.status() if self.channel else {"error": "resident channel disabled"}
        if name in _FS_OPS:
            if self.channel is None:
                return {"error": "resident channel requires configured OAuth"}
            timeout = 60
            if name == "muse_exec":
                requested = args.get("timeout_seconds")
                if type(requested) is not int or requested < 1:
                    requested = 60
                timeout = min(requested, 300) + 30  # requested run time + grace
            return self.channel.fs_submit(_FS_OPS[name], args, timeout)
        if name == "muse_gpt_status":
            return {"mode": "openai_responses_api", "configured": gpt_connector.ready(),
                    "paired_agent_required": True, "model": os.environ.get("MUSE_GPT_MODEL") or gpt_connector.DEFAULT_MODEL,
                    "note": "Separate from ChatGPT Plus; configured does not prove upstream access."}
        if name == "muse_remote_status":
            return muse_cli_adapter.status()
        if name == "muse_remote_threads":
            return muse_cli_adapter.threads(args.get("include_archived", False))
        if name == "muse_dispatch_approved":
            return self._dispatch_approved(args)
        if name == "muse_send_instruction":
            return self._send(args)
        if name == "muse_get_status":
            task = self.store.get_task(args.get("task_id", ""))
            if task is None:
                return {"error": "task not found"}
            return {"task_id": task["task_id"], "session_id": task["session_id"], "repo": task["repo"],
                    "status": task["status"], "logs": task.get("logs", [])[-20:]}
        if name == "muse_get_result":
            task = self.store.get_task(args.get("task_id", ""))
            if task is None:
                return {"error": "task not found"}
            return {"task_id": task["task_id"], "session_id": task["session_id"], "status": task["status"],
                    "result": task.get("result"), "diff": task.get("diff"), "test_results": task.get("test_results")}
        if name == "muse_list_sessions":
            return {"source": "render_bridge_work_orders_only", "sessions": [{"session_id": s["session_id"], "repo": s.get("repo"), "task_ids": s.get("task_ids", []),
                                  "updated_at": s.get("updated_at"), "context": s.get("context", "")}
                                 for s in self.store.list_sessions()]}
        if name == "muse_get_session":
            session = self.store.get_session(args.get("session_id", ""))
            if session is None:
                return {"error": "session not found"}
            tasks = self.store.list_tasks(session_id=session["session_id"])
            return {"session": session, "tasks": [{"task_id": t["task_id"], "status": t["status"],
                                                  "instruction": t["instruction"], "result": t.get("result")}
                                                 for t in tasks]}
        if name == "muse_run_tests":
            return self._run_tests(args)
        if name == "muse_get_diff":
            return self._get_diff(args)
        if name == "muse_approve":
            return self._approve(args)
        if name == "muse_complete_task":
            return self._complete(args)
        return {"error": f"unknown tool: {name}"}

    def _send(self, args: dict) -> dict:
        repo = args.get("repo", "")
        instruction = (args.get("instruction") or "").strip()
        if not repo or not instruction:
            return {"error": "repo and instruction are required"}
        if repo not in ("hermes-agent", "apex-6-private"):
            return {"error": f"repo not allowed: {repo!r} (allowed: hermes-agent, apex-6-private)"}
        kind = classify(instruction)
        task = self.store.create_task(repo, instruction, args.get("session_id") or None)
        if kind == "never":
            self.store.update_task(task["task_id"], status="rejected", result="Refused by policy: destructive or deploy action.")
            return {"task_id": task["task_id"], "session_id": task["session_id"], "status": "rejected"}
        if kind == "auto":
            checkout = self._checkout(repo)
            if checkout is None:
                self.store.update_task(task["task_id"], status="failed",
                                      result=f"No local checkout configured for {repo}.")
                return {"task_id": task["task_id"], "session_id": task["session_id"], "status": "failed",
                        "error": "no local checkout"}
            if instruction.strip().lower().startswith(("run test", "test")):
                result = self._run_tests({"repo": repo})
                self.store.update_task(task["task_id"], status="done" if result.get("returncode") == 0 else "failed",
                                      result="Test run finished.", test_results=json.dumps(result))
                return {"task_id": task["task_id"], "session_id": task["session_id"], "status": self.store.get_task(task["task_id"])["status"]}
            result = self._get_diff({"repo": repo})
            self.store.update_task(task["task_id"], status="done", result="Git status/diff retrieved.", diff=result.get("diff"))
            return {"task_id": task["task_id"], "session_id": task["session_id"], "status": "done"}
        if kind == "needs_approval":
            self.store.update_task(task["task_id"], status="needs_approval")
            return {"task_id": task["task_id"], "session_id": task["session_id"], "status": "needs_approval",
                    "note": "Needs muse_approve and Muse review before execution."}
        self.store.update_task(task["task_id"], status="awaiting_muse")
        return {"task_id": task["task_id"], "session_id": task["session_id"], "status": "awaiting_muse"}

    def _run_tests(self, args: dict) -> dict:
        repo = args.get("repo", "")
        checkout = self._checkout(repo)
        if checkout is None:
            return {"error": f"no local checkout for {repo}"}
        test_path = args.get("test_path") or "tests/test_muse_bridge.py"
        # Only paths inside the checkout's tests/ tree are runnable, to
        # keep this tool bounded.
        if ".." in test_path or test_path.startswith("/"):
            return {"error": "test_path must be a relative path inside the checkout"}
        if not test_path.startswith("tests/"):
            return {"error": "test_path must be under tests/"}
        result = _run([sys.executable, "-m", "pytest", test_path, "-q", "-o", "addopts=", "-p", "no:cacheprovider"],
                      cwd=checkout, timeout=600)
        return {"repo": repo, "test_path": test_path, **result}

    def _get_diff(self, args: dict) -> dict:
        repo = args.get("repo", "")
        checkout = self._checkout(repo)
        if checkout is None:
            return {"error": f"no local checkout for {repo}"}
        status = _run(["git", "status", "--short"], cwd=checkout)
        diff = _run(["git", "diff", "--stat"], cwd=checkout)
        return {"repo": repo, "status": status["stdout"], "diff": diff["stdout"], "detail": _run(["git", "diff"], cwd=checkout)["stdout"][:8000]}

    def _approve(self, args: dict) -> dict:
        task = self.store.get_task(args.get("task_id", ""))
        if task is None:
            return {"error": "task not found"}
        decision = args.get("decision", "")
        if task["status"] != "needs_approval":
            return {"error": f"task is {task['status']}, not needs_approval"}
        if decision == "approve":
            self.store.update_task(task["task_id"], status="approved", approval="approved")
            return {"task_id": task["task_id"], "status": "approved", "note": "Approved; still requires Muse review before execution."}
        if decision == "reject":
            self.store.update_task(task["task_id"], status="rejected", approval="rejected")
            return {"task_id": task["task_id"], "status": "rejected"}
        return {"error": "decision must be approve or reject"}

    def _dispatch_approved(self, args: dict) -> dict:
        task_id = args.get("task_id", "")
        if not isinstance(task_id, str) or not task_id:
            return {"error": "task_id is required"}
        with self._dispatch_lock:
            task = self.store.get_task(task_id)
            if task is None:
                return {"error": "task not found"}
            if task.get("status") != "approved" or task.get("approval") != "approved":
                return {"error": "task is not approved for Muse dispatch"}
            self.store.update_task(task_id, status="dispatching")
        result = muse_cli_adapter.send(task["instruction"], repo=task["repo"], task_id=task_id)
        if not result.get("ok"):
            error = result.get("error", "MUSE_SEND_FAILED")
            # Preflight failures do not send anything; other failures may
            # have reached Muse, so never retry them automatically.
            preflight = error in ("MUSE_CLI_NOT_INSTALLED", "MUSE_AUTH_NOT_CONFIGURED",
                                   "INVALID_INSTRUCTION", "INVALID_REPO", "INVALID_WAIT")
            new_status = "approved" if preflight else "delivery_unknown"
            self.store.update_task(task_id, status=new_status, muse_delivery=error)
            return {"task_id": task_id, "status": new_status, "error": error}
        self.store.update_task(task_id, status="awaiting_muse", muse_delivery="sent",
                               muse_reply=result.get("reply"))
        return {"task_id": task_id, "status": "awaiting_muse",
                "sent": True, "reply_received": result["reply_received"],
                "reply": result["reply"], "note": result["note"]}

    def _complete(self, args: dict) -> dict:
        task = self.store.get_task(args.get("task_id", ""))
        if task is None:
            return {"error": "task not found"}
        if task["status"] not in ("awaiting_muse", "approved", "queued"):
            return {"error": f"task is {task['status']}, cannot complete"}
        self.store.update_task(task["task_id"], status="failed" if args.get("failed") else "done",
                               result=args.get("result"), diff=args.get("diff"), test_results=args.get("test_results"))
        return {"task_id": task["task_id"], "status": self.store.get_task(task["task_id"])["status"]}


def _authorize_form(params: dict) -> str:
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">\n'
        for k, v in params.items() if k not in ("approval_key",))
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>Allow Muse bridge access</title></head><body>"
        "<h1>Allow ChatGPT to use the Muse bridge?</h1>"
        f"<p>Client: {html.escape(params.get('client_id', ''))}<br>"
        f"Scope: {html.escape(params.get('scope', 'mcp:tools'))}<br>"
        "This grants the requesting ChatGPT client access to the bridge's "
        "Muse task tools. Only approve this page if you started the "
        "connection yourself.</p>"
        '<form method="post" action="/authorize">' + hidden +
        '<button type="submit">Allow access</button></form></body></html>')


def make_handler(bridge: Bridge, token: str | None, oauth=None, channel: ResidentChannel | None = None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep stdout clean
            pass

        def _send_json(self, code: int, payload: dict, extra: dict | None = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, code: int, body: str) -> None:
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _authorized(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer ") and oauth is not None and oauth.validate_access_token(auth[7:]):
                return True
            if token is None:
                return oauth is None  # open only when neither OAuth nor a token is configured
            return auth == f"Bearer {token}"

        def _unauthorized(self) -> None:
            extra = None
            if oauth is not None:
                extra = {"WWW-Authenticate":
                         f'Bearer resource_metadata="{oauth.public_url}/.well-known/oauth-protected-resource/mcp", scope="mcp:tools"'}
            self._send_json(401, {"error": "unauthorized"}, extra)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(length) if length else b""

        def _read_limited_json(self, max_bytes: int = 50000) -> dict | None:
            try:
                count = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return None
            if not 2 <= count <= max_bytes:
                return None
            try:
                payload = json.loads(self.rfile.read(count))
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                return None
            return payload if isinstance(payload, dict) else None

        def _resident_authorized(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if channel is None or not auth.startswith("Bearer "):
                return False
            return channel.authorize(auth[7:])

        def _read_form(self) -> dict:
            raw = self._read_body().decode("utf-8", "replace")
            return {k: v[0] for k, v in parse_qs(raw).items()}

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/agent/next":
                if not self._resident_authorized():
                    self._send_json(401, {"error": "unauthorized"})
                    return
                try:
                    wait = int((parse_qs(parsed.query).get("wait") or ["0"])[0])
                    item = channel.next_task(wait)
                except ValueError:
                    self._send_json(400, {"error": "invalid wait"})
                    return
                if item is None:
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                else:
                    self._send_json(200, item, {"Cache-Control": "no-store"})
                return
            if path == "/agent/fs_next":
                if not self._resident_authorized():
                    self._send_json(401, {"error": "unauthorized"})
                    return
                try:
                    wait = int((parse_qs(parsed.query).get("wait") or ["0"])[0])
                    item = channel.fs_next(wait)
                except ValueError:
                    self._send_json(400, {"error": "invalid wait"})
                    return
                if item is None:
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                else:
                    self._send_json(200, item, {"Cache-Control": "no-store"})
                return
            if path in ("/health", "/health/"):
                self._send_json(200, {"status": "ok", "version": VERSION, "tools": [t["name"] for t in TOOLS],
                                     "oauth": oauth is not None,
                                     "muse_cli_installed": muse_cli_adapter._available()})
                return
            if oauth is not None and path in ("/.well-known/oauth-protected-resource",
                                              "/.well-known/oauth-protected-resource/mcp"):
                self._send_json(200, oauth.protected_resource_metadata())
                return
            if oauth is not None and path == "/.well-known/oauth-authorization-server":
                self._send_json(200, oauth.authorization_server_metadata())
                return
            if oauth is not None and path == "/authorize":
                params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                self._send_html(200, _authorize_form(params))
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/")
            if path == "/mcp":
                self._handle_mcp()
                return
            if path == "/agent/pair":
                if channel is None:
                    self._send_json(404, {"error": "resident channel disabled"})
                    return
                body = self._read_limited_json()
                if body is None:
                    self._send_json(400, {"error": "invalid JSON"})
                    return
                paired = channel.exchange_pair(body.get("pair_code"), body.get("label", "muse-vm"))
                self._send_json(400 if "error" in paired else 200, paired,
                                {"Cache-Control": "no-store"})
                return
            if path == "/agent/gpt":
                # Never expose the billable GPT adapter to an anonymous client
                # or an ordinary OAuth browser token. Only a paired Muse VM.
                if not self._resident_authorized():
                    self._send_json(401, {"error": "unauthorized"})
                    return
                body = self._read_limited_json()
                if body is None:
                    self._send_json(400, {"error": "invalid JSON"})
                    return
                reply = gpt_connector.ask(body.get("prompt"))
                error = reply.get("error")
                code = (200 if not error else 400 if error == "INVALID_PROMPT" else
                        503 if error == "OPENAI_API_KEY_NOT_CONFIGURED" else
                        429 if error == "OPENAI_LIMITED" else 502)
                self._send_json(code, reply, {"Cache-Control": "no-store"})
                return
            if path == "/agent/complete":
                if not self._resident_authorized():
                    self._send_json(401, {"error": "unauthorized"})
                    return
                body = self._read_limited_json()
                if body is None:
                    self._send_json(400, {"error": "invalid JSON"})
                    return
                completed = channel.complete(body.get("task_id"), body.get("result"),
                                             body.get("failed", False), body.get("diff"),
                                             body.get("test_results"))
                self._send_json(400 if "error" in completed else 200, completed,
                                {"Cache-Control": "no-store"})
                return
            if path == "/agent/fs_result":
                if not self._resident_authorized():
                    self._send_json(401, {"error": "unauthorized"})
                    return
                # fs results are capped near 60000 JSON chars by the agent,
                # which needs a larger body limit than the task routes.
                body = self._read_limited_json(512_000)
                if body is None:
                    self._send_json(400, {"error": "invalid JSON"})
                    return
                delivered = channel.fs_complete(body.get("request_id"), body.get("result"))
                self._send_json(400 if "error" in delivered else 200, delivered,
                                {"Cache-Control": "no-store"})
                return
            if oauth is None:
                self._send_json(404, {"error": "not found"})
                return
            if path == "/register":
                try:
                    body = json.loads(self._read_body() or b"{}")
                except json.JSONDecodeError:
                    self._send_json(400, {"error": "invalid_request"})
                    return
                client = oauth.register_client(body.get("redirect_uris") or [])
                if client is None:
                    self._send_json(400, {"error": "invalid_redirect_uri"})
                    return
                self._send_json(201, client)
                return
            if path == "/authorize":
                form = self._read_form()
                redirect, error = oauth.authorize(form, form.get("approval_key", ""))
                if error:
                    self._send_html(400, f"<p>Authorization failed: {html.escape(error)}</p>")
                    return
                self.send_response(302)
                self.send_header("Location", redirect)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == "/token":
                form = self._read_form()
                pair, error = oauth.exchange_token(form)
                if error:
                    self._send_json(400, {"error": error})
                    return
                self._send_json(200, pair)
                return
            if path == "/revoke":
                form = self._read_form()
                oauth.revoke(form.get("token", ""))
                self._send_json(200, {})
                return
            self._send_json(404, {"error": "not found"})

        def _handle_mcp(self) -> None:
            if not self._authorized():
                self._unauthorized()
                return
            try:
                request = json.loads(self._read_body() or b"{}")
            except json.JSONDecodeError:
                self._send_json(400, {"error": "invalid JSON"})
                return
            method = request.get("method", "")
            req_id = request.get("id")
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "muse-bridge", "version": VERSION},
                          "instructions": INSTRUCTIONS}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = request.get("params", {})
                tool_result = bridge.call_tool(params.get("name", ""), params.get("arguments", {}) or {})
                result = {"content": [{"type": "text", "text": json.dumps(tool_result, ensure_ascii=False)}], "isError": "error" in tool_result}
            elif method == "ping":
                result = {}
            else:
                self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"unknown method: {method}"}})
                return
            self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": result})

    return Handler


def serve(host: str, port: int, store: TaskStore, repos: dict, default_checkout: str | None,
          token: str | None, oauth=None) -> ThreadingHTTPServer:
    bridge = Bridge(store, repos, default_checkout)
    channel = ResidentChannel(store, oauth.approval_key, oauth.public_url) if oauth else None
    bridge.channel = channel
    server = ThreadingHTTPServer((host, port), make_handler(bridge, token, oauth, channel))
    return server
