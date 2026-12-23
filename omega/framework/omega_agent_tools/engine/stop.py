"""停止。台帳・画面・モデル・予約のどれが壊れていても動く。ファイルと cgroup だけを使う。"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import signal
import time
from pathlib import Path

from .paths import home, limits


def global_flag() -> Path:
    return home() / "STOP"


def flags(run_id: str) -> tuple[Path, Path]:
    """(今すぐ止める, 段の区切りで止める)"""
    if not isinstance(run_id, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", run_id):
        raise ValueError("run の番号にパスは使えない")
    folder = home() / "runs" / run_id
    if folder.is_symlink():
        raise ValueError("run の置き場がリンクになっている")
    return folder / "STOP", folder / "STOP_AFTER_STAGE"


def closed() -> bool:
    return global_flag().exists()


def namespace(run_id: str | None = None) -> str:
    """A stop is local to this installation. Hash the full ID so prefixes and punctuation cannot alias."""
    root = hashlib.sha256(os.fsencode(home().resolve())).hexdigest()[:24]
    run = hashlib.sha256(run_id.encode()).hexdigest()[:24] + "-" if run_id is not None else ""
    return f"zyrun-{root}-{run}"


def groups(run_id: str | None = None) -> list[Path]:
    """この run（省略すると全部）の、いま子が入りうる cgroup。"""
    want = namespace(run_id)
    found = []
    for folder, dirs, _ in os.walk("/sys/fs/cgroup"):
        found += [Path(folder, d) for d in dirs if d.startswith(want)]
    return found


def _pids(paths) -> list[int]:
    out = []
    for path in paths:
        with contextlib.suppress(OSError):
            out += [int(x) for x in (path / "cgroup.procs").read_text().split()]
    return out


UNWATCHED = "UNWATCHED"  # cgroup の外で起こした段に残す印。中身は目印の環境変数（ZEYIN_STAGE=…）


def unwatched(run_id: str | None = None) -> list[bytes]:
    """cgroup の外で起こした段の目印。1つでもあれば、止めても子が残っていないとは確かめられない。"""
    found = []
    for mark in (home() / "runs").glob(f"{run_id or '*'}/stages/*/*/{UNWATCHED}"):
        with contextlib.suppress(OSError):
            found.append(mark.read_bytes().strip())
    return found


def marked(marks) -> list[int]:
    """目印の環境変数を持つプロセス。cgroup が無いときの代わりで、目印を消した孫は見落とす。"""
    marks, found = set(marks), []
    if not marks:
        return found
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            state = Path("/proc", name, "stat").read_text().rsplit(")", 1)[1].split()[0]
            if state != "Z" and marks & set(Path("/proc", name, "environ").read_bytes().split(b"\0")):
                found.append(int(name))
        except (OSError, IndexError):
            continue
    return found


def stop(run_id: str | None = None, *, now=True, grace_s: float | None = None) -> dict:
    """run_id が無ければ全部。now=False なら、いまの段が終わったところで止める。"""
    started = time.monotonic()
    grace_s = limits()["stop_grace_seconds"] if grace_s is None else grace_s
    if run_id is None:
        global_flag().write_text(str(time.time()))
    else:
        flag = flags(run_id)[0 if now else 1]
        if not flag.parent.is_dir():
            raise KeyError(f"run が無い: {run_id}")
        with os.fdopen(os.open(flag, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as stream:
            stream.write(str(time.time()))
    if not now:
        return {"accepted": True, "confirmed": False, "left": None, "seconds": 0.0, "how": "段の区切りで止まる"}
    paths, loose = groups(run_id), unwatched(run_id)
    for pid in _pids(paths) + marked(loose):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
    deadline = started + limits()["stop_deadline_seconds"]
    while (_pids(paths) or marked(loose)) and time.monotonic() < min(started + grace_s, deadline):
        time.sleep(0.05)
    for path in paths:
        with contextlib.suppress(OSError):
            (path / "cgroup.kill").write_text("1")
    while (left := _pids(paths + groups(run_id)) + marked(loose)) and time.monotonic() < deadline:
        for pid in marked(loose):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.05)
    usable = Path("/sys/fs/cgroup/cgroup.controllers").exists()
    how = ("cgroup が使えないため確かめられない" if not usable else
           "cgroup の外で起こした段がある。目印で止めたが、目印を消した孫までは確かめられない" if loose else "cgroup")
    return {"accepted": True, "confirmed": usable and not left and not loose, "left": len(left), "seconds": round(time.monotonic() - started, 2), "how": how}


def reopen() -> None:
    global_flag().unlink(missing_ok=True)
