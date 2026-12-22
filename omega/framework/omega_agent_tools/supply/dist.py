"""配布の束。正本のスキルから、器ごとの形に変えて作る。中身の番号（bundle_id）は、同じ正本からなら必ず同じ。"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from ..engine.paths import home, limits
from ..engine.stage import write_json
from ..govern import audit
from .catalog import skill_hash
from .guard import scan

VESSELS = {"plain": lambda n: n, "claude": lambda n: n, "chatgpt": lambda n: n.replace("_", "-")}
STATES = ("一致", "不一致", "受領", "照合不能")


class DistError(ValueError):
    pass


def out_dir() -> Path:
    return home() / "dist"


def _rename(skill_md: str, name: str) -> str:
    return re.sub(r"\A(---\n(?:.*\n)*?name:\s*).*$", lambda m: m[1] + name, skill_md, count=1, flags=re.M)


def build(target: str, sources: list[Path], *, vessel="plain", rename: dict | None = None, split=False) -> dict:
    """sources は SKILL.md のあるフォルダ。秘密・私的な語が1件でもあれば作らない。"""
    if vessel not in VESSELS or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", target):
        raise DistError(f"器か配布先の名前が正しくない: {vessel} / {target}")
    temp = out_dir() / f".{target}.new"
    shutil.rmtree(temp, ignore_errors=True)
    (temp / "skills").mkdir(parents=True, mode=0o700)
    names, rows = set(), []
    for source in sorted(sources, key=lambda p: p.name):
        if not (source / "SKILL.md").is_file():
            raise DistError(f"SKILL.md が無い: {source.name}")
        name = (rename or {}).get(source.name) or VESSELS[vessel](source.name)
        if name in names:
            raise DistError(f"変換したら名前がぶつかる: {name}")
        names.add(name)
        shutil.copytree(source, temp / "skills" / name, ignore=shutil.ignore_patterns("__pycache__", ".git", ".DS_Store"), symlinks=False)
        if name != source.name:
            path = temp / "skills" / name / "SKILL.md"
            path.write_text(_rename(path.read_text(encoding="utf-8"), name), encoding="utf-8")
        rows.append({"name": name, "from": source.name, "source_sha256": skill_hash(source), "sha256": skill_hash(temp / "skills" / name)})
    findings = scan(temp, need_license=False)
    if findings:
        shutil.rmtree(temp)
        raise DistError(f"外へ出せない中身が {len(findings)} 件ある: " + "、".join(sorted({f['file'].split('/')[1] + '（' + f['kind'] + '）' for f in findings})[:8]))
    bundle_id = audit.digest({"target": target, "vessel": vessel, "skills": rows})
    if split:
        pack(temp / "skills", temp / "parts", limits()["drive_split_bytes"])
    write_json(temp / "BUNDLE.json", {"schema": "zeyin.bundle", "bundle_id": bundle_id, "target": target, "vessel": vessel, "skills": rows})
    final = out_dir() / target / bundle_id[:16]
    final.parent.mkdir(parents=True, exist_ok=True)
    if final.exists():
        shutil.rmtree(temp)
    else:
        temp.rename(final)
    return {"bundle_id": bundle_id, "folder": str(final), "skills": len(rows)}


def pack(folder: Path, to: Path, size: int) -> list[Path]:
    """1本につないでから、決まった大きさに分ける。文字の途中では切らない。"""
    to.mkdir(parents=True, exist_ok=True)
    data = b"".join(b"\n===== " + str(p.relative_to(folder)).encode() + b" =====\n" + p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file())
    out, at = [], 0
    while at < len(data):
        end = min(at + size, len(data))
        while end < len(data) and data[end] & 0xC0 == 0x80:
            end -= 1
        path = to / f"part-{len(out) + 1:03d}.md"
        path.write_bytes(data[at:end])
        out.append(path)
        at = end
    if b"".join(p.read_bytes() for p in out) != data:
        raise DistError("つなぎ直したら元と違う")
    return out


def verify(folder: Path, deployed: Path | None = None) -> dict:
    """束の中身と、置いた先の実物を照合する。"""
    bundle = json.loads((folder / "BUNDLE.json").read_text(encoding="utf-8"))
    rows = []
    for s in bundle["skills"]:
        made = skill_hash(folder / "skills" / s["name"]) == s["sha256"]
        there = (deployed / s["name"]) if deployed else None
        state = "不一致" if not made else "照合不能" if there is None else "一致" if there.is_dir() and skill_hash(there) == s["sha256"] else "不一致"
        rows.append({"name": s["name"], "state": state})
    extra = sorted(p.parent.name for p in deployed.glob("*/SKILL.md") if p.parent.name not in {s["name"] for s in bundle["skills"]}) if deployed else []
    return {"bundle_id": bundle["bundle_id"], "states": {k: sum(r["state"] == k for r in rows) for k in STATES}, "rows": [r for r in rows if r["state"] == "不一致"], "extra": extra}


def receipt(ledger, target, bundle_id, answer: str) -> dict:
    """読み戻せない器は、束の番号を答えさせて「受領」とする。一致とは書かない。"""
    if bundle_id[:16] not in answer:
        return {"target": target, "state": "照合不能"}
    with ledger.tx():
        ledger.event("dist.verified", ref=("bundle", target, bundle_id), outcome="received", principal="owner")
    path = home() / "state" / "receipts.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"target": target, "bundle_id": bundle_id, "answer_sha256": hashlib.sha256(answer.encode()).hexdigest()}) + "\n")
    return {"target": target, "state": "受領"}
