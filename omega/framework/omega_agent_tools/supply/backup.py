"""退避。ledger.db は動いているファイルを写さず、整合の取れた写しを作ってから Restic に渡す。設定は ZEYIN_HOME/backup.yaml。"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

import yaml

from ..engine.ledger import Ledger
from ..engine.paths import home
from .env import _clean_env

SKIP = ("STOP", "tools", "dist", "backup-staging", "runs/*/work", "runs/*/read", "runs/*/review", "runs/*/adopt")


class BackupError(RuntimeError):
    pass


def config() -> dict:
    path = home() / "backup.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None
    if not data or not data.get("repo") or not data.get("password_file"):
        raise BackupError("ZEYIN_HOME/backup.yaml に repo と password_file を書く")
    return data


def _restic(cfg, *args) -> str:
    tool = shutil.which("restic") or str(Path.home() / ".local/bin/restic")
    done = subprocess.run([tool, "-r", os.path.expanduser(cfg["repo"]), "--password-file", os.path.expanduser(cfg["password_file"]), *args], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=3600, env=_clean_env())
    if done.returncode not in (0, 3):
        raise BackupError(f"restic {args[0]} 終了コード {done.returncode}: {done.stderr[-300:]}")
    return done.stdout


def _prove(db: Path) -> dict:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        con.close()
    copy = Ledger(db)
    try:
        problems = [p for p in copy.verify() if "控えが無い" not in p]
        return {"integrity": ok, "chain": not problems, "events": len(copy.events()), "problems": problems[:3]}
    finally:
        copy.close()


def run(ledger) -> dict:
    cfg, stage = config(), home() / "backup-staging"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(mode=0o700)
    ledger.checkpoint()
    ledger.snapshot(stage / "ledger.db")
    if not Path(os.path.expanduser(cfg["repo"]), "config").exists():
        _restic(cfg, "init")
    args = [x for s in SKIP if s != "backup-staging" for x in ("--exclude", str(home() / s))] + ["--exclude", str(home() / "ledger.db*")]
    _restic(cfg, "backup", str(home()), "--tag", "zeyin", *args)
    with tempfile.TemporaryDirectory(prefix="zeyin-restore-", dir=home() / "state") as tmp:
        # 中身だけを取り出す。restore は親フォルダの所有者まで付け直し、割り当て外のグループがある機械では失敗する
        _restic(cfg, "dump", "--tag", "zeyin", "--target", tmp + "/ledger.db", "latest", str(stage / "ledger.db"))
        proof = _prove(Path(tmp, "ledger.db"))
    shutil.rmtree(stage, ignore_errors=True)
    return {"ok": proof["integrity"] and proof["chain"], "restored": proof, "where": cfg["repo"], "note": "同じ機械の中の退避は、機械の故障には効かない" if not cfg.get("offsite") else ""}
