"""常駐の確認と起こし直し。いまは予約の常駐 pueued だけ（T3-8）。

  state  … 番号ファイル・プロセス・ソケットを見て、動いている／死んでいる（古い番号ファイルとソケットが残る）／無い を出す
  ensure … 死んでいれば、古い物が本当に死んでいるかを確かめてから片付け、起こし直し、ソケットに繋がるまで待つ。
           待ちの仕事が残っていれば起こし直さない（人が見ないまま動き出すため）。動いていれば何もしない。
  boot   … 起動のたびに ensure を呼ぶ systemd の単位（zeyin-scheduler.service）を書く・有効にする・外す。
           単位は ZEYIN_PRINCIPAL=scheduler で `zeyin env service --execute` を呼ぶ。scheduler に許すのは machine.service（起こすだけ）。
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


UNIT = "zeyin-scheduler.service"


def unit_dir() -> Path:
    return Path(os.environ.get("ZEYIN_SYSTEMD_DIR") or "/etc/systemd/system")


WATCH = "zeyin-watch.service"
TIMER = "zeyin-watch.timer"


def _environment() -> str:
    """単位に写す環境。決めた名前だけで、秘密は入れない。"""
    from ..engine.paths import home
    keep = {"HOME": str(Path.home()), "ZEYIN_HOME": str(home()), "ZEYIN_PRINCIPAL": "scheduler",
            "PATH": f"{bin_dir()}:/usr/local/bin:/usr/bin:/bin"}
    for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "ZEYIN_BIN"):  # XDG_RUNTIME_DIR は渡さない（起動時に無く、ソケットの場所が変わるため）
        if os.environ.get(name):
            keep[name] = os.environ[name]
    return "".join(f"Environment={k}={v}\n" for k, v in keep.items())


def unit_text(zeyin: str) -> str:
    """いまの置き場（HOME・ZEYIN_HOME・XDG）のまま、起動のたびに常駐を確かめる単位。"""
    env = _environment()
    return ("[Unit]\nDescription=ZEYIN: start the task scheduler (pueued) after boot\nAfter=local-fs.target\n\n"
            "[Service]\nType=oneshot\n# pueued は自分で常駐する。単位を「動作中」のまま残し、起こした常駐を止めないため\nRemainAfterExit=yes\n"
            f"{env}ExecStart={zeyin} env service --execute --plain\nTimeoutStartSec=60\n\n[Install]\nWantedBy=multi-user.target\n")


def _systemctl(*args) -> None:
    tool = shutil.which("systemctl")
    if not tool:
        raise EnvError("systemctl が無い。この機械は systemd で起動していない")
    done = subprocess.run([tool, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise EnvError(f"systemctl {' '.join(args)} 終了コード {done.returncode}: {done.stderr.strip()[-200:]}")


def watch_units(zeyin: str) -> dict[str, str]:
    """見張り（zeyin watch）を、起動の10分後から1時間ごとに回す単位と時計。"""
    service = ("[Unit]\nDescription=ZEYIN: offline health check (zeyin watch)\nAfter=local-fs.target\n\n"
               f"[Service]\nType=oneshot\n{_environment()}"
               "# 見つけた失敗は state/watch.json と zeyin status に出る。失敗があると終了 1 なので、この単位も失敗として見える\n"
               f"ExecStart={zeyin} watch --plain\nTimeoutStartSec=300\n")
    timer = ("[Unit]\nDescription=ZEYIN: run zeyin watch every hour\n\n[Timer]\nOnBootSec=10min\nOnUnitActiveSec=1h\nRandomizedDelaySec=2min\n\n"
             "[Install]\nWantedBy=timers.target\n")
    return {WATCH: service, TIMER: timer}


def units(zeyin: str) -> dict[str, str]:
    return {UNIT: unit_text(zeyin), **watch_units(zeyin)}


def boot(zeyin: str, execute: bool = False, remove: bool = False) -> dict:
    """起動時の単位（常駐を確かめる単位と、見張りの単位・時計）を書く（remove なら外す）。前の単位は記録に残す。"""
    from datetime import datetime
    from ..engine.paths import home
    want = {name: None if remove else text for name, text in units(zeyin).items()}
    now = {name: (unit_dir() / name).read_text(encoding="utf-8") if (unit_dir() / name).exists() else None for name in want}
    path, text = unit_dir() / UNIT, None if remove else "\n".join(f"# {name}\n{body}" for name, body in want.items())
    rows = [{"unit": name, "path": str(unit_dir() / name), "change": "same" if now[name] == want[name] else "remove" if remove else "write"} for name in want]
    if all(r["change"] == "same" for r in rows):
        return {"did": "nothing", "path": str(path), "text": text, "units": rows}
    if not execute:
        return {"did": "preview", "path": str(path), "text": text, "before": now[UNIT], "would": "remove" if remove else "write", "units": rows}
    old = {name: body for name, body in now.items() if body is not None and body != want[name]}
    if old:
        keep = home() / "state" / "env" / datetime.now().strftime("%Y%m%d-%H%M%S-boot")
        keep.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name, body in old.items():
            (keep / name).write_text(body, encoding="utf-8")
    if remove:
        for name in (TIMER, UNIT):
            if now[name] is not None:
                _systemctl("disable", name)
        for name in want:
            (unit_dir() / name).unlink(missing_ok=True)
        _systemctl("daemon-reload")
        return {"did": "removed", "path": str(path), "text": None, "units": rows}
    for name, body in want.items():
        if now[name] == body:
            continue
        temp = unit_dir() / f".{name}.new"
        temp.write_text(body, encoding="utf-8")
        temp.chmod(0o644)
        os.replace(temp, unit_dir() / name)
    _systemctl("daemon-reload")
    _systemctl("enable", UNIT)
    _systemctl("enable", "--now", TIMER)  # 時計は今から刻む。常駐の単位はもう動いているので起こさない
    return {"did": "written", "path": str(path), "text": text, "units": rows}
