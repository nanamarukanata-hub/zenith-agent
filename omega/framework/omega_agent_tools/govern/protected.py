"""守る対象に触れる依頼を、起動前に断る。別名と symlink を実体に直してから比べる。"""
from __future__ import annotations

import os
import re
from pathlib import Path

from ..engine.paths import home, load


def entries() -> list[dict]:
    """配布物の既定に、この機械だけの一覧（ZEYIN_HOME/protected.yaml。公開しない）を重ねる。
    同じ id は手元が勝つ。手元に1件でもあれば、既定の仮置き（placeholder）は外れる。"""
    import yaml
    local = home() / "protected.yaml"
    mine = (yaml.safe_load(local.read_text(encoding="utf-8")) or {}).get("protected", []) if local.exists() else []
    names = {p["id"] for p in mine}
    return mine + [p for p in load("governance/protected.yaml")["protected"] if p["id"] not in names and not (mine and p.get("placeholder"))]


def ready() -> bool:
    return all(p.get("match") for p in entries())


def _paths(match) -> list[str]:
    return [os.path.realpath(os.path.expanduser(p)) for p in match.get("paths", [])]


def hits(paths=(), text: str = "", items=None) -> list[str]:
    """触れている対象の名前。paths は実体に直して比べ、text は名前の形で探す。"""
    found = []
    real = [os.path.realpath(os.path.expanduser(str(p))) for p in paths]
    for item in entries() if items is None else items:
        match = item.get("match") or {}
        folders = _paths(match)
        if any(r == f or r.startswith(f + "/") or f.startswith(r + "/") for r in real for f in folders):
            found.append(item["name"])
        elif text and (any(p in text for p in match.get("paths", [])) or
                       any(re.search(p, text, re.I) for p in match.get("patterns", []))):
            found.append(item["name"])
    return found
