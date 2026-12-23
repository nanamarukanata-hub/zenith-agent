"""記憶の入口。領域（coding・writing）を省くと断る。2つの領域は、置き場所も索引も別で、混ぜない。

記憶の口は2種類。どちらも読むだけで使う。
  files … Markdown のフォルダ。前置き（work・branch・at）で、作品・分岐・時点を絞れる。本人が認めた覚え書きもここに入る
  gbrain … gbrain のコマンド。領域ごとに、自分の置き場所（HOME）だけを渡す
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
from pathlib import Path

import yaml

from ..engine import contracts
from ..engine.ledger import now
from ..engine.paths import home, limits
from ..engine.stage import write_json
from ..govern import audit
from ..govern.redact import mask, secret_values

DOMAINS = ("coding", "writing")


class BrainError(ValueError):
    pass


def _domain(domain) -> str:
    if domain not in DOMAINS:
        raise BrainError(f"領域を必ず指定する: {'・'.join(DOMAINS)}（指定: {domain}）")
    return domain


def notes_dir(domain) -> Path:
    return home() / "brain" / _domain(domain) / "notes"


def backends(domain) -> list[dict]:
    """ZEYIN_HOME/brain.yaml の口に、本人が認めた覚え書きのフォルダを足す。"""
    path = home() / "brain.yaml"
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    rows = [{"kind": "files", "name": "覚え書き", "path": str(notes_dir(domain))}] + list(data.get(_domain(domain)) or [])
    others = [Path(_where(b)).resolve() for d in DOMAINS if d != domain
              for b in [{"kind": "files", "path": notes_dir(d)}, *(data.get(d) or [])]]
    for b in rows:
        here = Path(_where(b)).resolve()
        if any(here.is_relative_to(other) or other.is_relative_to(here) for other in others):
            raise BrainError(f"別の領域と置き場所が重なっている: {b.get('name') or here}")
    return rows


def _where(b) -> str:
    """口の実体の場所。gbrain は GBRAIN_HOME（無ければ home）の下の .gbrain を読む。"""
    if b.get("kind") == "files":
        return os.path.realpath(os.path.expanduser(str(b.get("path") or "")))
    base = (b.get("env") or {}).get("GBRAIN_HOME") or b.get("home") or ""
    return os.path.join(os.path.realpath(os.path.expanduser(str(base))), ".gbrain")


# --- 検索 -------------------------------------------------------------------
def _front(text) -> tuple[dict, str]:
    m = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m[1]) or {}
        return (meta, text[m.end():]) if isinstance(meta, dict) else ({}, "")
    except yaml.YAMLError:
        return {}, ""


def _files(b, term, scope) -> list[dict]:
    root, words = Path(b["path"]).expanduser(), [w.casefold() for w in term.split() if w]
    rows = []
    for path in sorted(root.rglob("*.md")) if root.is_dir() else ():
        if path.is_symlink() or any(p.startswith(".") for p in path.relative_to(root).parts):
            continue
        meta, body = _front(path.read_text(encoding="utf-8", errors="replace"))
        if any(want is not None and str(meta.get(key)) != str(want) for key, want in scope.items() if key != "at"):
            continue
        if scope.get("at") is not None:
            if meta.get("at") is None:
                continue
            actual, limit = str(meta["at"]), str(scope["at"])
            if actual.isdecimal() != limit.isdecimal():
                continue
            later = int(actual) > int(limit) if actual.isdecimal() else actual > limit
            if later:
                continue
        low = body.casefold()
        counts = [low.count(w) for w in words]
        if words and all(counts):
            at = low.find(words[0])
            rows.append((-sum(counts), str(path.relative_to(root)), body[max(0, at - 80):at + 240].strip()))
    return [{"ref": ref, "text": text} for _, ref, text in sorted(rows)]


def _gbrain(b, *args) -> str:
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "NO_COLOR": "1", "DO_NOT_TRACK": "1", "GBRAIN_NO_AUTOPILOT_INSTALL": "1", "GBRAIN_NO_REEMBED": "1",
           "HOME": os.path.expanduser(b["home"]), **{k: os.path.expanduser(str(v)) for k, v in (b.get("env") or {}).items()}}
    try:
        done = subprocess.run([os.path.expanduser(a) for a in b["argv"]] + list(args), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=b.get("timeout", 60), env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise BrainError(f"{b.get('name')}: 引けない（{type(e).__name__}）") from None
    if done.returncode:
        raise BrainError(f"{b.get('name')}: 引けない（終了コード {done.returncode}）{mask((done.stderr or done.stdout)[-200:])[0]}")
    return done.stdout


def _search(b, term, scope) -> list[dict]:
    if b["kind"] == "files":
        return _files(b, term, scope)
    if any(v is not None for v in scope.values()):
        # A prefix alone cannot verify work, branch and cutoff for each hit.
        raise BrainError(f"{b.get('name') or 'gbrain'}: 範囲付き検索を検証できないため対象外")
    rows = []
    for m in re.finditer(r"^\[(\d+\.\d+)\] \[[^\]]*\] (\S+) -- (.*(?:\n(?!\[\d).*)*)", _gbrain(b, "search", term, "--limit", str(limits()["search_candidates"])), re.M):
        rows.append({"ref": m[2], "text": m[3].strip()[:400]})
    return rows


def scoped_search(backend, term, *, domain, resource_domain, scope):
    """Apply the domain check before opening a source."""
    from ..engine.paths import load
    from ..govern.policy import decide
    check = decide(load("governance/policy.yaml"), {"principal": "pilot", "profile": "read", "action": "brain.read",
                                                    "domain": _domain(domain), "resource_domain": _domain(resource_domain)})
    if check["decision"] != "allow":
        raise BrainError("この領域の記憶は参照できない")
    return _search(backend, term, scope)


def query(domain, terms: list[str], *, work=None, branch=None, at=None, log=True) -> dict:
    """言い換えごとに引き、順位を足し合わせて選ぶ。同じ語と同じ記憶なら、いつも同じ順になる。"""
    _domain(domain)
    terms = list(dict.fromkeys(t.strip() for t in terms if t.strip()))
    if not 1 <= len(terms) <= limits()["query_expansion_max"]:
        raise BrainError(f"検索語は1〜{limits()['query_expansion_max']}組")
    scope = {"work": work, "branch": branch, "at": at}
    score, seen, down = {}, {}, []
    for b in backends(domain):
        for term in terms:
            try:
                rows = scoped_search(b, term, domain=domain, resource_domain=domain, scope=scope)[:limits()["search_candidates"]]
            except BrainError as e:
                down.append(str(e))
                break
            for rank, row in enumerate(rows, 1):
                key = f"{b.get('name') or b['kind']}:{row['ref']}"
                score[key] = score.get(key, 0) + 1 / (limits()["rank_fusion_constant"] + rank)
                seen.setdefault(key, row)
    order = sorted(score, key=lambda k: (-round(score[k], 9), k))
    picked = [{"n": n, "key": k, "score": round(score[k], 6), "text": mask(seen[k]["text"], secret_values(dict(os.environ)))[0]} for n, k in enumerate(order[:limits()["search_final"]], 1)]
    out = {"domain": domain, "terms": terms, "scope": scope, "candidates": len(order), "picked": picked, "unavailable": down,
           "state": "引けない口がある" if down else "一致なし" if not order else "一致あり"}
    if log:
        path = home() / "state" / "brain-queries.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now(), "domain": domain, "terms": terms, "scope": scope, "order": order, "unavailable": down}, ensure_ascii=False) + "\n")
    return out


def pick(result: dict, numbers) -> list[dict]:
    """席が選んだ番号。候補に無い番号は捨てる。"""
    rows = {p["n"]: p for p in result["picked"]}
    return [rows[n] for n in dict.fromkeys(numbers) if n in rows]


# --- 候補箱 -----------------------------------------------------------------
def _inbox() -> Path:
    folder = home() / "brain" / "inbox"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def propose(ledger, domain, kind, body, source: dict, proposed_by, meta=None) -> dict:
    """覚えたいことを候補箱へ入れる。出どころの無いもの・秘密らしいものは入らない。"""
    _domain(domain)
    if not (source or {}).get("quote") or source["quote"] not in Path(source["ref"]).expanduser().read_text(encoding="utf-8", errors="replace"):
        raise BrainError("出どころの原文に、引用が見つからない")
    if mask(body + source["quote"], secret_values(dict(os.environ)))[1]:
        raise BrainError("秘密らしい値が入っている")
    raw = Path(source["ref"]).expanduser().read_bytes()
    note = {"schema": "zeyin/memory-note@1", "id": "N-" + uuid.uuid4().hex[:10], "domain": domain, "kind": kind, "body": body,
            "source": {"ref": source["ref"], "sha256": __import__("hashlib").sha256(raw).hexdigest(), "quote": source["quote"]},
            "proposed_by": proposed_by, "status": "candidate", "supersedes": None, "at": now()}
    problems = contracts.check("memory_note", note)
    if problems:
        raise BrainError(f"候補の形が違う: {problems[:3]}")
    write_json(_inbox() / f"{note['id']}.json", {"note": note, "meta": {k: v for k, v in (meta or {}).items() if v is not None}})
    with ledger.tx():
        ledger.event("memory.proposed", ref=("note", note["id"], audit.digest(note)), outcome="candidate", principal="pilot" if proposed_by != "owner" else "owner")
    return note


def inbox() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(_inbox().glob("N-*.json"))]


def review(ledger, note_id, accept: bool, *, principal) -> dict:
    if principal != "owner":
        raise PermissionError("記憶を認められるのは本人だけ")
    path = _inbox() / f"{note_id}.json"
    if not re.fullmatch(r"N-[0-9a-f]{10}", note_id) or not path.is_file():
        raise BrainError(f"候補が無い: {note_id}")
    held = json.loads(path.read_text(encoding="utf-8"))
    note = {**held["note"], "status": "accepted" if accept else "rejected"}
    with ledger.tx():
        ledger.event("memory.decided", ref=("note", note_id, audit.digest(note)), outcome=note["status"], principal=principal)
        if accept:
            folder = notes_dir(note["domain"])
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            front = yaml.safe_dump({"id": note_id, "kind": note["kind"], "source": note["source"]["ref"], "noted_at": note["at"], **held["meta"]}, allow_unicode=True, sort_keys=False)
            (folder / f"{note_id}.md").write_text(f"---\n{front}---\n{note['body']}\n\n> {note['source']['quote']}\n", encoding="utf-8")
    path.unlink()
    return note


def canary(domain) -> dict:
    """見張り語。自分の側からは引けて、反対の側からは引けないことを、組で確かめる。"""
    word = f"zeyin見張り{uuid.uuid4().hex[:10]}"
    folder = notes_dir(_domain(domain))
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"canary-{word[-10:]}.md"
    path.write_text(f"{word}\n", encoding="utf-8")
    try:
        other = next(d for d in DOMAINS if d != domain)
        own, cross = query(domain, [word], log=False), query(other, [word], log=False)
        return {"domain": domain, "own": own["candidates"], "other": cross["candidates"], "pass": own["candidates"] >= 1 and cross["candidates"] == 0,
                "unavailable": own["unavailable"] + cross["unavailable"]}
    finally:
        path.unlink()


def stats(domain) -> list[dict]:
    rows = []
    for b in backends(domain):
        if b["kind"] == "files":
            root = Path(b["path"]).expanduser()
            rows.append({"name": b.get("name"), "kind": "files", "pages": sum(1 for _ in root.rglob("*.md")) if root.is_dir() else 0})
        else:
            try:
                m = re.search(r"^Pages:\s+(\d+)", _gbrain(b, "stats"), re.M)
                rows.append({"name": b.get("name"), "kind": b["kind"], "pages": int(m[1]) if m else None})
            except BrainError as e:
                rows.append({"name": b.get("name"), "kind": b["kind"], "pages": None, "why": str(e)})
    return rows


def export(domain, to: Path) -> dict:
    """覚え書きだけを書き出す。相手の領域の物は入らない。"""
    to.mkdir(parents=True, exist_ok=True, mode=0o700)
    files = sorted(notes_dir(domain).glob("*.md")) if notes_dir(domain).is_dir() else []
    for f in files:
        (to / f.name).write_bytes(f.read_bytes())
    return {"domain": domain, "files": len(files), "to": str(to)}
