"""ゲート。検証不能は不合格。機械が落としたものを、モデルは救えない。ゲートは直さない。"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from ..cockpit import packet
from ..govern.redact import leaks
from . import isolate
from .ledger import now
from .paths import codes, limits, load, suit_root
from .stage import run_stage

RESULT_EXIT = {"pass": 0, "reject": 1, "unverifiable": 2}
CHECKERS = ("conftest.py", "pytest.ini", "tox.ini", "setup.cfg", ".coveragerc", "noxfile.py")


def finding(standard, severity, where, quote, why, fix) -> dict:
    return {k: (str(v).strip() or "（記録なし）")[:600] for k, v in
            dict(standard=standard, severity=severity, where=where, quote=quote, why=why, fix=fix).items()}


def verdict(ctx: dict, gate: str, result: str, findings, judge: dict, binding=True) -> dict:
    return {"schema": "zeyin/verdict@1", "run_id": ctx["run_id"], "stage_id": ctx["stage_id"], "gate": gate, "result": result,
            "binding": binding, "judge": judge, "maker_family": ctx.get("maker_family"), "subject_sha256": ctx["sha256"],
            "findings": list(findings), "at": now()}


def _tool(name) -> dict:
    return {"kind": "tool", "name": name, "version": None, "family": None}


def _done(ctx, gate, findings, judge) -> dict:
    bad = any(f["severity"] in ("fatal", "must_fix") for f in findings)
    return verdict(ctx, gate, "reject" if bad else "pass", findings, judge)


# --- G0 形 -------------------------------------------------------------------
def g0_code(ctx, changed, patch: bytes, writable, checks: list[str]) -> dict:
    found = [finding("SC-02", "fatal", p.split(": ", 1)[1], p, "許した範囲の外を変えている", "依頼の範囲を見直す")
             for p in isolate.scope_problems(changed, writable)]
    if not changed:
        found.append(finding("SC-02", "fatal", "候補", "変更なし", "変更が1つも無い", "依頼された変更を行う"))
    for row in changed:
        name = Path(row["path"]).name
        if row["path"] in checks or name in CHECKERS or (row["after"] is None and re.search(r"(^|/)tests?(/|_)|_test\.", row["path"])):
            found.append(finding("SC-01", "fatal", row["path"], row["path"], "検査器の変更か、テストの削除が混ざっている", "検査の変更は、別の依頼として本人に出す"))
    added = "\n".join(l[1:] for l in patch.decode("utf-8", "replace").splitlines() if l.startswith("+") and not l.startswith("+++"))
    if leaks(added):
        found.append(finding("SC-05", "fatal", "候補", "（伏せ字）", "秘密らしい値が入っている", "値を消し、環境変数から読む"))
    return _done(ctx, "G0", found, _tool("engine.g0"))


def g0_text(ctx, text: str) -> dict:
    found = []
    if not text.strip():
        found.append(finding("SW-07", "fatal", "候補", "空", "本文が無い", "本文を書く"))
    if leaks(text):
        found.append(finding("SC-05", "fatal", "候補", "（伏せ字）", "秘密らしい値が入っている", "値を消す"))
    return _done(ctx, "G0", found, _tool("engine.g0"))


# --- G1 検査 -----------------------------------------------------------------
def g1_tests(ctx, repo_copy: Path, base: str, patch_file: Path, tests: list[list[str]], stage_dir: Path, stop_files, wall_s=1200) -> dict:
    """作った場所とは別の、まっさらなコピーで流す。テストが無ければ検証不能。"""
    if not tests:
        return verdict(ctx, "G1", "unverifiable", [], _tool("tests"))
    if patch_file.stat().st_size:
        isolate.git(repo_copy, "apply", "--binary", str(patch_file.resolve()))
    home_dir = repo_copy.parent / "test-home"
    home_dir.mkdir(exist_ok=True)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home_dir), "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
    for n, argv in enumerate(tests):
        r = run_stage(argv, stage_dir=stage_dir / f"test-{n}", cwd=repo_copy, env=env, wall_s=wall_s, stop_files=stop_files, check_cwd=False,
                      ids={"run_id": ctx["run_id"], "stage_id": f"g1-{ctx['stage_id']}-{n}", "role": "verifier", "attempt": 1},
                      actor={"seat": "suit", "host_version": None, "model": None, "family": None}, next_actions=codes()["next"])
        if r["status"] == "stopped" or (r["failure"] or {}).get("class") in ("SPAWN_FAILED", "TIMEOUT", "STOP_UNCONFIRMED"):
            return {**verdict(ctx, "G1", "unverifiable", [], _tool("tests")), "_failure": r["failure"]}
        if r["status"] != "ok":
            out = (stage_dir / f"test-{n}/stderr.log").read_text() + (stage_dir / f"test-{n}/stdout.log").read_text()
            tail = "\n".join(out.splitlines()[-limits()["feedback_tail_lines"]:])[-8000:]
            v = _done(ctx, "G1", [finding("SC-01", "fatal", " ".join(argv), tail or r["failure"]["reason"], "テストが通らない", "失敗したテストを直す")], _tool("tests"))
            v["_tail"] = tail
            return v
    return verdict(ctx, "G1", "pass", [], _tool("tests"))


FIRST = ["わたくし", "あーし", "あたし", "わたし", "ワタシ", "アタシ", "俺", "オレ", "僕", "ボク", "私", "わし", "ワシ", "うち", "ウチ", "我"]


def g1_prose(ctx, text: str, task: dict) -> dict:
    """機械で言い切れることだけを落とす。声の辞書は依頼が渡し、話者の分からない台詞は「判定できない」と数える。"""
    found, unknown, voices = [], 0, task.get("voices") or {}
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        for speaker, said in re.findall(r"([^\s「」、。]{0,20})「([^」]*)」", line):
            want = voices.get(speaker)
            if not want:
                unknown += 1
                continue
            if speaker + str(n) in (task.get("intended") or []):
                continue
            for word in sorted(FIRST, key=len, reverse=True):
                if word in said:
                    if word != want:
                        found.append(finding("SW-02", "fatal", f"{n} 行目", line, f"{speaker} の一人称は「{want}」", f"「{word}」を直すか、意図した崩しなら依頼に書く"))
                    break
    for item in task.get("facts") or []:  # 設定表: must_not は、その枝で起きていないこと・まだ知らないこと
        for word in item.get("must_not", []):
            for n, line in enumerate(lines, 1):
                if word in line:
                    found.append(finding("SW-07", "fatal", f"{n} 行目", line, f"設定と矛盾: {item['fact']}（出どころ: {item['source']}）", "設定に合わせて直す"))
        for word in item.get("must", []):
            if word not in text:
                found.append(finding("SW-07", "fatal", "本文", word, f"必要な根拠が無い: {item['fact']}（出どころ: {item['source']}）", "その出来事を本文に入れる"))
    for rule in rules("writing", task):
        for n, line in enumerate(lines, 1):
            if re.search(rule["pattern"], line):
                found.append(finding(rule["id"], rule["severity"], f"{n} 行目", line, rule["why"], "却下した書き方を避ける"))
    run = 0
    for n, sentence in enumerate(re.split(r"(?<=[。！？])", text)):
        run = run + 1 if sentence.strip().endswith("た。") else 0
        if run == 4:
            found.append(finding("SW-03", "optional", f"{n} 文目", sentence, "「た。」で終わる文が続く", "文末を変える"))
    kept = [f for f in found if f["severity"] != "optional"] + [f for f in found if f["severity"] == "optional"][: limits()["optional_findings_max"]]
    v = _done(ctx, "G1", kept, _tool("prose"))
    v["_unknown_speakers"] = unknown
    return v


def g1_claims(ctx, data: dict | None, sources: dict[str, str]) -> dict:
    """引用が、その資料に原文どおりあるか。出典の無い主張が1つでもあれば落とす。"""
    if (not isinstance(data, dict) or not isinstance(data.get("claims"), list)
            or not isinstance(data.get("counter", []), list)
            or not isinstance(data.get("unverified", []), list)
            or any(not isinstance(s, str) or not s.strip() for s in data.get("unverified", []))
            or any(not isinstance(c, dict) or not isinstance(c.get("text"), str) or not c["text"].strip()
                   or any(not isinstance(c.get(k, ""), str) for k in ("source", "quote"))
                   for group in ("claims", "counter") for c in data.get(group, []))):
        return verdict(ctx, "G1", "unverifiable", [], _tool("evidence"))
    squash = lambda s: re.sub(r"\s+", "", s or "")
    found = []
    if not data["claims"]:
        found.append(finding("SE-01", "fatal", "claims", "空", "主張が1つも無い", "主張と出典を書く"))
    for group in ("claims", "counter"):
        for n, claim in enumerate(data.get(group) or []):
            text, src, quote = (str(claim.get(k) or "") for k in ("text", "source", "quote"))
            if src not in sources:
                found.append(finding("SE-01", "fatal", f"{group}[{n}]", text, f"渡していない資料を出典にしている: {src or 'なし'}", "資料にある出典を付けるか、未確認に移す"))
            elif len(squash(quote)) < 4 or squash(quote) not in squash(sources[src]):
                found.append(finding("SE-01", "fatal", f"{group}[{n}]", quote or text, f"{src} に、この原文が無い", "原文どおりに引用する"))
    if not data.get("counter") and not data.get("unverified"):
        found.append(finding("SE-02", "must_fix", "counter", "空", "反例を探した記録が無い", "反証か、確かめられなかったことを書く"))
    return _done(ctx, "G1", found, _tool("evidence"))


# --- G2 別の目 ----------------------------------------------------------------
def independent(maker_family, reviewer_family) -> bool:
    return bool(maker_family and reviewer_family and maker_family != reviewer_family)


def g2_review(ctx, reply: str, subject: str, judge: dict) -> dict:
    """原文の引用が無い指摘は捨てる。返答の形が崩れていたら、合格ではなく検証不能。"""
    if not independent(ctx.get("maker_family"), judge["family"]):
        return verdict(ctx, "G2", "unverifiable", [], judge)
    data = packet.last_json(reply)
    if not data or data.get("verdict") not in ("pass", "reject") or not isinstance(data.get("findings", []), list):
        return verdict(ctx, "G2", "unverifiable", [], judge)
    squash = lambda s: re.sub(r"\s+", "", s)
    whole, kept = squash(subject), []
    for f in data.get("findings", []):
        quote = str(f.get("quote") or "")
        body = squash(re.sub(r"(?m)^[+\- ]", "", quote))
        if f.get("severity") in ("fatal", "must_fix", "optional", "pre_existing") and len(body) >= 3 and (body in whole or squash(quote) in whole):
            kept.append(finding(f.get("standard") or "SC-06", f["severity"], f.get("where"), quote, f.get("why"), f.get("fix")))
    bad = any(f["severity"] in ("fatal", "must_fix") for f in kept)
    if data["verdict"] == "reject" and not bad:
        return {**verdict(ctx, "G2", "unverifiable", kept, judge), "_note": "却下と言うが、原文に当たる指摘が無い"}
    return verdict(ctx, "G2", "reject" if bad else "pass", kept, judge)


# --- 却下から作った規則 ----------------------------------------------------------
def rules(domain, task: dict) -> list[dict]:
    """本人が確定した規則のうち、この依頼の範囲に当たるもの（全体・作品・人物）。"""
    from .paths import home
    path = home() / "rules.json"
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    scope = {"all", f"project:{task.get('project')}", *(f"character:{c}" for c in task.get("characters") or [])}
    return [r for r in rows if r["status"] == "active" and r["domain"] == domain and r["scope"] in scope]


def propose_rule(rule_id, domain, scope, pattern, why, fail: list[str], passing: list[str], severity="must_fix", source="却下") -> dict:
    """落とす例を全部落とし、通す例を全部通す規則だけを候補にする。"""
    if scope == "once":
        raise ValueError("今回限りの却下は、規則にしない")
    if not fail or not passing:
        raise ValueError("落とす例と通す例が、両方要る")
    wrong = [s for s in fail if not re.search(pattern, s)] + [s for s in passing if re.search(pattern, s)]
    if wrong:
        raise ValueError(f"例と合わない規則: {wrong[0][:60]}")
    return {"id": rule_id, "domain": domain, "scope": scope, "pattern": pattern, "why": why, "severity": severity, "status": "draft",
            "samples": {"fail": fail, "pass": passing}, "source": source}


def save_rule(rule: dict, *, activate_by: str | None = None, history=()) -> dict:
    """本人が確定するまで draft。過去に合格した物へ当て直し、巻き添えがあれば確定しない。"""
    from .paths import home
    path = home() / "rules.json"
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    if activate_by is not None:
        if activate_by != "owner":
            raise PermissionError("規則を確定できるのは本人だけ")
        hit = [name for name, text in history if re.search(rule["pattern"], text)]
        if hit:
            raise ValueError(f"過去に合格した物まで落ちる: {hit[0]}")
        rule = {**rule, "status": "active"}
    rows = [r for r in rows if r["id"] != rule["id"]] + [rule]
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return rule


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def standards_version() -> str:
    """使った基準と検査の版。判定といっしょに残す。"""
    h = hashlib.sha256()
    for path in sorted((suit_root() / "governance").rglob("*.yaml")) + [Path(__file__)]:
        h.update(path.read_bytes())
    return h.hexdigest()


def severities() -> dict:
    return {s["id"]: s for p in sorted((suit_root() / "governance/standards").glob("*.yaml"))
            for s in load(str(p.relative_to(suit_root())))["standards"]}
