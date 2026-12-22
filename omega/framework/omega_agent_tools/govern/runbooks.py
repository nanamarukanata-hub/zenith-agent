"""手順書（governance/runbooks/）を引く。落ちた時に、どの手順書を開くかを出す（① 失敗が見える）。

7本：止まらない／認証切れ／枠切れ／監査の不一致／秘密の混入／機械の復元／配布の巻き戻し。
どれも「見分け方・最初の1手・戻し方・残す記録」の4項目を持つ。
"""
from __future__ import annotations

from pathlib import Path

from ..engine.paths import suit_root

SECTIONS = ("見分け方", "最初の1手", "戻し方", "残す記録")
# 失敗の種類（契約の語彙）から手順書へ
BY_CLASS = {"STOP_UNCONFIRMED": "stop", "RUNAWAY": "stop", "AUTH_EXPIRED": "auth", "QUOTA_EXHAUSTED": "quota", "BUDGET_EXCEEDED": "quota"}
# 命令から手順書へ（その命令が落ちた時だけ）
BY_COMMAND = {"env rebuild": "restore", "backup": "restore", "audit": "audit", "push-check": "secret", "dist": "dist", "stop": "stop"}


class RunbookError(KeyError):
    pass


def folder() -> Path:
    return suit_root() / "governance" / "runbooks"


def names() -> list[str]:
    return sorted(p.stem for p in folder().glob("*.md"))


def title(name: str) -> str:
    first = read(name).splitlines()[0]
    return first.lstrip("# ").strip()


def read(name: str) -> str:
    stem = BY_CLASS.get(name, name)
    path = folder() / f"{stem}.md"
    if stem not in names() or not path.is_file():
        raise RunbookError(f"手順書が無い: {name}（あるのは {', '.join(names())}）")
    return path.read_text(encoding="utf-8")


def problems() -> list[str]:
    """7本そろい、どれも4項目を持つか。selfcheck から呼ぶ。"""
    found = []
    for n in names():
        text = read(n)
        missing = [s for s in SECTIONS if f"## {s}" not in text]
        if missing:
            found.append(f"{n}.md に {'・'.join(missing)} が無い")
    if len(names()) < 7:
        found.append(f"手順書が {len(names())} 本（7本のはず）")
    return found


def for_failure(command: str, diagnostics: list[dict], exit_code: int) -> list[str]:
    """落ちた命令と失敗の種類から、開くべき手順書の名前を返す。合格の時は空。"""
    if exit_code == 0:
        return []
    picked = [BY_CLASS[d["class"]] for d in diagnostics if d.get("class") in BY_CLASS]
    for prefix, name in BY_COMMAND.items():
        if command == prefix or command.startswith(prefix + " "):
            picked.append(name)
    return list(dict.fromkeys(n for n in picked if n in names()))
