"""目録。catalog.yaml が正本で、CATALOG.md は作り直せる生成物。"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import yaml

from ..engine import contracts
from ..engine.paths import home, suit_root

COLUMNS = (("id", "番号"), ("name", "名前"), ("kind", "種類"), ("verdict", "扱い"), ("authority", "正本"), ("destination", "行き先"), ("domain", "領域"),
           ("visibility", "公開"), ("license", "許諾"))


def path() -> Path:
    mine = home() / "catalog.yaml"
    return mine if mine.exists() else suit_root() / "catalog/catalog.yaml"


def targets_path() -> Path:
    """配布先の一覧。この機械の物（ZEYIN_HOME/targets.yaml。公開しない）があれば、そちらを使う。"""
    mine = home() / "targets.yaml"
    return mine if mine.exists() else suit_root() / "catalog/targets.yaml"


def assets() -> list[dict]:
    return yaml.safe_load(path().read_text(encoding="utf-8"))["assets"]


def render(rows) -> str:
    cell = lambda v: str("未確認" if v is None else v).replace("|", "\\|").replace("\n", " ")
    out = ["# 目録", "", "`catalog.yaml` から作った。手で直さない（`zeyin catalog build`）。", "",
           "| " + " | ".join(t for _, t in COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    return "\n".join(out + ["| " + " | ".join(cell(a.get(k)) for k, _ in COLUMNS) + " |" for a in rows]) + "\n"


def target() -> Path:
    return path().with_name("CATALOG.md")


def build() -> dict:
    text = render(assets())
    changed = not target().exists() or target().read_text(encoding="utf-8") != text
    if changed:
        target().write_text(text, encoding="utf-8")
    return {"file": str(target()), "changed": changed, "assets": len(assets())}


def skill_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in folder.rglob("*") if x.is_file() and "__pycache__" not in x.parts):
        h.update(f"{p.relative_to(folder)}\0".encode() + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def skills(source: Path) -> dict:
    """スキルの写しの錠。正本のフォルダと、取り込んだ時のハッシュを比べる。"""
    now = {p.parent.name: skill_hash(p.parent) for p in sorted(source.glob("*/SKILL.md")) if not p.parent.name.startswith(".")}
    lock = home() / "skills.lock.yaml"
    held = (yaml.safe_load(lock.read_text(encoding="utf-8")) or {}).get("skills", {}) if lock.exists() else {}
    return {"source": str(source), "count": len(now), "added": sorted(set(now) - set(held)), "removed": sorted(set(held) - set(now)),
            "changed": sorted(k for k in set(now) & set(held) if now[k] != held[k]), "now": now}


def lock_skills(source: Path) -> dict:
    got = skills(source)
    (home() / "skills.lock.yaml").write_text(yaml.safe_dump({"source": str(source), "skills": got["now"]}, allow_unicode=True), encoding="utf-8")
    return {k: v for k, v in got.items() if k != "now"}


def check() -> list[str]:
    problems, seen = [], set()
    for a in assets():
        problems += [f"{a.get('id')}: {p}" for p in contracts.check("asset", a)]
        if a["id"] in seen:
            problems.append(f"{a['id']}: 番号が重なっている")
        seen.add(a["id"])
        if a["verdict"] in ("keep", "rework") and not re.search(r"\S", a.get("destination") or ""):
            problems.append(f"{a['id']}: 行き先が無い")
    if not target().exists() or target().read_text(encoding="utf-8") != render(assets()):
        problems.append("CATALOG.md が正本と違う（zeyin catalog build）")
    for t in yaml.safe_load(targets_path().read_text(encoding="utf-8"))["targets"]:
        problems += [f"{t.get('id')}: {p}" for p in contracts.check("target", t)]
    return problems


def undecided() -> list[str]:
    return [a["id"] for a in assets() if a["visibility"] == "undecided"]
