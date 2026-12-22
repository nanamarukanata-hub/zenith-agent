"""版。宣言は1か所（pyproject.toml）。ほかは全部、そこと照合する。"""
from __future__ import annotations

import hashlib
import importlib.metadata
import os
import re
import subprocess
from pathlib import Path

from ..engine.paths import suit_root

NAME = "omega-agent-tools"
LAUNCHERS = ("zeyin",)


def project() -> Path | None:
    """リポジトリの中で動いているときの、pyproject のあるフォルダ。導入済みの形なら None。"""
    for folder in Path(__file__).resolve().parents[2:5]:
        if (folder / "pyproject.toml").is_file():
            return folder
    return None


def declared() -> str | None:
    root = project()
    m = re.search(r'^version\s*=\s*"([^"]+)"', (root / "pyproject.toml").read_text(encoding="utf-8"), re.M) if root else None
    return m[1] if m else None


def installed() -> str | None:
    try:
        return importlib.metadata.version(NAME)
    except importlib.metadata.PackageNotFoundError:
        return None


def current() -> str:
    return declared() or installed() or "unknown"


def code_sha256() -> str:
    """動いているコードと定義の、名前と中身。どこに入れても同じ値になる。"""
    h, base = hashlib.sha256(), Path(__file__).resolve().parents[1]
    for root, name in ((base, "code"), (suit_root(), "suit")):
        folders = [root] if name == "code" else [root / d for d in ("contracts", "governance", "catalog", "equipment", "seats", "harness") if (root / d).is_dir()]
        for path in sorted(p for f in folders for p in f.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"):
            rel = path.relative_to(root)
            if name == "code" and rel.parts[0] == "data":
                continue
            h.update(f"{name}/{rel}\0".encode() + hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def _git(root, *args):
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def verify(launchers=LAUNCHERS) -> dict:
    root, rows = project(), []

    def row(what, value, ok, why=""):
        rows.append({"what": what, "value": value, "state": "ok" if ok else "unknown" if ok is None else "differs", "why": why})
    want = declared() or installed()
    row("宣言", want, want is not None)
    if root:
        log = (root / "CHANGELOG.md").read_text(encoding="utf-8") if (root / "CHANGELOG.md").is_file() else ""
        top = re.search(r"^## \[?v?(\d+\.\d+\.\d+)", log, re.M)
        row("CHANGELOG", top[1] if top else None, bool(top) and top[1] == want)
        repo = _git(root, "rev-parse", "--show-toplevel")
        if repo:
            row("コミット", _git(root, "rev-parse", "--short=12", "HEAD"), not _git(root, "status", "--porcelain"), "コミットしていない変更がある" if _git(root, "status", "--porcelain") else "")
            tags = (_git(root, "tag", "--points-at", "HEAD") or "").split()
            row("タグ", ", ".join(tags) or None, any(want and t.endswith(want) for t in tags) or None, "" if tags else "この版のタグは、まだ打っていない")
    row("導入済み", installed(), installed() == want if installed() else None, "" if installed() else "導入していない（リポジトリから直接動いている）")
    row("コードと定義のハッシュ", code_sha256()[:16], True)
    here = Path(__file__).resolve().parents[1]
    bin_dir = Path(os.environ.get("ZEYIN_BIN") or Path.home() / ".local/bin")
    for name in launchers:
        path = bin_dir / name
        if not path.exists():
            row(f"起動子 {name}", None, None, "無い")
            continue
        real = Path(os.path.realpath(path))
        text = real.read_bytes()[:2000].decode("utf-8", "replace")
        python = re.match(r"#!(\S+)", text)
        near = str(real.parent.parent) if python else ""
        ok = "omega_agent_tools" in text and str(here).startswith(near) if near else False
        row(f"起動子 {name}", str(real).replace(str(Path.home()), "~"), ok, "" if ok else "いま動いているものとは別の場所を指している")
    return {"version": want, "rows": rows, "ok": all(r["state"] != "differs" for r in rows)}
