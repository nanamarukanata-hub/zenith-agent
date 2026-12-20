"""Filesystem and shell operations executed by the VM-side fs agent.

Owner scope (2026-12-20): the resident agent runs as the VM's own user on
the owner's personal Muse VM, and ChatGPT is deliberately given general
file and shell access through it. There is therefore NO path containment
and NO secret-file deny list in this module: any path the agent process
can reach may be read or written, and symlinks are followed.

What remains here is purely mechanical safeguarding, so a single call
cannot wedge or flood the channel:

- text ops are UTF-8; a read target that is not valid UTF-8 comes back
  base64-encoded instead of failing;
- size caps on reads, writes, search matches and exec output;
- writes are atomic (temp file + os.replace) and preserve an existing
  file's mode; edits require the old text to occur exactly once;
- results are capped to RESULT_JSON_MAX characters of JSON.

Every function takes an explicit ``base`` (the directory relative paths
and the default exec cwd resolve against, normally ~/workspace) so tests
can run without the network or the real home directory.
"""
from __future__ import annotations

import base64
import codecs
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from typing import Any

TEXT_READ_CAP = 65536        # bytes of UTF-8 text per read
BINARY_READ_CAP = 32768      # bytes returned base64 for non-UTF-8 files
WRITE_CAP = 131072           # bytes of UTF-8 content per write
SEARCH_MATCH_CAP = 100
SEARCH_LINE_CAP = 300
SEARCH_OUTPUT_CAP = 2_000_000
LIST_CAP = 200
EXEC_OUTPUT_CAP = 8000       # chars per stream
EXEC_DEFAULT_TIMEOUT = 60
EXEC_MAX_TIMEOUT = 300
RESULT_JSON_MAX = 60000

_LINE_REF = re.compile(r"^(.*?):(\d+):(.*)$", re.DOTALL)


class FsError(Exception):
    """A clean, reportable operation failure (bad path, bad args, ...)."""


def resolve_path(value: Any, base: Path) -> Path:
    """Resolve ``value`` against ``base``; ~ and symlinks are followed.

    No containment check: absolute paths outside ``base`` are allowed.
    """
    if not isinstance(value, str) or not value.strip():
        raise FsError("path must be a nonempty string")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path(base) / path
    return path.resolve()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = None
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=".muse-fs-", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _looks_binary(chunk: bytes) -> bool:
    return b"\x00" in chunk[:8192]


def _decode_text(chunk: bytes) -> str | None:
    """Decode UTF-8 tolerating a multibyte char split at the chunk end."""
    if _looks_binary(chunk):
        return None
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        return decoder.decode(chunk, final=False)
    except UnicodeDecodeError:
        return None


def _do_list(args: dict, base: Path) -> dict:
    path = resolve_path(args.get("path", "."), base)
    if not path.exists():
        raise FsError(f"not found: {path}")
    if not path.is_dir():
        raise FsError(f"not a directory: {path}")
    children = sorted(path.iterdir(), key=lambda p: (not _safe_is_dir(p), p.name))
    entries = []
    for child in children[:LIST_CAP]:
        entry: dict[str, Any] = {"name": child.name,
                                 "type": "dir" if _safe_is_dir(child)
                                 else "file" if _safe_is_file(child) else "other"}
        if entry["type"] == "file":
            try:
                entry["size"] = child.stat().st_size
            except OSError:
                pass
        entries.append(entry)
    return {"ok": True, "path": str(path), "entries": entries,
            "count": len(entries), "total": len(children),
            "truncated": len(children) > LIST_CAP}


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _do_read(args: dict, base: Path) -> dict:
    path = resolve_path(args.get("path"), base)
    offset = args.get("offset", 1)
    limit = args.get("limit", 400)
    if type(offset) is not int or offset < 1:
        raise FsError("offset must be an integer >= 1")
    if type(limit) is not int or limit < 1:
        raise FsError("limit must be an integer >= 1")
    limit = min(limit, 10000)
    if not path.exists():
        raise FsError(f"not found: {path}")
    if not path.is_file():
        raise FsError(f"not a file: {path}")
    size = path.stat().st_size
    with path.open("rb") as f:
        raw = f.read(TEXT_READ_CAP + 1)
    text = _decode_text(raw[:TEXT_READ_CAP])
    if text is None:
        with path.open("rb") as f:
            blob = f.read(BINARY_READ_CAP)
        return {"ok": True, "path": str(path), "encoding": "base64",
                "content": base64.b64encode(blob).decode("ascii"),
                "size": size, "truncated": size > BINARY_READ_CAP,
                "note": "target is not valid UTF-8 text; returned base64"}
    lines = text.splitlines()
    window = lines[offset - 1: offset - 1 + limit]
    truncated = len(raw) > TEXT_READ_CAP or offset - 1 + limit < len(lines)
    return {"ok": True, "path": str(path), "encoding": "utf-8",
            "offset": offset, "limit": limit,
            "lines_returned": len(window), "size": size,
            "content": "\n".join(window), "truncated": truncated}


