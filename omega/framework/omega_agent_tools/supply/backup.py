"""退避。ledger.db は動いているファイルを写さず、整合の取れた写しを作ってから Restic に渡す。設定は ZEYIN_HOME/backup.yaml。"""
from __future__ import annotations

import json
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


MOVING = ("planned", "waiting", "running", "judging")


def seal(db: Path, snapshot: str) -> dict:
    """戻した台帳を、今の世代として始め直す（S-15）。

    退避は過去の写しなので、そのあとで使った回数や取り消しを知らない。そのまま使うと、使い切った承認や取り消した承認が生き返る。
    そこで、退避の時点で生きていた承認は全部取り消し（今の本人が出し直す）、動いていた run は世代を進めて止める（古い世代の結果は採らない。
    続けるなら今の許可で run resume）。結果の分からない外部の変更は、そのまま残す（送り直さず照会する規則は変わらない）。
    """
    from datetime import datetime
    copy = Ledger(db)
    try:
        live = sorted(a["id"] for a in copy.approvals())
        for aid in live:
            copy.revoke(aid, principal="engine")
        moving = [r["id"] for r in copy.all(f"SELECT id FROM runs WHERE state IN ({','.join('?' * len(MOVING))}) ORDER BY rowid", MOVING)]
        for rid in moving:
            with copy.tx():
                copy.bump(rid)
            copy.move_run(rid, "stopped", exit_code=13, principal="engine")
        note = {"snapshot": snapshot, "at": datetime.now().astimezone().isoformat(timespec="seconds"), "revoked": live, "stopped": moving}
        with copy.tx():
            copy.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", ("restored", json.dumps(note, ensure_ascii=False)))
        return note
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


def _members(tar, prefix: str):
    """退避の中の ZEYIN_HOME の下だけを、相対の道筋にして返す。外へ出る道筋とリンクの先は採らない。"""
    for m in tar.getmembers():
        name = m.name.lstrip("/")
        if name != prefix and not name.startswith(prefix + "/"):
            continue
        rel = name[len(prefix):].lstrip("/")
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            continue
        if (m.issym() or m.islnk()) and (os.path.isabs(m.linkname) or ".." in Path(m.linkname).parts):
            continue
        if not (m.isfile() or m.isdir() or m.issym()):
            continue
        m.name = rel
        if m.issym():
            m.mode = 0o777
        yield m


def _source(cfg, snapshot: str) -> str:
    """退避した時の ZEYIN_HOME の場所。別の機械（別のユーザー名）では今の ZEYIN_HOME と違うので、退避の記録から読む。"""
    snaps = json.loads(_restic(cfg, "snapshots", "--json", "--tag", "zeyin") or "[]")
    if snapshot == "latest":
        pick = max(snaps, key=lambda x: x.get("time", ""), default=None)
    else:
        pick = next((x for x in snaps if x.get("id", "").startswith(snapshot) or x.get("short_id") == snapshot), None)
    if not pick or not pick.get("paths"):
        raise BackupError(f"退避 {snapshot} が見つからない（印 zeyin の退避 {len(snaps)} 件）")
    return pick["paths"][0]


def restore(to: Path, snapshot: str = "latest", repo: str | None = None, password_file: str | None = None) -> dict:
    """最新（か指定）の退避から、ZEYIN_HOME を新しいフォルダへ戻す。今の ZEYIN_HOME にも既存のフォルダにも書かない。

    戻したあと、台帳の写し（backup-staging/ledger.db）を ledger.db に置き、整合と監査の鎖を確かめる。
    次に ZEYIN_HOME をそこへ向けて zeyin env rebuild を流せば、目録と保管庫から道具まで作り直せる。
    まっさらな機械では backup.yaml がまだ無いので、repo と password_file を引数で渡す。
    """
    import tarfile
    if bool(repo) != bool(password_file):
        raise BackupError("repo と password_file は2つ一緒に渡す")
    cfg, to = ({"repo": repo, "password_file": password_file} if repo else config()), Path(to).expanduser().absolute()
    if to.exists() and any(to.iterdir()):
        raise BackupError(f"戻し先が空ではない。上書きはしない: {to}")
    if to == home() or home() in to.parents:
        raise BackupError("今の ZEYIN_HOME の中へは戻さない")
    to.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="zeyin-restore-", dir=to.parent) as tmp:
        archive = Path(tmp) / "home.tar"
        source = _source(cfg, snapshot)
        _restic(cfg, "dump", "--tag", "zeyin", "--archive", "tar", "--target", str(archive), snapshot, source)
        prefix = source.lstrip("/")
        with tarfile.open(archive) as tar:
            members = list(_members(tar, prefix))
            kw = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
            tar.extractall(to, members=members, **kw)
    staged = to / "backup-staging" / "ledger.db"
    proof = None
    sealed = None
    if staged.is_file():
        os.replace(staged, to / "ledger.db")
        shutil.rmtree(to / "backup-staging", ignore_errors=True)
        proof = _prove(to / "ledger.db")
        if proof["integrity"] and proof["chain"]:  # 退避の鎖を確かめてから、今の世代として始め直す。その書き込みも鎖に通るかを確かめ直す
            sealed = seal(to / "ledger.db", snapshot)
            proof = {**_prove(to / "ledger.db"), "before_seal": proof["events"]}
    files = sum(1 for p in to.rglob("*") if p.is_file())
    ok = bool(proof and proof["integrity"] and proof["chain"])
    return {"ok": ok, "to": str(to), "snapshot": snapshot, "source": source, "files": files, "ledger": proof, "sealed": sealed,
            "next": f"ZEYIN_HOME={to} zeyin env rebuild", "note": "" if proof else "退避に台帳の写しが無い"}
