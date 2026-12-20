"""Muse VM resident filesystem/shell agent for the Muse ChatGPT Bridge.

Long-polls the bridge for file and shell requests submitted through the
MCP tools (muse_fs_* / muse_exec), executes exactly those operations via
``muse_bridge.fs_policy.execute_op`` and posts the results back. It
executes nothing else: no task instructions, no arbitrary dispatch.

The agent runs as the VM's own user with the owner's consent to general
file and shell access (see fs_policy's docstring); the only safeguards
are the mechanical caps in fs_policy. Every executed op is audit-logged
as one JSON line in ``fs-agent.log`` in the state dir, recording the op,
its path (or the exec command string) and the outcome — never file
contents.

Python 3.10+, standard library only. No Muse account cookies.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import fs_policy
from .vm_courier import (CourierError, DEFAULT_BASE, DEFAULT_HOME, TASK_ID,
                         _base, _load_token, _private_dir)

# fs_next responses carry submitted args, whose write content alone may
# be 128KB before JSON escaping, so vm_courier's 128KB response cap is
# too small here; this variant mirrors its semantics with a larger cap.
MAX_RESPONSE = 4_000_000


def _request_fs(base: str, path: str, *, token: str,
                payload: dict | None = None, timeout: int = 40) -> tuple[int, Any]:
    headers = {"Accept": "application/json", "Cache-Control": "no-store",
               "Authorization": "Bearer " + token}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(base + path, headers=headers, data=data,
                      method="POST" if payload is not None else "GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            status = response.status
            if status == 204:
                return status, None
            data = response.read(MAX_RESPONSE + 1)
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise CourierError("authentication rejected; verify pairing or rotate") from None
        raise CourierError("Bridge HTTP error " + str(exc.code)) from None
    except (URLError, TimeoutError, OSError):
        raise CourierError("Bridge network request failed") from None
    if len(data) > MAX_RESPONSE:
        raise CourierError("Bridge response too large")
    try:
        body = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        raise CourierError("Bridge did not return valid JSON") from None
    if not isinstance(body, dict):
        raise CourierError("unexpected Bridge response schema")
    return status, body


def _log(root: Path, record: dict) -> None:
    try:
        with (root / "fs-agent.log").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass  # the audit log must never break request handling


def _handle(base: str, root: Path, token: str, item: dict, workdir: Path) -> None:
    request_id = item.get("request_id")
    if not isinstance(request_id, str) or not TASK_ID.fullmatch(request_id):
        print("fs agent: bridge sent invalid request id; ignored", file=sys.stderr)
        return
    op = item.get("op")
    args = item.get("args") if isinstance(item.get("args"), dict) else {}
    result = fs_policy.execute_op(op, args, workdir)
    _log(root, {"ts": round(time.time(), 3), "request_id": request_id,
                "op": op, "path": args.get("path"),
                "command": args.get("command") if op == "exec" else None,
                "ok": result.get("ok"), "error": result.get("error")})
    _, response = _request_fs(base, "/agent/fs_result", token=token,
                              payload={"request_id": request_id, "result": result})
    if response.get("status") != "delivered":
        print(f"fs agent: result for {request_id} was not acknowledged",
              file=sys.stderr)


def poll(base: str, root: Path) -> None:
    token = _load_token(root)
    workdir = Path.home() / "workspace"
    failures = 0
    while True:
        try:
            status, response = _request_fs(base, "/agent/fs_next?wait=25", token=token)
            failures = 0
            if status != 204 and isinstance(response, dict):
                _handle(base, root, token, response, workdir)
        except CourierError as exc:
            if "authentication rejected" in str(exc):
                raise
            failures += 1
            print("fs agent reconnect: " + str(exc), file=sys.stderr)
            time.sleep(min(60, 2 ** min(failures, 5)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Muse VM resident filesystem/shell agent (paired bridge only)")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("poll", help="Long-poll fs/exec requests, execute and report them")
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        base = _base(args.base)
        root = args.home.expanduser()
        _private_dir(root)
        poll(base, root)
        return 0
    except (CourierError, OSError, UnicodeError) as exc:
        print("fs agent error: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
