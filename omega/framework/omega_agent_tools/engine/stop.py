"""停止。台帳・画面・モデル・予約のどれが壊れていても動く。ファイルと cgroup だけを使う。"""
from __future__ import annotations

import contextlib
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
    folder = home() / "runs" / run_id
    return folder / "STOP", folder / "STOP_AFTER_STAGE"


def closed() -> bool:
    return global_flag().exists()


def groups(run_id: str | None = None) -> list[Path]:
    """この run（省略すると全部）の、いま子が入りうる cgroup。"""
    want = "zeyin-" + (re.sub(r"[^A-Za-z0-9.-]", "_", run_id) + "_" if run_id else "")
    found = []
    for folder, dirs, _ in os.walk("/sys/fs/cgroup"):
        found += [Path(folder, d) for d in dirs if d.startswith(want) and not d.startswith("zeyin-probe")]
    return found


def _pids(paths) -> list[int]:
    out = []
    for path in paths:
        with contextlib.suppress(OSError):
            out += [int(x) for x in (path / "cgroup.procs").read_text().split()]
    return out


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
        flag.write_text(str(time.time()))
    if not now:
        return {"accepted": True, "confirmed": False, "left": None, "seconds": 0.0, "how": "段の区切りで止まる"}
    paths = groups(run_id)
    for pid in _pids(paths):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
    deadline = started + limits()["stop_deadline_seconds"]
    while _pids(paths) and time.monotonic() < min(started + grace_s, deadline):
        time.sleep(0.05)
    for path in paths:
        with contextlib.suppress(OSError):
            (path / "cgroup.kill").write_text("1")
    while (left := _pids(paths + groups(run_id))) and time.monotonic() < deadline:
        time.sleep(0.05)
    usable = Path("/sys/fs/cgroup/cgroup.controllers").exists()
    return {"accepted": True, "confirmed": usable and not left, "left": len(left), "seconds": round(time.monotonic() - started, 2),
            "how": "cgroup" if usable else "cgroup が使えないため確かめられない"}


def reopen() -> None:
    global_flag().unlink(missing_ok=True)
