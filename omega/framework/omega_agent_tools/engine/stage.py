"""段（子プロセス）を1回動かし、終わり方を必ず stage-result の形で残す。Linux 用・標準ライブラリのみ。

守ること:
  1. 失敗には、分類・理由・証拠の場所・次の一手が必ず付く
  2. 止めたら孫も残らない。残っていないと確かめられなければ STOP_UNCONFIRMED と書く
  3. 伏せ字前の出力はファイルに書かない（メモリの中だけで扱う）
  4. 子は渡した場所で動く。PWD をそろえ、実際の作業場所を /proc で確かめる
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from ..govern.redact import mask
from .stop import UNWATCHED, namespace

FALLBACK = "生の末尾を見て、分類規則を1件足す"
_ENTER = 'echo $$ > "$1/cgroup.procs" && shift && exec "$@"'


class Cgroup:
    """cgroup v2 の子グループ。離れた孫も数えられ、一度に止められる。使えなければ path は None。"""

    def __init__(self, name: str, enabled: bool = True):
        self.path, self.why, own = None, "" if enabled else "使わない設定", None
        if not enabled:
            return
        try:
            own = next(l[3:] for l in Path("/proc/self/cgroup").read_text().splitlines() if l.startswith("0::"))
            # Concurrent probes can have identical logical stage IDs. Each launch owns one group.
            path = Path("/sys/fs/cgroup" + own.rstrip("/")) / (namespace(name.split("/", 1)[0]) + uuid.uuid4().hex)
            path.mkdir()
            if (path / "cgroup.kill").exists():
                self.path = path
            else:
                path.rmdir()
                self.why = "cgroup.kill が無い（Linux 5.14 より前）"
        except StopIteration:
            self.why = "cgroup v2 に属していない"
        except OSError as e:
            self.why = f"{own or '/proc/self/cgroup'} の下に子グループを作れない: {e.strerror or type(e).__name__}"

    def pids(self) -> list[int]:
        found = []
        for folder in [self.path, *self.path.rglob("*")]:
            if folder.is_dir():
                with contextlib.suppress(OSError):
                    found += [int(x) for x in (folder / "cgroup.procs").read_text().split()]
        return found

    def kill(self) -> None:
        with contextlib.suppress(OSError):
            (self.path / "cgroup.kill").write_text("1")

    def close(self) -> None:
        if self.path:
            for folder in sorted((p for p in self.path.rglob("*") if p.is_dir()), reverse=True):
                with contextlib.suppress(OSError):
                    folder.rmdir()
            with contextlib.suppress(OSError):
                self.path.rmdir()


def cgroup_ready() -> bool:
    """段を起こすときと同じやり方で、子グループを作って消せるか。"""
    probe = Cgroup(f"probe-{os.getpid()}")
    ready = probe.path is not None
    probe.close()
    return ready


def _scan(marker: bytes, group: int) -> list[int]:
    """cgroup が無いときの代わり。同じプロセスグループか、目印の環境変数を持つもの。見落としうる。"""
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            state, _, pgrp = Path("/proc", name, "stat").read_text().rsplit(")", 1)[1].split()[:3]
            if state != "Z" and (int(pgrp) == group or marker in Path("/proc", name, "environ").read_bytes().split(b"\0")):
                found.append(int(name))
        except OSError:
            continue
    return found


def _sweep(group: Cgroup, marker: bytes, pgid: int, grace_s: float) -> bool:
    """SIGTERM を1回、猶予のあと強制終了。残りが 0 なら True。"""
    left = (lambda: group.pids()) if group.path else (lambda: _scan(marker, pgid))
    for sig, wait_s in ((signal.SIGTERM, grace_s), (signal.SIGKILL, 3.0)):
        until, told = time.monotonic() + wait_s, set()
        if sig == signal.SIGKILL and group.path:
            group.kill()
        while pids := left():
            for pid in set(pids) - told:
                told.add(pid)
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, sig)
            if time.monotonic() >= until:
                break
            time.sleep(0.05)
        else:
            return True
    return not left()


class _Pump(threading.Thread):
    """上限を超えても読み続ける。読むのをやめると、子が書き込みで固まるため。"""

    def __init__(self, stream, cap):
        super().__init__(daemon=True)
        self.stream, self.cap, self.total, self.kept = stream, cap, 0, bytearray()
        self.start()

    def run(self):
        with self.stream, contextlib.suppress(ValueError, OSError):
            while chunk := self.stream.read1(65536):
                self.kept += chunk[: max(0, self.cap - self.total)]
                self.total += len(chunk)


def _feed(stream, data: bytes) -> None:
    with contextlib.suppress(BrokenPipeError, ValueError):
        try:
            stream.write(data)
        finally:
            stream.close()


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def classify(rules, err: str, out: str):
    """上から順に規則を当てる。当たらなければ最後の行を、原因と決めつけずに見せる。色の制御文字は外して読む。"""
    err, out = ANSI.sub("", err), ANSI.sub("", out)
    for rule in rules:
        for name, text in (("stderr.log", err), ("stdout.log", out)):
            for n, line in enumerate(text.splitlines(), 1):
                if re.search(rule["pattern"], line, re.I):
                    return rule["class"], line.strip(), f"{name}#L{n}"
    for name, text in (("stderr.log", err), ("stdout.log", out)):
        lines = text.splitlines()
        for n in range(len(lines), 0, -1):
            if lines[n - 1].strip():
                return "UNKNOWN", lines[n - 1].strip(), f"{name}#L{n}"
    return "UNKNOWN", "", "stderr.log"


def failure(name: str, reason: str, evidence: str, next_actions=None) -> dict:
    return {"class": name, "reason": (reason or "理由の記録なし")[:300], "evidence": evidence,
            "next_action": (next_actions or {}).get(name, FALLBACK)}


def write_json(path: Path, value) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def run_stage(argv, *, stage_dir, cwd, ids: dict, actor: dict, env: dict, packet: bytes = b"", wall_s=600.0,
              grace_s=5.0, cap=16 * 1024 * 1024, stop_files=(), rules=(), secrets=(), next_actions=None,
              host_records=None, use_cgroup=True, check_cwd=True, on_launch=None) -> dict:
    """ids: run_id・stage_id・role・attempt。env は許可済みの変数だけを渡す（親の環境は継がない）。"""
    stage_dir, cwd = Path(stage_dir), Path(cwd).resolve()
    stage_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    tag = f"{ids['run_id']}/{ids['stage_id']}/{ids['attempt']}/{uuid.uuid4().hex}"
    started, t0 = datetime.now().astimezone(), time.monotonic()
    launched, code, sig, cleared, by, forced, spawn_error, seen_cwd = False, None, None, True, None, None, "", None
    env = {**env, "PWD": str(cwd), "ZEYIN_STAGE": tag}
    pumps = {}

    binary = shutil.which(argv[0], path=env.get("PATH"))
    if not binary or not cwd.is_dir():
        spawn_error = f"{argv[0]}: 実行ファイルが無いか、実行できない" if not binary else f"作業場所が無い: {cwd.name}"
    group = Cgroup(tag, use_cgroup and not spawn_error)
    if not spawn_error:
        full = [binary, *argv[1:]]
        if group.path:
            full = ["/bin/sh", "-c", _ENTER, "sh", str(group.path), *full]
        try:
            proc = subprocess.Popen(full, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, start_new_session=True)
            launched = True
        except OSError as e:
            spawn_error = f"{argv[0]}: {e.strerror}"
    if launched:
        if not group.path:  # 停止側が、台帳なしでも目印で探せるように。孫が残っていないとは言えないので、消さない
            (stage_dir / UNWATCHED).write_text(f"ZEYIN_STAGE={tag}")
        if on_launch:
            on_launch(proc.pid)
        pumps = {k: _Pump(getattr(proc, k), cap) for k in ("stdout", "stderr")}
        threading.Thread(target=_feed, args=(proc.stdin, packet), daemon=True).start()
        while proc.poll() is None:
            with contextlib.suppress(OSError):
                here = os.readlink(f"/proc/{proc.pid}/cwd")
                if check_cwd and Path(here) != cwd and cwd not in Path(here).parents:
                    seen_cwd = here
            if any(Path(f).exists() for f in stop_files):
                forced = "STOPPED"
            elif time.monotonic() - t0 > wall_s:
                forced = "TIMEOUT"
            if forced:
                break
            time.sleep(0.05)
        # 停止側が先に子を止めると、旗を見る前に子が終わる。終わった後にも旗を見直す
        if not forced and any(Path(f).exists() for f in stop_files):
            forced = "STOPPED"
        cleared = _sweep(group, f"ZEYIN_STAGE={tag}".encode(), proc.pid, grace_s)
        by = "cgroup" if group.path else "scan"
        rc = proc.wait()
        code, sig = (rc, None) if rc >= 0 else (None, -rc)
        for pump in pumps.values():
            pump.join(timeout=5)
    group.close()

    text, masked, output = {}, 0, {}
    for key in ("stdout", "stderr"):
        pump = pumps.get(key)
        text[key], n = mask(bytes(pump.kept).decode("utf-8", "replace") if pump else "", secrets)
        masked += n
        (stage_dir / f"{key}.log").write_text(text[key], encoding="utf-8")
        os.chmod(stage_dir / f"{key}.log", 0o600)
        output[key] = {"path": f"{key}.log", "bytes": pump.total if pump else 0,
                       "sha256": hashlib.sha256(text[key].encode("utf-8")).hexdigest()}
    truncated = any(p.total > cap for p in pumps.values())

    found = None
    if spawn_error:
        found = ("SPAWN_FAILED", spawn_error, "stage-result")
    elif forced and not (cleared and by == "cgroup"):
        why = f"残りの子を cgroup で数えられない環境（{group.why}）" if by != "cgroup" else "強制終了のあとも子が残った"
        found = ("STOP_UNCONFIRMED", f"{'停止要求' if forced == 'STOPPED' else '時間切れ'}を受けたが、{why}", "stage-result")
    elif forced == "STOPPED":
        found = ("STOPPED", "停止要求を受けた", "stage-result")
    elif forced == "TIMEOUT":
        found = ("TIMEOUT", f"時間予算 {wall_s:g} 秒を使い切った", "stage-result")
    elif seen_cwd:
        found = ("WORKDIR_MISMATCH", f"渡した作業場所と違う場所で動いた: {mask(seen_cwd, secrets)[0]}", "stage-result")
    elif truncated:
        found = ("TRUNCATED", f"出力が上限 {cap} バイトを超えた", "stage-result")
    elif code != 0:
        name, reason, evidence = classify(rules, text["stderr"], text["stdout"])
        found = (name, reason or f"出力なし（{'シグナル ' + str(sig) if sig else '終了コード ' + str(code)}）", evidence)
    fail = failure(*found, next_actions) if found else None

    process = {"launched": launched, "exit_code": code, "signal": sig, "group_cleared": cleared}
    if by:
        process["confirmed_by"] = by
    result = {"schema": "zeyin/stage-result@1", **ids, "actor": actor,
              "status": "ok" if not fail else "stopped" if fail["class"] == "STOPPED" else "failed",
              "started_at": started.isoformat(timespec="milliseconds"),
              "ended_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
              "duration_ms": int((time.monotonic() - t0) * 1000), "process": process,
              "output": {**output, "truncated": truncated, "masked": masked},
              "failure": fail, "changes": [], "usage": {"reported": False}}
    if host_records:
        result["host_records"] = list(host_records)
    write_json(stage_dir / "result.json", result)
    return result
