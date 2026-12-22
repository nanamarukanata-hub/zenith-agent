"""配布の束。正本のスキルから、器ごとの形に変えて作る。中身の番号（bundle_id）は、同じ正本からなら必ず同じ。"""
from __future__ import annotations

import hashlib
import json
import os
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


def note(target: str, got: dict) -> dict:
    """照合の結果を配布先ごとに残す（dist status が読む）。束を作り直したら、前の照合は古いと分かる。"""
    st = got["states"]
    state = "不一致" if st["不一致"] or got["extra"] else "照合不能" if st["照合不能"] else "一致"
    row = {"target": target, "bundle_id": got["bundle_id"], "state": state, "extra": len(got["extra"]), "at": _now()}
    path = home() / "state" / "dist.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _last(name: str) -> dict:
    path = home() / "state" / name
    rows = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            rows[r["target"]] = r
    return rows


def _latest(target: str) -> dict | None:
    folders = [f for f in (out_dir() / target).glob("*") if (f / "BUNDLE.json").is_file()] if (out_dir() / target).is_dir() else []
    if not folders:
        return None
    f = max(folders, key=lambda x: (x / "BUNDLE.json").stat().st_mtime)
    return {"bundle_id": json.loads((f / "BUNDLE.json").read_text(encoding="utf-8"))["bundle_id"], "folder": str(f)}


def status() -> dict:
    """配布先ごとの状態。最新の束・最後の照合・最後の受領を突き合わせる。受領は一致と書かない。"""
    from .catalog import targets_path
    import yaml
    targets = yaml.safe_load(targets_path().read_text(encoding="utf-8"))["targets"]
    checked, received = _last("dist.jsonl"), _last("receipts.jsonl")
    rows = []
    for t in targets:
        tid, latest = t["id"], _latest(t["id"])
        c, r = checked.get(tid), received.get(tid)
        if c and (not latest or c["bundle_id"] == latest["bundle_id"]):
            state, why = c["state"], f"照合 {c['at']}" + (f"・余分 {c['extra']}" if c.get("extra") else "") + ("（正本と直接）" if not latest else "")
        elif not latest:
            state, why = "未作成", "束がまだ無い"
        elif c and c["bundle_id"] == latest["bundle_id"]:
            state, why = c["state"], f"照合 {c['at']}" + (f"・余分 {c['extra']}" if c.get("extra") else "")
        elif r and r["bundle_id"] == latest["bundle_id"]:
            state, why = "受領", "番号を答えさせた（中身の照合ではない）"
        elif c or r:
            state, why = "古い", "前の束で照合・受領した。今の束は配っていない"
        else:
            state, why = "未照合", "作ったが、置いた先と照合していない"
        rows.append({"id": tid, "name": t.get("name", tid), "delivery": t.get("delivery"), "verify": t.get("verify"), "bundle": (latest or {}).get("bundle_id", "")[:16],
                     "state": state, "why": why, "unconfirmed": t.get("unconfirmed") or [], "source": t.get("source"), "deployed": t.get("deployed")})
    open_ = [r["id"] for r in rows if r["state"] in ("未作成", "未照合", "古い", "不一致", "照合不能")]
    return {"ok": not open_, "rows": rows, "open": open_}


def check(only: str | None = None) -> dict:
    """読み戻せる配布先（verify: direct）を、正本から束を作り直して置いた先と照合し、結果を残す。配りはしない。

    配布先の source（正本のスキルのフォルダ）と deployed（置いた先）は、この機械の targets.yaml に書く。
    """
    from .catalog import targets_path
    import yaml
    rows = []
    for t in yaml.safe_load(targets_path().read_text(encoding="utf-8"))["targets"]:
        if only and t["id"] != only:
            continue
        if t.get("verify") != "direct":
            rows.append({"id": t["id"], "state": "対象外", "why": "読み戻せない器。受領で確かめる（dist receipt）"})
            continue
        if not t.get("source") or not t.get("deployed"):
            rows.append({"id": t["id"], "state": "照合不能", "why": "targets.yaml に source と deployed が無い"})
            continue
        base, there = Path(t["source"]).expanduser(), Path(t["deployed"]).expanduser()
        if not base.is_dir() or not there.is_dir():
            rows.append({"id": t["id"], "state": "照合不能", "why": f"フォルダが無い: {base if not base.is_dir() else there}"})
            continue
        vessel = t.get("vessel", "plain")
        sources = [p.parent for p in sorted(base.glob("*/SKILL.md"))]
        if any(VESSELS[vessel](x.name) != x.name for x in sources):
            rows.append({"id": t["id"], "state": "照合不能", "why": f"器 {vessel} は名前を変えるので、正本と直接は比べられない。dist build で束を作ってから dist verify"})
            continue
        # 名前を変えない器では、束の中身は正本と同じ。写さず、外へ出す前の検査（guard）も要らない（何も外へ出さない）
        expect = [{"name": x.name, "from": x.name, "source_sha256": skill_hash(x), "sha256": None} for x in sources]
        for r in expect:
            r["sha256"] = r["source_sha256"]
        got = {"bundle_id": audit.digest({"target": t["id"], "vessel": vessel, "skills": expect}), "states": {k: 0 for k in STATES}, "rows": [], "extra": []}
        for r in expect:
            here = there / r["name"]
            state = "一致" if here.is_dir() and skill_hash(here) == r["sha256"] else "不一致"
            got["states"][state] += 1
            if state != "一致":
                got["rows"].append({"name": r["name"], "state": state})
        got["extra"] = sorted(x.parent.name for x in there.glob("*/SKILL.md") if x.parent.name not in {r["name"] for r in expect})
        noted = note(t["id"], got)
        missing = [r["name"] for r in got["rows"] if not (there / r["name"]).is_dir()]
        rows.append({"id": t["id"], "state": noted["state"], "bundle": got["bundle_id"][:16], "skills": len(expect), "counts": got["states"],
                     "missing": missing, "differs": [r["name"] for r in got["rows"] if r["name"] not in missing], "extra": got["extra"],
                     "why": f"正本 {len(expect)} 件・一致 {got['states']['一致']}・無い {len(missing)}・違う {len(got['rows']) - len(missing)}・余分 {len(got['extra'])}"})
    return {"ok": all(r["state"] in ("一致", "対象外") for r in rows), "rows": rows}