def _do_write(args: dict, base: Path) -> dict:
    path = resolve_path(args.get("path"), base)
    content = args.get("content")
    if not isinstance(content, str):
        raise FsError("content must be a string")
    data = content.encode("utf-8")
    if len(data) > WRITE_CAP:
        raise FsError(f"content exceeds {WRITE_CAP} bytes")
    if path.exists() and path.is_dir():
        raise FsError(f"is a directory: {path}")
    _atomic_write(path, data)
    return {"ok": True, "path": str(path), "bytes": len(data)}


def _do_edit(args: dict, base: Path) -> dict:
    path = resolve_path(args.get("path"), base)
    old_text, new_text = args.get("old_text"), args.get("new_text")
    if not isinstance(old_text, str) or not old_text:
        raise FsError("old_text must be a nonempty string")
    if not isinstance(new_text, str):
        raise FsError("new_text must be a string")
    if not path.is_file():
        raise FsError(f"not a file: {path}")
    raw = path.read_bytes()
    if _looks_binary(raw):
        raise FsError("file appears to be binary; edit requires UTF-8 text")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise FsError("file is not valid UTF-8 text") from None
    count = text.count(old_text)
    if count != 1:
        raise FsError(f"old_text occurs {count} times; exactly once required")
    _atomic_write(path, text.replace(old_text, new_text).encode("utf-8"))
    return {"ok": True, "path": str(path)}


