"""外へ出す前の検査。秘密・私的な語・この機械の絶対パス・許諾の無い物を、1件でも見つけたら止める。値は表示しない。"""
from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from pathlib import Path

from ..engine.paths import home
from ..govern.redact import mask, secret_values

BIG = 5 * 1024 * 1024
NEVER = ("*.env", ".env*", "*.pem", "*.key", "id_*", "auth.json", "credentials*", "*.sqlite", "*.db", "*.db-wal", "*.jsonl", "restic.pass", "*.log")
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
MAIL_OK = re.compile(r"(?i)@(example\.(com|org|net)|users\.noreply\.github\.com|.*\.local|localhost)$|^(noreply|git)@")
HOME = re.compile(r"/(?:home|Users)/(?!user\b|you\b|runner\b|example\b|USER\b)[A-Za-z0-9._-]+")


def private_words() -> list[str]:
    """この機械だけの一覧。本人の名前・作品名・非公開の案件名など。公開物には入れない。"""
    path = home() / "private-words.txt"
    return [w.strip() for w in path.read_text(encoding="utf-8").splitlines() if w.strip() and not w.startswith("#")] if path.exists() else []


FIXTURE = "push-check: fixture"


def _kinds(line: str, secrets, pattern) -> list[str]:
    """1行の問題。検出器を試す偽の値の行（FIXTURE の印）は、形の検査だけを外す。
    この機械の秘密の実値と私的な語は、印があっても止める。"""
    fake = FIXTURE in line
    found = []
    if (mask(line, secrets)[1] if not fake else sum(line.count(v) for v in secrets if len(v) >= 6)):
        found.append("秘密らしい値")
    if not fake and any(not MAIL_OK.search(m) for m in MAIL.findall(line)):
        found.append("メールアドレス")
    if not fake and HOME.search(line):
        found.append("この機械の絶対パス")
    if pattern and pattern.search(line):
        found.append("私的な語")
    return found


def tracked(root: Path) -> list[Path]:
    done = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True)
    if done.returncode == 0 and done.stdout:
        return [root / n.decode("utf-8", "surrogateescape") for n in done.stdout.split(b"\0") if n]
    return [p for p in sorted(root.rglob("*")) if p.is_file() and ".git" not in p.relative_to(root).parts]


def scan(root: Path, *, only=None, words=None, need_license=True, allow=()) -> list[dict]:
    root = Path(root).resolve()
    words = private_words() if words is None else words
    pattern = re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)), re.I) if words else None
    secrets, out = secret_values(dict(os.environ)), []

    def hit(path, line, kind):
        out.append({"file": str(path.relative_to(root)), "line": line, "kind": kind})
    for path in only if only is not None else tracked(root):
        rel = str(path.relative_to(root))
        if any(fnmatch.fnmatch(rel, a) for a in allow):
            continue
        if any(fnmatch.fnmatch(path.name, n) for n in NEVER) and not path.name.endswith((".example", ".sample")):
            hit(path, 0, "置いてはいけない種類のファイル")
            continue
        if path.is_symlink():
            if not str(path.resolve()).startswith(str(root)):
                hit(path, 0, "外を指すリンク")
            continue
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if len(raw) > BIG:
            hit(path, 0, "大きすぎる")
        if pattern and pattern.search(rel):
            hit(path, 0, "名前に私的な語")
        if b"\0" in raw[:4096]:
            continue
        for n, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
            for kind in _kinds(line, secrets, pattern):
                hit(path, n, kind)
    if need_license and not any((root / n).is_file() for n in ("LICENSE", "LICENSE.md", "LICENSE.txt")):
        out.append({"file": ".", "line": 0, "kind": "許諾の文書が無い"})
    return out


def history(root: Path, base: str) -> list[dict]:
    """これから送るコミットの、差分・題・書いた人を調べる。いま消えていても、履歴に残っていれば見つける。"""
    run = lambda *a: subprocess.run(["git", *a], cwd=root, capture_output=True, check=True).stdout.decode("utf-8", "replace")
    words, secrets, out = private_words(), secret_values(dict(os.environ)), []
    pattern = re.compile("|".join(map(re.escape, words)), re.I) if words else None
    for commit in run("rev-list", f"{base}..HEAD").split():
        where, text = commit[:10], run("show", "--no-color", "--format=%an%n%ae%n%cn%n%ce%n%B", "-U0", commit)
        for line in text.splitlines():
            body = line[1:] if line[:1] == "+" else line if not line.startswith(("-", "@@", "diff ", "index ")) else ""
            for kind in _kinds(body, secrets, pattern):
                out.append({"file": f"commit {where}", "line": 0, "kind": kind})
    return [dict(t) for t in dict.fromkeys(tuple(sorted(x.items())) for x in out)]


def slug(url: str) -> str | None:
    m = re.match(r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?$", url)
    return m[1] if m else None


def destination(url: str) -> dict:
    """送り先の、本当の名前と公開範囲。転送されていれば転送先を返す。分からなければ public と同じに扱う。"""
    name = slug(url)
    if not name:
        return {"name": None, "visibility": "unknown", "why": "GitHub の送り先と読めない"}
    done = subprocess.run(["gh", "api", f"repos/{name}", "--jq", "[.full_name,.visibility] | @tsv"], capture_output=True, text=True, timeout=60)
    if done.returncode:
        return {"name": name, "visibility": "unknown", "why": "公開範囲を確かめられない"}
    full, visibility = done.stdout.strip().split("\t")
    return {"name": full, "visibility": visibility, "why": "転送先" if full != name else ""}


def push_check(root: Path, remote: str, *, expect: str | None = None, base: str | None = None) -> dict:
    """送る前の関門。公開の送り先は、本人が名指しした時（expect）だけ通す。"""
    root = Path(root).resolve()
    url = subprocess.run(["git", "remote", "get-url", "--push", remote], cwd=root, capture_output=True, text=True)
    where = destination(url.stdout.strip() if url.returncode == 0 else remote)
    problems = []
    if where["visibility"] != "private" and where["name"] != expect:
        problems.append(f"送り先が公開か、確かめられない: {where['name'] or remote}")
    findings = scan(root, only=changed(root, base) if base else None)
    if base:  # 変えたファイルでも、base の同じファイルに同じ行があれば、もう出ている。足した行は scan と history の両方が見る
        findings = [f for f in findings if not _out_at(root, base, f)] + history(root, base)
    return {"ok": not problems and not findings, "destination": where, "problems": problems, "findings": findings}


def _out_at(root: Path, base: str, finding: dict) -> bool:
    """見つかった行が、base の時点で同じファイルに同じ形で出ていたか。行の無い指摘（種類・名前・許諾）はいつも数える。"""
    if finding["line"] < 1 or finding["file"] == ".":
        return False
    path = root / finding["file"]
    try:
        now = path.read_bytes().decode("utf-8", "replace").splitlines()[finding["line"] - 1]
    except (OSError, IndexError):
        return False
    done = subprocess.run(["git", "show", f"{base}:{finding['file']}"], cwd=root, capture_output=True)
    if done.returncode:
        return False  # base に無いファイル
    return now in done.stdout.decode("utf-8", "replace").splitlines()


def changed(root: Path, base: str) -> list[Path]:
    """base から変わったファイル。base の時点で送り先に出ている物は、もう一度は数えない（履歴は history が見る）。"""
    done = subprocess.run(["git", "diff", "--name-only", "--no-renames", "-z", base], cwd=root, capture_output=True, check=True)
    names = {n.decode("utf-8", "surrogateescape") for n in done.stdout.split(b"\0") if n}
    return [p for p in tracked(root) if str(p.relative_to(root)) in names]
