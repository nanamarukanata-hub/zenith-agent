"""独立したコピーでの作業（C-07）。元のリポジトリは、始める前の状態を記録して、終わってから比べる。"""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path


class GitError(RuntimeError):
    """標準エラーの理由を捨てない。"""


def git(cwd, *args, ok=(0,), binary=False, env=None):
    base = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    done = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd, capture_output=True,
                          timeout=300, env={**base, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", **(env or {})})
    if done.returncode not in ok:
        raise GitError(f"git {args[0]}: " + (done.stderr.decode('utf-8', 'replace').strip() or f"終了コード {done.returncode}"))
    return done.stdout if binary else done.stdout.decode("utf-8", "surrogateescape").rstrip("\n")


def _hash(path: Path) -> str | None:
    if path.is_symlink():
        return hashlib.sha256(b"link:" + os.readlink(path).encode()).hexdigest()
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def dirty(repo: Path) -> dict[str, str | None]:
    """HEAD と違うファイル（未追跡を含む）と、その中身のハッシュ。"""
    raw = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", binary=True).split(b"\0")
    names = [r[3:].decode("utf-8", "surrogateescape") for r in raw if r]
    return {n: _hash(repo / n) for n in sorted(names)}


def state(repo: Path) -> dict:
    """HEAD・枝とタグ・索引・作業ツリー。未保存の変更も、そのままの形で控える。"""
    head = git(repo, "rev-parse", "--verify", "-q", "HEAD", ok=(0, 1))
    refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
    index = git(repo, "ls-files", "--stage", "-z", binary=True)
    return {"head": head, "branch": git(repo, "symbolic-ref", "-q", "HEAD", ok=(0, 1)),
            "refs": hashlib.sha256(refs.encode()).hexdigest(), "index": hashlib.sha256(index).hexdigest(), "tree": dirty(repo)}


def compare(before: dict, after: dict) -> list[str]:
    names = {"head": "HEAD", "branch": "いまの枝", "refs": "枝かタグ", "index": "索引"}
    out = [f"{label}が変わった" for key, label in names.items() if before[key] != after[key]]
    for name in sorted(before["tree"].keys() | after["tree"].keys()):
        if before["tree"].get(name, "-") != after["tree"].get(name, "-"):
            out.append(f"作業ツリーが変わった: {name}")
    return out


def copy(repo: Path, to: Path, base: str | None = None, carry_dirty=False) -> str:
    """独立コピーを作り、origin を外す。戻り値は基準のコミット。"""
    git(repo.parent, "clone", "-q", "--no-hardlinks", "--no-tags", str(repo), str(to))
    git(to, "remote", "remove", "origin")
    head = git(to, "rev-parse", "--verify", base or git(repo, "rev-parse", "HEAD"))
    git(to, "switch", "-q", "--detach", head)
    if carry_dirty:
        patch = git(repo, "diff", "--binary", "HEAD", binary=True)
        if patch:
            subprocess.run(["git", "apply", "--binary", "-"], cwd=to, input=patch, check=True, capture_output=True, timeout=120)
    return head


def changes(work: Path, base: str) -> list[dict]:
    """基準からの差。席がコミットしていても拾えるよう、作業ツリーと基準を直接比べる。"""
    git(work, "add", "-A", "--intent-to-add")
    raw = git(work, "diff", "--name-only", "--no-renames", "-z", base, binary=True).split(b"\0")
    out = []
    for name in sorted({r.decode("utf-8", "surrogateescape") for r in raw if r}):
        old = subprocess.run(["git", "cat-file", "blob", f"{base}:{name}"], cwd=work, capture_output=True, timeout=60)
        out.append({"path": name, "before": hashlib.sha256(old.stdout).hexdigest() if old.returncode == 0 else None, "after": _hash(work / name)})
    return out


def patch(work: Path, base: str) -> bytes:
    git(work, "add", "-A", "--intent-to-add")
    return git(work, "diff", "--binary", "--no-renames", base, binary=True)


GOVERNED = ("governance/", "contracts/", "catalog/", "seats/", ".github/", ".git/", ".claude/")


def scope_problems(changed: list[dict], writable: list[str]) -> list[str]:
    """許した範囲の外と、合否を決めるファイルへの変更。"""
    out = []
    for row in changed:
        path = row["path"]
        parts = Path(path).parts
        if ".." in parts or Path(path).is_absolute():
            out.append(f"範囲の外: {path}")
        elif path.startswith(GOVERNED) or "/omega_agent_tools/data/" in "/" + path:
            out.append(f"合否を決めるファイル: {path}")
        elif any(p.startswith(".env") or p == ".ssh" or p.endswith((".pem", ".key")) for p in parts):
            out.append(f"秘密の置き場: {path}")
        elif "." not in writable and not any(path == w.rstrip("/") or path.startswith(w.rstrip("/") + "/") for w in writable):
            out.append(f"範囲の外: {path}")
    return out
