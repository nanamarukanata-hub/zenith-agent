"""退避だけから戻せるかの訓練（A-25）。

最新の退避から、決めた置き場（backup.yaml の drill.paths）を使い捨ての場所へ戻し、いまの実物と
ファイルの中身・権限・リンクの行き先まで照合する。台帳も最新の退避から戻して整合と鎖を確かめる。
実物は読むだけで変えない。結果は ZEYIN_HOME/state/drills/ に残し、台帳の鎖に番号を書く。

設定（backup.yaml）:
  drill:
    paths: [照合する置き場, ...]
    excludes: 除外の一覧のファイル（1行1パス。退避のときと同じ物）
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from ..engine.paths import home
from . import backup

# OS が用意する置き場。リンクの行き先がここなら、退避に含めなくてよい
SYSTEM = ("/usr/", "/bin/", "/sbin/", "/lib/", "/lib64/", "/etc/", "/opt/", "/proc/", "/dev/", "/nix/")


class DrillError(RuntimeError):
    pass


def folder() -> Path:
    return home() / "state" / "drills"


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def manifest(top: str, prefix: str = "", skip: frozenset = frozenset()) -> dict[str, tuple]:
    """top の下の {元のパス: (種類, 権限, 中身かリンク先)}。prefix は戻し先。除外した物は入れない。"""
    out = {}

    def add(path: str):
        real = prefix + path
        try:
            mode = os.lstat(real).st_mode & 0o7777
            if os.path.islink(real):
                out[path] = ("L", mode, os.readlink(real))
            elif os.path.isdir(real):
                out[path] = ("D", mode, "-")
            elif os.path.isfile(real):
                out[path] = ("F", mode, _digest(Path(real)))
        except FileNotFoundError:
            pass  # 調べている間に消えた物は、戻し先との差として残る

    if top in skip or not os.path.lexists(prefix + top):
        return out
    add(top)
    if os.path.islink(prefix + top) or not os.path.isdir(prefix + top):
        return out

    def fail(error):
        if not isinstance(error, FileNotFoundError):
            raise error
    for here, dirs, names in os.walk(prefix + top, onerror=fail):
        base = here[len(prefix):]
        dirs[:] = [d for d in dirs if f"{base}/{d}" not in skip]
        for name in dirs + names:
            if f"{base}/{name}" not in skip:
                add(f"{base}/{name}")
    return out


def _under(path: str, tops) -> bool:
    return any(path == t or path.startswith(t.rstrip("/") + "/") for t in tops)


def link_targets(rows: dict[str, tuple], inside) -> list[str]:
    """照合する置き場の外を指すリンクの、行き先（OS の置き場を除く）。"""
    found = set()
    for path, (kind, _, target) in rows.items():
        if kind != "L":
            continue
        where = os.path.normpath(os.path.join(os.path.dirname(path), target))
        if os.path.lexists(where) and not _under(where, inside) and not where.startswith(SYSTEM):
            found.add(where)
    return sorted(found)


def settings() -> dict:
    cfg = backup.config()
    got = cfg.get("drill") or {}
    paths = [os.path.expanduser(str(p)).rstrip("/") for p in got.get("paths") or []]
    if not paths:
        raise DrillError("backup.yaml の drill.paths が無い（照合する置き場を書く）")
    skip = set()
    if got.get("excludes"):
        skip = {l.strip() for l in Path(os.path.expanduser(got["excludes"])).read_text(encoding="utf-8").splitlines() if l.strip()}
    return {"backup": cfg, "paths": paths, "skip": frozenset(skip)}


def _snapshot(cfg: dict, paths: list[str]) -> dict:
    """照合する置き場を全部含む、いちばん新しい退避。"""
    rows = json.loads(backup._restic(cfg, "snapshots", "--json") or "[]")
    hits = [r for r in rows if all(_under(p, r.get("paths") or []) for p in paths)]
    if not hits:
        raise DrillError("照合する置き場を全部含む退避が無い")
    return max(hits, key=lambda r: r["time"])


def compare(live: dict, restored: dict) -> dict:
    return {"missing": sorted(p for p, row in live.items() if restored.get(p) != row),
            "extra": sorted(p for p in restored if p not in live)}


def plan() -> dict:
    s = settings()
    snap = _snapshot(s["backup"], s["paths"])
    return {"snapshot": snap["id"][:8], "taken_at": snap["time"], "paths": s["paths"], "excluded": len(s["skip"])}


def run(ledger, principal: str = "unknown") -> dict:
    s = settings()
    cfg, paths, skip = s["backup"], s["paths"], s["skip"]
    snap = _snapshot(cfg, paths)
    live = {}
    for top in paths:
        if not os.path.lexists(top):
            raise DrillError(f"照合する置き場が無い: {top}")
        live.update(manifest(top, skip=skip))
    # リンクの行き先も、退避に入っていれば一緒に戻して照合する（入っていなければ、戻せないと出す）
    targets = link_targets(live, paths)
    backed = [t for t in targets if _under(t, snap.get("paths") or []) and not _under(t, skip)]
    unbacked = [t for t in targets if t not in backed]
    for top in backed:
        live.update(manifest(top, skip=skip))
    work = Path(os.path.expanduser(cfg.get("repo", ""))).resolve().parent
    with tempfile.TemporaryDirectory(prefix="zeyin-drill-", dir=work if work.is_dir() else None) as tmp:
        target = str(Path(tmp) / "files")
        includes = [x for top in paths + backed for x in ("--include", top)]
        # 照合は中身・権限・リンクまで。user.* の拡張属性は戻さない（機械の基盤が付ける印は、消せず戻せないことがある）
        backup._restic(cfg, "restore", snap["id"], "--target", target, "--exclude-xattr", "user.*", *includes)
        restored, leaked = {}, []
        for top in paths + backed:
            restored.update(manifest(top, prefix=target))
        for path in sorted(skip):
            if _under(path, paths + backed) and os.path.lexists(target + path):
                leaked.append(path)
        diff = compare(live, restored)
        try:
            got = backup.restore(Path(tmp) / "ledger", "latest")
            proof = got.get("ledger") or {}
            ledger_ok = bool(got.get("ok") and proof.get("integrity") and proof.get("chain"))
            book = {"ok": ledger_ok, "events": proof.get("events"), "integrity": proof.get("integrity"), "chain": proof.get("chain")}
        except backup.BackupError as e:
            book = {"ok": False, "error": str(e)[:300]}
    files = sum(1 for row in live.values() if row[0] == "F")
    ok = bool(files and not diff["missing"] and not diff["extra"] and not leaked and not unbacked and book["ok"])
    now = datetime.now(timezone.utc)
    record = {"schema": "zeyin/drill@1", "at": now.isoformat(timespec="seconds"), "stamp": now.strftime("%Y%m%dT%H%M%S%fZ"),
              "snapshot": snap["id"][:8], "taken_at": snap["time"], "paths": paths, "followed_links": len(backed),
              "files": files, "entries": len(live), "missing": len(diff["missing"]), "extra": len(diff["extra"]),
              "examples": (diff["missing"] + diff["extra"])[:20], "excluded_present": leaked[:20],
              "unbacked_links": unbacked[:20], "ledger": book, "principal": principal, "ok": ok}
    folder().mkdir(parents=True, exist_ok=True, mode=0o700)
    body = json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True)
    path = folder() / f"{record['stamp']}.json"
    path.write_text(body + "\n", encoding="utf-8")
    os.chmod(path, 0o600)
    with ledger.tx():
        ledger.event("restore.drilled", ref=("drill", record["stamp"], hashlib.sha256((body + "\n").encode()).hexdigest()),
                     outcome="pass" if ok else "fail", principal=principal)
    return record


def latest(ledger) -> tuple[dict | None, str]:
    """いちばん新しい訓練の記録。台帳の番号と合わない記録は採らない。"""
    files = sorted(folder().glob("*.json"))
    if not files:
        return None, "訓練の記録が無い（zeyin backup drill --execute）"
    path = files[-1]
    data = path.read_bytes()
    events = [e for e in ledger.events() if e["type"] == "restore.drilled" and e["object"]["ref"] == path.stem]
    if not events or events[-1]["object"]["sha256"] != hashlib.sha256(data).hexdigest():
        return None, "最新の訓練の記録が、台帳の番号と合わない"
    return json.loads(data), ""