def _do_search(args: dict, base: Path) -> dict:
    query = args.get("query")
    if not isinstance(query, str) or not query:
        raise FsError("query must be a nonempty string")
    path = resolve_path(args.get("path", "."), base)
    if not path.exists():
        raise FsError(f"not found: {path}")
    rg = shutil.which("rg")
    if rg:
        cmd = [rg, "--no-heading", "--line-number", "--with-filename",
               "--no-ignore", "--hidden", "-e", query, "--", str(path)]
    else:
        cmd = ["grep", "-rnH", "--binary-files=without-match",
               "-e", query, "--", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise FsError("search timed out after 30 seconds") from None
    except OSError as exc:
        raise FsError(f"search failed to run: {exc}") from None
    if proc.returncode not in (0, 1):
        detail = proc.stderr.decode("utf-8", "replace").strip()[:300]
        raise FsError(f"search failed: {detail or 'invalid query'}")
    out = proc.stdout[:SEARCH_OUTPUT_CAP]
    output_capped = len(proc.stdout) > SEARCH_OUTPUT_CAP
    matches = []
    truncated = output_capped
    for line in out.decode("utf-8", "replace").splitlines():
        ref = _LINE_REF.match(line)
        if ref is None:
            continue
        if len(matches) >= SEARCH_MATCH_CAP:
            truncated = True
            break
        matches.append({"path": ref.group(1), "line": int(ref.group(2)),
                        "text": ref.group(3)[:SEARCH_LINE_CAP]})
    return {"ok": True, "query": query, "path": str(path),
            "matches": matches, "count": len(matches), "truncated": truncated}


def _cap_stream(data: bytes | None) -> tuple[str, bool]:
    text = (data or b"").decode("utf-8", "replace")
    return text[:EXEC_OUTPUT_CAP], len(text) > EXEC_OUTPUT_CAP


def _do_exec(args: dict, base: Path) -> dict:
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        raise FsError("command must be a nonempty string")
    cwd_value = args.get("cwd")
    cwd = Path(base) if cwd_value is None else resolve_path(cwd_value, base)
    if not cwd.is_dir():
        raise FsError(f"cwd is not a directory: {cwd}")
    timeout = args.get("timeout_seconds", EXEC_DEFAULT_TIMEOUT)
    if type(timeout) is not int or timeout < 1:
        raise FsError("timeout_seconds must be an integer >= 1")
    timeout = min(timeout, EXEC_MAX_TIMEOUT)
    try:
        proc = subprocess.run(["/bin/bash", "-c", command], cwd=str(cwd),
                              stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        stdout, stdout_cut = _cap_stream(exc.stdout)
        stderr, stderr_cut = _cap_stream(exc.stderr)
        return {"ok": True, "returncode": None, "timed_out": True,
                "timeout_seconds": timeout, "cwd": str(cwd),
                "stdout": stdout, "stderr": stderr,
                "stdout_truncated": stdout_cut, "stderr_truncated": stderr_cut,
                "note": f"killed after {timeout} second timeout"}
    except OSError as exc:
        raise FsError(f"exec failed to run: {exc}") from None
    stdout, stdout_cut = _cap_stream(proc.stdout)
    stderr, stderr_cut = _cap_stream(proc.stderr)
    return {"ok": True, "returncode": proc.returncode, "timed_out": False,
            "timeout_seconds": timeout, "cwd": str(cwd),
            "stdout": stdout, "stderr": stderr,
            "stdout_truncated": stdout_cut, "stderr_truncated": stderr_cut}


_OPS = {"list": _do_list, "read": _do_read, "search": _do_search,
        "write": _do_write, "edit": _do_edit, "exec": _do_exec}


def _cap_result(result: dict) -> dict:
    """Shrink an oversized result so its JSON stays under RESULT_JSON_MAX."""
    if len(json.dumps(result, ensure_ascii=False)) <= RESULT_JSON_MAX:
        return result
    result = dict(result)
    result["truncated"] = True
    for key in ("matches", "entries"):
        while isinstance(result.get(key), list) and result[key] and \
                len(json.dumps(result, ensure_ascii=False)) > RESULT_JSON_MAX:
            result[key].pop()
    if isinstance(result.get("content"), str):
        content = result["content"]
        while content and len(json.dumps(result, ensure_ascii=False)) > RESULT_JSON_MAX:
            content = content[: len(content) // 2]
            result["content"] = content
    if len(json.dumps(result, ensure_ascii=False)) > RESULT_JSON_MAX:
        return {"ok": bool(result.get("ok")), "op": result.get("op"),
                "truncated": True, "note": "result exceeded the size cap"}
    return result


def execute_op(op: Any, args: Any, base: Path) -> dict:
    """Run one op and always return a JSON-able result dict."""
    handler = _OPS.get(op) if isinstance(op, str) else None
    if handler is None:
        return {"ok": False, "op": op, "error": f"unknown op: {op!r}"}
    if not isinstance(args, dict):
        return {"ok": False, "op": op, "error": "args must be an object"}
    try:
        result = handler(args, Path(base))
    except FsError as exc:
        result = {"ok": False, "error": str(exc)}
    except OSError as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    except Exception as exc:  # an op failure must never kill the agent loop
        result = {"ok": False, "error": f"internal error: {exc}"}
    result.setdefault("op", op)
    return _cap_result(result)
