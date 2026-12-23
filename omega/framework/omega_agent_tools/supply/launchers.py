"""起動子の切替。表のとおりに全部まとめて替え、1つでも違えば全部戻す。"""
from __future__ import annotations

import json
import os
import subprocess
import uuid
from datetime import datetime
from pathlib import Path

import yaml

from ..engine.paths import home
from . import env


def table() -> dict[str, str]:
    """ZEYIN_HOME/launchers.yaml: {起動子の名前: 行き先の絶対パス}"""
    path = home() / "launchers.yaml"
    if not path.exists():
        raise env.EnvError("ZEYIN_HOME/launchers.yaml が無い")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not data:
        raise env.EnvError("起動子の表が空か、形式が違う")
    out = {k: os.path.expanduser(str(v)) for k, v in data.items()}
    for name, to in out.items():
        if (not isinstance(name, str) or not name or name in (".", "..") or "/" in name
                or not os.path.isabs(to) or not Path(to).is_file() or not os.access(to, os.X_OK)):
            raise env.EnvError(f"行き先が正しくない: {name}")
    return out


def _now(path: Path):
    return f"link:{os.readlink(path)}" if path.is_symlink() else f"file:{env.sha256(path)}" if path.exists() else None


def plan() -> dict:
    from ..govern import audit
    rows = [{"name": n, "from": _now(env.bin_dir() / n), "to": to, "change": _now(env.bin_dir() / n) != f"link:{to}"} for n, to in table().items()]
    for row in rows:
        row["target_sha256"] = env.sha256(Path(row["to"]))
    body = {"schema": "zeyin.launchers", "bin": str(env.bin_dir().resolve()), "rows": rows}
    return {**body, "plan_digest": audit.digest(body)}


def _answers(name) -> str | None:
    """切替後に、通信もモデルも使わない命令で起動を確かめる。"""
    try:
        done = subprocess.run([str(env.bin_dir() / name), "--help"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, env={**env._clean_env(), **{k: v for k, v in os.environ.items() if k.startswith("ZEYIN_")}})
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"{name}: 起動しない（{type(e).__name__}）"
    return None if done.returncode == 0 and (done.stdout or done.stderr).strip() else f"{name}: 起動しない（終了コード {done.returncode}）"


def switch(expect: str, running: list[str]) -> dict:
    planned = plan()
    if planned["plan_digest"] != expect:
        raise env.EnvError("予行のあとで起動子が変わった。予行からやり直す")
    if running:
        raise env.EnvError(f"動いている run がある: {', '.join(running)}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    folder = env.journal(stamp)
    folder.mkdir(parents=True, mode=0o700)
    log = {"kind": "launchers", "id": stamp, "plan_digest": expect, "swaps": [], "done": [], "failed": None}
    try:
        for r in planned["rows"]:
            if r["change"]:
                log["swaps"].append(env._swap(env.bin_dir() / r["name"], Path(r["to"]), folder / "before"))
                (folder / "journal.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
        problems = [p for r in planned["rows"] if (p := _answers(r["name"]))]
    except OSError as e:
        problems = [f"切替の途中で失敗: {e}"]
    if problems:
        log["failed"] = {"id": "launchers", "why": "／".join(problems)}
    (folder / "journal.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    if problems:
        return {**log, "rolled_back": env.rollback(stamp)}
    return log
