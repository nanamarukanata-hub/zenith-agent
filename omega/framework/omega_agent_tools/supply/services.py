"""常駐の確認と起こし直し。いまは予約の常駐 pueued だけ（T3-8）。

  state  … 番号ファイル・プロセス・ソケットを見て、動いている／死んでいる（古い番号ファイルとソケットが残る）／無い を出す
  ensure … 死んでいれば、古い物が本当に死んでいるかを確かめてから片付け、起こし直し、ソケットに繋がるまで待つ。
           待ちの仕事が残っていれば起こし直さない（人が見ないまま動き出すため）。動いていれば何もしない。
起動時の復旧からは `zeyin env service --execute` を1行呼べばよい。sudo は使わない。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import yaml

from .env import EnvError, _clean_env, bin_dir

WAITING = ("Queued", "Stashed", "Locked")


def _config() -> dict:
    path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "pueue" / "pueue.yml"
    try:
        return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("shared") or {} if path.exists() else {}
    except (OSError, yaml.YAMLError):
        return {}


def folder() -> Path:
    named = _config().get("pueue_directory")
    return Path(os.path.expanduser(named)) if named else Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "pueue"


def sockets() -> list[Path]:
    named = _config().get("unix_socket_path")
    if named:
        return [Path(os.path.expanduser(named))]
    runtime = _config().get("runtime_directory")
    places = [Path(os.path.expanduser(runtime))] if runtime else [folder()]
    return sorted(p for d in places for p in d.glob("pueue_*.socket"))


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip().startswith("pueued")
    except OSError:
        return False


def _listening(path: Path) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(str(path))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _waiting() -> int:
    try:
        data = json.loads((folder() / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    count = 0
    for t in (data.get("tasks") or {}).values():
        st = t.get("status")
        name = st if isinstance(st, str) else next(iter(st), "") if isinstance(st, dict) else ""
        count += name in WAITING
    return count


def state() -> dict:
    pidfile = folder() / "pueue.pid"
    try:
        pid = int(pidfile.read_text().strip())
    except (OSError, ValueError):
        pid = None
    socks = sockets()
    up = [str(s) for s in socks if _listening(s)]
    process = bool(pid and _alive(pid))
    now = "running" if process and up else "dead" if pid or socks else "absent"
    return {"service": "pueued", "pid": pid, "process": process, "sockets": [str(s) for s in socks], "listening": up, "state": now,
            "waiting": _waiting(), "folder": str(folder())}


def ensure(execute: bool = False, wait: float = 10.0) -> dict:
    before = state()
    if before["state"] == "running":
        return {"did": "nothing", "before": before, "after": before}
    if before["waiting"]:
        raise EnvError(f"待ちの仕事が {before['waiting']} 件残っている。起こすと人が見ないまま動き出すので起こさない。pueue の状態を見てから手で起こす")
    if before["process"]:
        raise EnvError(f"pueued（pid {before['pid']}）は動いているのにソケットに繋がらない。止めずに報告する")
    stale = ([str(folder() / "pueue.pid")] if before["pid"] else []) + [s for s in before["sockets"] if s not in before["listening"]]
    if not execute:
        return {"did": "preview", "before": before, "would_remove": stale, "would_start": "pueued --daemonize"}
    daemon = shutil.which("pueued", path=f"{bin_dir()}{os.pathsep}{os.environ.get('PATH', '')}")
    if not daemon:
        raise EnvError("pueued が無い。zeyin env plan で入れる")
    for path in stale:  # 番号の主がもう居ないことと、ソケットに誰も居ないことは上で確かめた
        Path(path).unlink(missing_ok=True)
    # 常駐した子が出力の管を握ったままになるので、管は渡さない。理由は pueued 自身の記録に残る
    done = subprocess.run([daemon, "--daemonize"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
                          env=_clean_env(), start_new_session=True)
    if done.returncode:
        raise EnvError(f"pueued を起こせない（終了コード {done.returncode}）。{folder() / 'log'} を見る")
    deadline = time.monotonic() + wait
    after = state()
    while after["state"] != "running" and time.monotonic() < deadline:
        time.sleep(0.25)
        after = state()
    if after["state"] != "running":
        raise EnvError(f"起こしたが、{wait:.0f} 秒待ってもソケットに繋がらない")
    return {"did": "started", "removed": stale, "before": before, "after": after}
