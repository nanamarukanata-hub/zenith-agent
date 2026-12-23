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
    via = by_unit()
    how = f"systemctl restart {UNIT}" if via else "pueued --daemonize"
    if not execute:
        return {"did": "preview", "before": before, "would_remove": stale, "would_start": how}
    daemon = shutil.which("pueued", path=f"{bin_dir()}{os.pathsep}{os.environ.get('PATH', '')}")
    if not daemon:
        raise EnvError("pueued が無い。zeyin env plan で入れる")
    for path in stale:  # 番号の主がもう居ないことと、ソケットに誰も居ないことは上で確かめた
        Path(path).unlink(missing_ok=True)
    if via:
        # 単位の中で、この命令がもう一度呼ばれて pueued を起こす。常駐は単位の持ち物になり、呼んだ端末が片付けられても残る
        _systemctl("restart", UNIT)
    else:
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
        raise EnvError(f"起こしたが、{wait:.0f} 秒待ってもソケットに繋がらない" + (f"。journalctl -u {UNIT} を見る" if via else ""))
    return {"did": "started", "via": how, "removed": stale, "before": before, "after": after}


def inside_unit() -> bool:
    """いま常駐の単位の中（systemd が起こした命令）で動いているか。"""
    try:
        return any(line.rstrip().endswith("/" + UNIT) for line in Path("/proc/self/cgroup").read_text().splitlines())
    except OSError:
        return False


def by_unit() -> bool:
    """常駐の単位が書いてあり、その外から起こすなら、単位を通して起こす。

    端末や道具の中から直に起こした pueued は、呼んだ側の後始末で一緒に消えることがある（起こして10分以内に消えた機械がある）。
    単位を通せば常駐は単位の持ち物になり、systemctl status でも見える。"""
    return (unit_dir() / UNIT).exists() and not inside_unit() and bool(shutil.which("systemctl"))


UNIT = "zeyin-scheduler.service"


def unit_dir() -> Path:
    return Path(os.environ.get("ZEYIN_SYSTEMD_DIR") or "/etc/systemd/system")


WATCH = "zeyin-watch.service"
TIMER = "zeyin-watch.timer"
ACCEPT = "zeyin-acceptance.service"
ACCEPT_TIMER = "zeyin-acceptance.timer"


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


def acceptance_units(zeyin: str) -> dict[str, str]:
    """config.yaml の acceptance: {fresh: 置き場, ref: 版} があれば、毎日1回（UTC 0:30）まっさらな複製で受入を流す単位と時計。
    A-13（別の日の再現）は、同じ版・同じ目録を別の日に流して確かめる。"""
    import yaml
    from ..engine.paths import home
    path = home() / "config.yaml"
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    got = data.get("acceptance") or {}
    if not got.get("fresh"):
        return {}
    words = [str(got["fresh"]), *([str(got["ref"])] if got.get("ref") else [])]
    if any(c in w for w in words for c in '"\\\n\r%$'):
        raise EnvError("config.yaml の acceptance.fresh・ref に、単位に書けない文字がある")
    ref = f' --ref "{words[1]}"' if len(words) > 1 else ""
    service = ("[Unit]\nDescription=ZEYIN: daily acceptance on a fresh clone\nAfter=local-fs.target\n\n"
               f"[Service]\nType=oneshot\nDelegate=yes\n{_environment()}"
               f'ExecStart={zeyin} acceptance --fresh "{words[0]}"{ref} --plain\nTimeoutStartSec=3600\nNice=10\n')
    timer = ("[Unit]\nDescription=ZEYIN: run acceptance once a day\n\n[Timer]\nOnCalendar=*-*-* 00:30:00 UTC\nPersistent=true\nRandomizedDelaySec=5min\n\n"
             "[Install]\nWantedBy=timers.target\n")
    return {ACCEPT: service, ACCEPT_TIMER: timer}


def units(zeyin: str) -> dict[str, str]:
    return {UNIT: unit_text(zeyin), **watch_units(zeyin), **acceptance_units(zeyin)}


def forgets_on_reboot(path: Path | None = None, table: str | None = None) -> str | None:
    """単位の置き場が再起動で消える場所（メモリ上の tmpfs、書いた層がメモリ上にある overlay）なら、その理由。"""
    target = Path(path or unit_dir()).resolve()
    try:
        lines = (Path("/proc/self/mountinfo").read_text(encoding="utf-8") if table is None else table).splitlines()
    except OSError:
        return None
    best = None
    for line in lines:
        left, _, right = line.partition(" - ")
        fields, rest = left.split(), right.split()
        if len(fields) < 5 or len(rest) < 3:
            continue
        mount = Path(fields[4].replace("\\040", " "))
        if (target == mount or mount in target.parents) and (best is None or len(str(mount)) > len(str(best[0]))):
            best = (mount, rest[0], rest[2])
    if best is None:
        return None
    mount, kind, options = best
    if kind in ("tmpfs", "ramfs"):
        return f"{mount} は {kind}（メモリ上）"
    upper = next((o.split("=", 1)[1] for o in options.split(",") if o.startswith("upperdir=")), "")
    if kind == "overlay" and upper.startswith(("/run/", "/dev/shm/", "/tmp/")):
        return f"{mount} は overlay で、書いた物は {upper}（メモリ上）に入る"
    return None


