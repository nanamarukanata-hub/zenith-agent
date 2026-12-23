"""本人の基準審査と最終採否。自動判定の再実行で本人の判断を書き換えない。"""
from __future__ import annotations

from ..govern import audit, standards
from . import gates, stop
from .ledger import Conflict


def checklist(cand, ledger):
    prefix = {"coding": "SC-", "writing": "SW-", "research": "SE-"}[cand["body"]["kind"]]
    rows = [s for s in standards.catalogue(ledger)["rules"] if s["id"].startswith(prefix) and s["status"] == "active"]
    if not rows:
        raise Conflict("この領域の基準が無い")
    return [{k: s[k] for k in ("id", "text", "severity", "severity_confirmed")} for s in rows]


def eligible(ledger, cand):
    rid = cand["run_id"]
    run = ledger.run(rid)
    if stop.closed() or any(f.exists() for f in stop.flags(rid)):
        raise Conflict("停止中は審査・採用・反映できない")
    if run["state"] != "passed" or cand["state"] != "passed" or cand["generation"] != run["generation"]:
        raise Conflict("現世代の合格候補だけを審査・採用できる")
    if ledger.one("SELECT id FROM candidates WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (rid,))[0] != cand["id"]:
        raise Conflict("新しい候補がある")
    body = cand["body"]
    if (cand["sha256"] != audit.digest(body) or body.get("standards") != gates.standards_version()
            or cand["project"] != run["project"] or body.get("parent") != cand["parent"]):
        raise Conflict("候補・基準・親の版が変わった。新しい依頼で作り直す")
    vs = [v for v in ledger.verdicts(cand["id"]) if v["gate"] in ("G0", "G1", "G2")]
    if [v["gate"] for v in vs] != ["G0", "G1", "G2"] or any(
            v["result"] != "pass" or not v["binding"] or v["run_id"] != rid
            or v["subject_sha256"] != body["content_sha256"] for v in vs):
        raise Conflict("G0〜G2 の合格記録が不足または重複している")
    events = ledger.events(rid)
    recorded = [e["object"]["sha256"] for e in events if e["type"] == "gate.verdict"
                and e["object"]["ref"] == cand["id"] and e["outcome"].split(":")[0] in ("G0", "G1", "G2")]
    fixed = [e["object"]["sha256"] for e in events if e["type"] == "candidate.state"
             and e["object"]["ref"] == cand["id"] and e["outcome"] == "fixed"]
    if recorded != [audit.digest(v) for v in vs] or fixed != [cand["sha256"]] or audit.verify(ledger.events()):
        raise Conflict("候補か判定が監査記録と合わない")
    if not gates.independent(vs[2]["maker_family"], vs[2]["judge"]["family"]):
        raise Conflict("作り手と別系統の判定が無い")
    return audit.digest(vs)


def owner_verdict(cand, gate, failed=()):
    ctx = {"run_id": cand["run_id"], "stage_id": "owner", "sha256": cand["body"]["content_sha256"]}
    findings = [gates.finding(s, "must_fix", cand["id"], s, "本人が却下", "再提出") for s in failed]
    return gates.verdict(ctx, gate, "reject" if findings else "pass", findings,
                         {"name": "owner", "kind": "owner", "version": None, "family": None})


def review(ledger, rid, cid, passed, failed, *, principal):
    """G3 は1候補1回。全条文の明示判定・判定対象・判定時の根拠を一緒に固定する。"""
    if principal != "owner":
        raise PermissionError("基準の審査は本人だけ")
    with ledger.tx():
        c = ledger.candidate(cid)
        if c["run_id"] != rid or ledger.review(cid):
            raise Conflict("別の run の候補か、審査済みの候補")
        evidence = eligible(ledger, c)
        rules = checklist(c, ledger)
        if sorted([*passed, *failed]) != sorted(s["id"] for s in rules):
            raise Conflict("各条文に pass か fail を1つずつ指定する")
        marks = {s["id"]: "reject" if s["id"] in failed else "pass" for s in rules}
        v = owner_verdict(c, "G3", failed)
        record = {"candidate": cid, "sha256": c["sha256"], "evidence": evidence, "rules": audit.digest(rules),
                  "marks": marks, "result": v["result"], "at": v["at"]}
        ledger.save_review(cid, record, v)
        if failed:
            ledger._move_candidate(cid, "rejected", principal)
        return record


def require_review(ledger, c):
    evidence = eligible(ledger, c)
    record = ledger.review(c["id"])
    if not record or record["result"] != "pass":
        raise Conflict("G3 が未合格。zeyin review " + c["run_id"] + " で条文を確認する")
    rules = checklist(c, ledger)
    if (record["sha256"] != c["sha256"] or record["evidence"] != evidence or record["rules"] != audit.digest(rules)
            or record["marks"] != {s["id"]: "pass" for s in rules}):
        raise Conflict("G3 の審査後に対象か根拠が変わった")
    vs = [v for v in ledger.verdicts(c["id"]) if v["gate"] in ("G3", "G4")]
    expected = {**owner_verdict(c, "G3"), "at": record["at"]}
    if vs != [expected]:
        raise Conflict("本人の判定記録が一致しない")