def _target(target: str) -> dict:
    from .catalog import targets_path
    import yaml
    for t in yaml.safe_load(targets_path().read_text(encoding="utf-8"))["targets"]:
        if t["id"] == target:
            return t
    raise DistError(f"配布先が無い: {target}")


def deliver(target: str, execute: bool = False, expect: str | None = None) -> dict:
    """自動で配れる先（delivery: auto・verify: direct）へ、正本から足りない物を足し、違う物を置き換える。

    余分な物は消さない（見せるだけ）。足す・置き換える物は外へ出す前の検査（guard）に通し、引っかかった物は配らない
    （置いた先の席が、別の提供元へ中身を送ることがあるため）。置き換える前の物は記録に残し、dist rollback で戻せる。
    """
    t = _target(target)
    if t.get("delivery") != "auto" or t.get("verify") != "direct" or not t.get("source") or not t.get("deployed"):
        raise DistError(f"{target} は自動で配れない（delivery: auto・verify: direct・source・deployed が要る）")
    base, there = Path(t["source"]).expanduser(), Path(t["deployed"]).expanduser()
    if not base.is_dir() or not there.is_dir():
        raise DistError(f"フォルダが無い: {base if not base.is_dir() else there}")
    if t.get("vessel", "plain") != "plain":
        raise DistError("名前や中身を変える器へは、自動で配らない")
    plan, blocked = [], []
    for src in (x.parent for x in sorted(base.glob("*/SKILL.md"))):
        here = there / src.name
        want = skill_hash(src)
        if here.is_dir() and skill_hash(here) == want:
            continue
        findings = scan(src, need_license=False)
        if findings:
            blocked.append({"name": src.name, "kinds": sorted({f["kind"] for f in findings}), "count": len(findings)})
            continue
        plan.append({"name": src.name, "do": "replace" if here.exists() else "add", "sha256": want})
    extra = sorted(x.parent.name for x in there.glob("*/SKILL.md") if not (base / x.parent.name / "SKILL.md").is_file())
    digest = audit.digest({"target": target, "deployed": str(there), "plan": plan, "blocked": [b["name"] for b in blocked]})
    out = {"target": target, "add": [x["name"] for x in plan if x["do"] == "add"], "replace": [x["name"] for x in plan if x["do"] == "replace"],
           "blocked": blocked, "extra": extra, "plan_digest": digest, "id": None, "done": [], "failed": None}
    if execute and expect != digest:
        raise DistError("予行のあとで、正本か置いた先が変わった（承認は予行の番号に付く）。予行からやり直す")
    if not execute or not plan:
        return out
    from datetime import datetime
    import uuid
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    where = home() / "state" / "dist" / stamp
    (where / "before").mkdir(parents=True, mode=0o700)
    log = {"id": stamp, "target": target, "deployed": str(there), "steps": []}
    path = where / "journal.json"
    save = lambda: path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    save()
    out["id"] = stamp
    for x in plan:
        final, temp = there / x["name"], there / f".{x['name']}.zeyin-new"
        try:
            shutil.rmtree(temp, ignore_errors=True)
            shutil.copytree(base / x["name"], temp, symlinks=True)
            if final.exists():
                shutil.move(str(final), str(where / "before" / x["name"]))
            os.replace(temp, final)
        except OSError as e:
            out["failed"] = {"name": x["name"], "why": str(e)[:300]}
            break
        log["steps"].append(x)
        save()
        out["done"].append(x["name"])
    return out


def undeliver(stamp: str) -> dict:
    """dist deliver の記録を戻す。配ったあとに誰かが変えた物には触らない。"""
    where = home() / "state" / "dist" / stamp
    log = json.loads((where / "journal.json").read_text(encoding="utf-8"))
    there, restored, changed = Path(log["deployed"]), [], []
    for x in reversed(log["steps"]):
        final = there / x["name"]
        if final.is_dir() and skill_hash(final) != x["sha256"]:
            changed.append(x["name"])
            continue
        shutil.rmtree(final, ignore_errors=True)
        if x["do"] == "replace":
            shutil.move(str(where / "before" / x["name"]), str(final))
        restored.append(x["name"])
    return {"id": stamp, "target": log["target"], "restored": restored, "changed_since": changed}