def _combined(units_: dict) -> str:
    return "\n".join(f"# {name}\n{body}" for name, body in units_.items() if body is not None)


def _saved_path() -> Path:
    from ..engine.paths import home
    return home() / "state" / "env" / "boot.json"


def saved() -> dict | None:
    """最後に書いた起動時の単位（中身と番号）。戻すときは、台帳に残る番号と合うものだけを使う。"""
    try:
        got = json.loads(_saved_path().read_text(encoding="utf-8"))
        return got if isinstance(got.get("units"), dict) and got.get("sha256") else None
    except (OSError, ValueError):
        return None


def content_digest(got: dict) -> str:
    """記録に書かれた番号ではなく、実際に書き戻す中身から計り直した番号。"""
    from ..govern import audit
    return audit.digest(_combined(got["units"]))


def _save(units_: dict | None) -> None:
    from ..govern import audit
    path = _saved_path()
    if units_ is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(".boot.json.new")
    kept = {name: body for name, body in units_.items() if body is not None}
    temp.write_text(json.dumps({"units": kept, "sha256": audit.digest(_combined(kept))}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


def drift(got: dict | None = None) -> list[str]:
    """記録した単位のうち、無くなったか中身が変わったもの。"""
    got = saved() if got is None else got
    if not got:
        return []
    return [name for name, body in got["units"].items() if not (unit_dir() / name).exists() or (unit_dir() / name).read_text(encoding="utf-8") != body]


def _write(want: dict, now: dict) -> None:
    for name, body in want.items():
        if now.get(name) == body:
            continue
        if body is None:  # 設定を外した単位は、時計を止めてから消す
            if name.endswith(".timer"):
                _systemctl("disable", "--now", name)
            (unit_dir() / name).unlink(missing_ok=True)
            continue
        temp = unit_dir() / f".{name}.new"
        temp.write_text(body, encoding="utf-8")
        temp.chmod(0o644)
        os.replace(temp, unit_dir() / name)
    _systemctl("daemon-reload")
    if want.get(UNIT) is not None:
        _systemctl("enable", UNIT)
    for timer in (TIMER, ACCEPT_TIMER):
        if want.get(timer) is not None:
            _systemctl("enable", "--now", timer)  # 時計は今から刻む。常駐の単位は、常駐が別に起こされるので起こさない


def restore(got: dict) -> list[str]:
    """記録どおりの単位を書き戻す（再起動で /etc を忘れる機械のため）。中身は記録のまま、何も足さない。"""
    lost = drift(got)
    if lost:
        now = {name: (unit_dir() / name).read_text(encoding="utf-8") if (unit_dir() / name).exists() else None for name in got["units"]}
        _write(got["units"], now)
    return lost


def boot(zeyin: str, execute: bool = False, remove: bool = False) -> dict:
    """起動時の単位（常駐を確かめる単位と、見張りの単位・時計）を書く（remove なら外す）。前の単位は記録に残す。"""
    from datetime import datetime
    from ..engine.paths import home
    wanted = units(zeyin)
    want = {name: None if remove else wanted.get(name) for name in (UNIT, WATCH, TIMER, ACCEPT, ACCEPT_TIMER)}
    now = {name: (unit_dir() / name).read_text(encoding="utf-8") if (unit_dir() / name).exists() else None for name in want}
    path, text = unit_dir() / UNIT, None if remove else _combined(want)
    rows = [{"unit": name, "path": str(unit_dir() / name), "change": "same" if now[name] == want[name] else "remove" if want[name] is None else "write"}
            for name in want if want[name] is not None or now[name] is not None]
    forgets = None if remove else forgets_on_reboot()
    if all(r["change"] == "same" for r in rows):
        if execute and not remove and saved() is None:
            _save(want)  # 0.25 までに書いた単位にも、戻すための記録を付ける
        return {"did": "nothing", "path": str(path), "text": text, "units": rows, "forgets": forgets}
    if not execute:
        return {"did": "preview", "path": str(path), "text": text, "before": now[UNIT], "would": "remove" if remove else "write", "units": rows, "forgets": forgets}
    old = {name: body for name, body in now.items() if body is not None and body != want[name]}
    if old:
        keep = home() / "state" / "env" / datetime.now().strftime("%Y%m%d-%H%M%S-boot")
        keep.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name, body in old.items():
            (keep / name).write_text(body, encoding="utf-8")
    if remove:
        for name in (ACCEPT_TIMER, TIMER, UNIT):
            if now[name] is not None:
                _systemctl("disable", name)
        for name in want:
            (unit_dir() / name).unlink(missing_ok=True)
        _systemctl("daemon-reload")
        _save(None)
        return {"did": "removed", "path": str(path), "text": None, "units": rows}
    _write(want, now)
    _save(want)
    return {"did": "written", "path": str(path), "text": text, "units": rows, "forgets": forgets}
