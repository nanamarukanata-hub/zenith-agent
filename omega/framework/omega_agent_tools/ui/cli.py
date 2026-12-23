"""zeyin。どの命令も、作業は予行から。画面と JSON は同じ結果から作る。

終了コードは「この命令の結果」。過去の run の成否・本人の採否・反映の状態は、別の欄で返す。
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..engine import run as engine_run
from ..engine import decisions, gates, stop
from ..engine.ledger import Conflict, Ledger
from ..engine.paths import codes, home, limits
from ..govern import approval, audit, policy, protected
from ..govern.redact import mask, secret_values
from .render import Paint, failure as failure_view, table

JOBS = ("team", "autodev", "studio", "team-research", "rp")


class Usage(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage(message)

    def exit(self, status=0, message=None):
        raise SystemExit(status)


@dataclass
class Out:
    result: object = None
    exit: int = 0
    outcome: str = "read"
    run_id: str | None = None
    text: str = ""
    diagnostics: list = field(default_factory=list)
    next: list = field(default_factory=list)


def bad(name, reason, evidence="cli", **kw) -> Out:
    c = codes()
    return Out(exit=kw.pop("exit", c["exit"][name]), outcome="failed",
               diagnostics=[{"class": name, "reason": mask(str(reason), secret_values(dict(os.environ)))[0], "evidence": evidence, "next_action": kw.pop("next_action", c["next"][name])}], **kw)


# --- 依頼 -------------------------------------------------------------------------
def config() -> dict:
    import yaml
    path = home() / "config.yaml"
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    return {"seats": {}, **data}


def read_task(a, job) -> dict:
    task = {}
    if a.file:
        raw = sys.stdin.read() if a.file == "-" else Path(a.file).expanduser().read_text(encoding="utf-8")
        if not raw.strip():
            raise Usage("依頼のファイルが空")
        try:
            task = json.loads(raw)
        except ValueError:
            if a.file == "-" or a.goal:
                task = {"goal": raw}
            else:
                raise Usage("依頼のファイルが JSON ではない") from None
        if not isinstance(task, dict):
            raise Usage("依頼は JSON のオブジェクトで書く")
    if a.goal:
        task["goal"] = " ".join(a.goal)
    if not task:
        raise Usage("依頼が無い。文を書くか、--file で渡す")
    if a.repo or (job in ("team", "autodev") and not task.get("repo")):
        task["repo"] = str(Path(a.repo or ".").expanduser().resolve())
    task.setdefault("project", Path(task["repo"]).name if task.get("repo") else job)
    if a.test:
        import shlex
        task["tests"] = [shlex.split(t) for t in a.test]
    if a.writable:
        task["writable"] = a.writable
    if a.source:
        task["sources"] = (task.get("sources") or []) + [{"path": str(Path(s).expanduser().resolve()), "name": Path(s).name} for s in a.source]
    if a.disposable:
        task["disposable"] = True
    chosen = {**config()["seats"], **(task.get("seats") or {})}
    for pair in a.seat or []:
        role, _, name = pair.partition("=")
        if not name:
            raise Usage("--seat は 役=席 と書く")
        chosen[role] = name
    roles = {r for r, _, _ in engine_run.TEMPLATES[job][2]}
    task["seats"] = {r: s for r, s in chosen.items() if r in roles}
    return task


def show_plan(p) -> str:
    rows = [[s["role"], s["seat"], s["model"] or "未確認", s["family"] or "不明", P.state(s["card"]), "要る" if s["share"] == "ask" else "—", "書く" if s["write"] else "読む"] for s in p["stages"]]
    lines = [f"予行  {p['template']}  {p['project']}", table(rows, ["役", "席", "モデル", "系統", "搭乗証", "送信の許可", "作業"]), "",
             f"対象    {p['repo'] or 'なし'}", f"親の版  {(p['base'] or 'なし')[:12]}", f"範囲    {', '.join(p['writable']) or '書かない'}",
             "検査    " + ("; ".join(" ".join(t) for t in p["tests"]) or P("wait", "なし（コードの仕事では検証不能になる）" if p["domain"] == "coding" else "なし")),
             f"番号    {P('op', p['plan_digest'])}"]
    if p["problems"]:
        lines += ["", P("bad", "このままでは始められない")] + [f"  - {x}" for x in p["problems"]]
    return "\n".join(lines)


def cmd_job(a) -> Out:
    job, who = a.command, policy.principal()
    task = read_task(a, job)
    p = engine_run.plan(job, task, who)
    if not a.execute:
        return Out(p, outcome="preview", text=show_plan(p), next=[] if p["problems"] else [{"command": job, "args": ["--execute", "--expect-plan", p["plan_digest"]] + (["--allow-edits"] if any(s["write"] for s in p["stages"]) else [])}])
    if not a.expect_plan:
        raise Usage("実行には、予行で出た番号を --expect-plan に付ける")
    ledger = Ledger()
    e = engine_run.Engine(ledger)
    if job == "rp":
        from ..cockpit.session import Session
        s = Session.open(e, task, principal=who, expect=a.expect_plan)
        return Out({"run_id": s.run_id, "state": s.state()}, outcome="started", run_id=s.run_id, text=f"RP を始めた: {s.run_id}\n話す: zeyin rp-turn {s.run_id} --say \"…\"")
    run_id = e.start(job, task, principal=who, expect=a.expect_plan, allow_edits=a.allow_edits)
    print(f"{run_id} を始めた。止めるには zeyin stop --now {run_id}", file=sys.stderr)
    code = e.go(run_id, who)
    return finished(ledger, run_id, code)


def finished(ledger, run_id, code) -> Out:
    s = ledger.status(run_id)
    nxt = [{"command": "run show", "args": [run_id]}] + ([{"command": "review", "args": [run_id]}, {"command": "reject", "args": [run_id]}] if code == 0 else [])
    return Out(s, exit=code, outcome=s["phase"], run_id=run_id, text=show_run(s), next=nxt, diagnostics=[s["failure"]] if s["failure"] else [])


# --- run ---------------------------------------------------------------------------
def show_run(s) -> str:
    lines = [f"{s['id']}  {s['team']}  {s['project']}", f"実行  {P.state(s['phase'])}   候補  {P.state(s['candidates'][-1]['state']) if s['candidates'] else '[なし]'}   反映  " +
             (P.state(s["effects"][-1]["state"]) if s["effects"] else "[未申請]"), ""]
    lines.append(table([[x["stage"], x["attempt"], x["seat"], "終わった" if x["state"] == "ok" else "失敗" if x["failure"] else x["state"], (x["failure"] or {}).get("class", "")] for x in s["stages"]], ["段", "回", "席", "結果", "分類"]) if s["stages"] else "段はまだ始まっていない")
    u = s.get("usage")
    if u and u["stages"]:
        m = u["measured"]
        lines.append(f"使用量  {'実測' if u['basis'] == 'measured' else '一部だけ実測' if u['basis'] == 'partial' else '報告なし'}"
                     + (f"  入力 {m['input_tokens']}・出力 {m['output_tokens']}（計 {m['total']}）" if u["basis"] != "none" else "")
                     + (f"  報告の無い段 {len(u['unreported'])}" if u["unreported"] else "") + "  費用 不明（推計しない）"
                     + (f"  上限 {u['budget']['tokens']}" if u["budget"]["tokens"] else ""))
    if s["failure"]:
        lines += ["", failure_view(P, {**s["failure"], "stage": s["stages"][-1]["stage"] if s["stages"] else "始まる前"})]
    return "\n".join(lines)


def runs(ledger, limit=30) -> list[dict]:
    return [ledger.status(r["id"]) for r in ledger.all("SELECT id FROM runs ORDER BY rowid DESC LIMIT ?", (limit,))]


def legacy_run(run_id) -> dict | None:
    """旧い形式の記録も読む。無い欄は、無いと書く。"""
    for root in config().get("legacy_runs") or []:
        path = Path(root).expanduser() / run_id / "status.json"
        if "/" not in run_id and path.is_file():
            old = json.loads(path.read_text(encoding="utf-8"))
            return {"execution": old.get("phase") or old.get("state"), "run_exit_code": None, "stage": old.get("stage") or old.get("current"), "classification": "UNKNOWN", "reason": old.get("error") or "旧記録に理由なし",
                    "candidate_state": None, "effect_state": None, "missing_reason": "旧記録に証拠なし", "evidence_refs": [path.name], "retry_allowed": False}
    return None


def cmd_run(a) -> Out:
    ledger = Ledger()
    if a.what == "list":
        rows = runs(ledger, a.limit)
        return Out(rows, text=table([[r["id"], r["team"], r["project"], P.state(r["phase"]), (r["failure"] or {}).get("class", "")] for r in rows], ["run", "任務", "案件", "状態", "分類"]) if rows else "run はまだ無い")
    try:
        s = ledger.status(a.run)
    except KeyError:
        old = legacy_run(a.run)
        if a.what == "show" and old:
            return Out(old, run_id=a.run, text="旧記録\n" + failure_view(P, {"stage": old["stage"], "class": "UNKNOWN", "reason": old["reason"], "evidence": old["missing_reason"], "next_action": "zeyin version --verify"}))
        raise
    if a.what == "show":
        from ..engine import usage
        s["usage"] = usage.of_run(ledger, a.run)
        return Out(s, run_id=a.run, text=show_run(s))
    if a.what == "swap":
        if not a.role or not a.seat:
            raise Usage("--role と --seat を付ける")
        got = engine_run.swap(ledger, a.run, a.role, a.seat, principal=policy.principal(), execute=a.execute)
        return Out(got, exit=10 if got["problems"] else 0, outcome="done" if got["done"] else "preview", run_id=a.run,
                   text=f"{got['role']}: {got['from']} → {got['to']}  " + ("替えた" if got["done"] else "予行") + "".join(f"\n  - {p}" for p in got["problems"]))
    waiting = [e["id"] for e in s["effects"] if e["state"] in ("intent", "running", "unknown")]
    why = "終わっている" if s["phase"] in ("passed", "rejected") else f"結果の分からない反映がある: {', '.join(waiting)}" if waiting else "全体が停止中" if stop.closed() else None
    if not a.execute:
        return Out({"run": s, "can_resume": why is None, "why": why}, outcome="preview", run_id=a.run, text=show_run(s) + f"\n\n再開  {'できる（--execute）' if why is None else 'できない: ' + why}")
    if why:
        return bad("EFFECT_UNKNOWN" if waiting else "POLICY_DENIED", why, run_id=a.run)
    return finished(ledger, a.run, engine_run.Engine(ledger).go(a.run, policy.principal()))


def cmd_rp_turn(a) -> Out:
    from ..cockpit.session import Session
    ledger = Ledger()
    s = Session(engine_run.Engine(ledger), a.run)
    if s.data is None:
        raise Usage(f"{a.run} は RP ではない")
    who = policy.principal()
    if a.say:
        s.owner(a.name, a.say)
        row = s.reply(principal=who)
        return Out({"turn": row, "state": s.state()}, outcome="turn", run_id=a.run, text=row["speech"])
    owner_only()
    for name, act in (("rewind", s.rewind), ("swap", s.swap)):
        if getattr(a, name):
            return Out({"state": act(getattr(a, name)) or s.state()}, outcome=name, run_id=a.run, text="\n".join(f"{k}: {v}" for k, v in s.state().items()))
    if a.redo or a.reject:
        state = s.back("redo" if a.redo else "reject")
        if a.redo:
            row = s.reply(principal=who)
            return Out({"turn": row, "state": s.state()}, outcome="redo", run_id=a.run, text=row["speech"])
        return Out({"state": state}, outcome="reject", run_id=a.run, text="直前の返答を取り消した")
    if a.close:
        changes = s.close()
        return Out({"changes": changes}, outcome="closed", run_id=a.run, text=table([[k, v["前"], v["後"]] for k, v in changes.items()], ["項目", "前", "後"]) or "変わったことは無い")
    if a.confirm:
        return Out({"save": str(s.confirm(a.confirm))}, outcome="confirmed", run_id=a.run, text="認めた変化だけを SAVE に書いた")
    return Out({"state": s.state(), "turns": [{k: r[k] for k in ("id", "who", "speech")} for r in s.path_to(s.data["head"])]}, run_id=a.run,
               text="\n".join(f"{r['id']}  {r['who']}: {r['speech']}" for r in s.path_to(s.data["head"])) + "\n\n" + "\n".join(f"{k}: {v}" for k, v in s.state().items()))


def cmd_status(a) -> Out:
    from ..cockpit import seats
    ledger = Ledger()
    from ..supply import dist, release
    # 古い run に残った未決の案件を表示件数で落とさない。
    rows = [dict(r) for r in ledger.all("SELECT id,state AS phase,exit_code FROM runs WHERE state IN ('planned','waiting','running','judging') ORDER BY rowid DESC")]
    active = [r for r in rows if r["phase"] in ("planned", "waiting", "running", "judging")]
    pending = [dict(e) for e in ledger.all("SELECT id,run_id,state FROM effects WHERE state IN ('intent','running','unknown') ORDER BY rowid")]
    unknown = list(dict.fromkeys(e["run_id"] or e["id"] for e in pending))
    ready = [dict(r) for r in ledger.all("""
        SELECT r.id,c.id AS candidate,CASE WHEN v.candidate IS NULL THEN 'G3' ELSE 'G4' END AS gate
        FROM runs r JOIN candidates c ON c.rowid=(SELECT MAX(rowid) FROM candidates WHERE run_id=r.id)
        LEFT JOIN reviews v ON v.candidate=c.id
        WHERE r.state='passed' AND c.state='passed' AND c.generation=r.generation ORDER BY r.rowid DESC""")]
    approvals = [r["id"] for r in rows if r["phase"] == "waiting" and r["exit_code"] == 11]
    try:
        distribution = [{"id": r["id"], "state": r["state"]} for r in dist.status()["rows"]]
    except (OSError, ValueError, KeyError, TypeError):
        distribution = None
    held = [(n, seats.card(s), seats.expiring(s)) for n, s in seats.all_seats().items()]
    left = stop.groups()
    declared, installed = release.declared(), release.installed()
    version_state = ("differs" if declared != installed else "ok") if declared and installed else "unknown"
    data = {"closed": stop.closed(), "active": [{"id": r["id"], "phase": r["phase"]} for r in active], "awaiting_owner": [r["id"] for r in ready],
            "decisions": ready, "approval_waiting": approvals, "unresolved_effects": pending,
            "distribution": distribution, "version": release.current(),
            "versions": {"declared": declared, "installed": installed, "comparison": version_state}, "effect_unknown": unknown, "children": len(left),
            "seats": [{"seat": n, "card": c[0], "why": c[2], "expires": e, "card_expires": (c[1] or {}).get("expires_at")} for n, c, e in held], "protected_ready": protected.ready(), "audit": ledger.verify(audit.Checkpoints())}
    from ..supply import watch
    data["watch"] = seen = watch.last()
    waiting = ", ".join(f"{r['gate']} {r['id']}" for r in ready)
    drift = "未確認" if distribution is None else "、".join(f"{r['id']} {r['state']}" for r in distribution if r["state"] != "一致") or "全件一致"
    lines = [f"ZEYIN Agent {data['version']}  宣言 {declared or '未確認'}  導入 {installed or '未確認'}  "
             + (P.state(version_state) if version_state != "unknown" else "[比較不能]"), f"受付      {'[全体停止中]' if data['closed'] else '開いている'}", f"動作中    {len(active)} 件" + "".join(f"\n  {r['id']}  {P.state(r['phase'])}" for r in active),
             f"承認待ち  {', '.join(approvals) or 'なし'}", f"採否待ち  {waiting or 'なし'}", f"配布      {drift}", f"結果不明  {P('bad', ', '.join(e['id'] for e in pending)) if unknown else 'なし'}", f"監査      {'問題なし' if not data['audit'] else '; '.join(data['audit'])}",
             "見張り    " + ("まだ動いていない" if seen is None else f"{seen['age_min']} 分前" + (P("bad", "（古い。時計が止まっている）") if seen["stale"] else "") + "・" + (P("bad", "失敗 " + ", ".join(seen["bad"])) if seen["bad"] else "失敗なし") + f"・注意 {seen['warns']}"), "",
             table([[n, P.state(c[0]), c[2], ((c[1] or {}).get("expires_at") or "—")[:10], e or "—"] for n, c, e in held], ["席", "搭乗証", "理由", "搭乗期限", "認証期限間近"])]
    return Out(data, text="\n".join(lines))


def cmd_stop(a) -> Out:
    if not a.all and not a.run:
        raise Usage("RUN か --all を付ける")
    got = stop.stop(None if a.all else a.run, now=a.now or a.all)
    try:  # 停止は台帳に頼らない。書けたら残す、だけ
        ledger = Ledger()
        with ledger.tx():
            ledger.event("stop.requested", ref=("run", a.run or "all"), outcome="confirmed" if got["confirmed"] else "accepted", run_id=a.run, principal=policy.principal())
    except Exception:
        got["ledger"] = "停止の記録を台帳に書けなかった（停止そのものは行った）"
    now = a.now or a.all
    code = 70 if now and not got["confirmed"] else 0
    word = "[停止確認]" if got["confirmed"] else "[停止未確認]" if now else "[停止要求]"
    return Out(got, exit=code, outcome="stopped" if got["confirmed"] else "accepted", run_id=a.run, text=f"{word}  残り {got['left'] if got['left'] is not None else '未確認'}  {got['seconds']} 秒  {got['how']}",
               diagnostics=[{"class": "STOP_UNCONFIRMED", "reason": f"残り {got['left']}", "evidence": "cgroup", "next_action": codes()["next"]["STOP_UNCONFIRMED"]}] if code else [])


def owner_only():
    who = policy.principal()
    if who != "owner":
        raise PermissionError(f"本人だけの操作（いまの発端: {who}）")


def cmd_control(a) -> Out:
    owner_only()
    ledger = Ledger()
    if not stop.closed():
        return Out({"closed": False}, text="全体停止にはなっていない")
    if approval.signers().is_file():
        if not a.paper or not a.signature:
            paper = approval.request_strong("stop.release", "all", audit.digest("stop"))
            return Out({"paper": str(paper)}, exit=11, outcome="waiting", text=f"別の端末でこの紙に署名して、--paper と --signature で渡す:\n{paper}")
        body = approval.grant(ledger, "stop.release", "all", principal="owner", request_sha256=audit.digest("stop"), paper=Path(a.paper), signature=Path(a.signature))
        ledger.consume(body["id"])
    elif not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise PermissionError("強い確認の鍵が無い間は、本人の端末からだけ解除できる")
    elif input("全体停止を解除する。よければ「解除」と入力: ").strip() != "解除":
        return Out({"closed": True}, exit=11, outcome="waiting", text="解除しなかった")
    stop.reopen()
    with ledger.tx():
        ledger.event("stop.released", ref=("run", "all"), outcome="released", principal="owner")
    return Out({"closed": False}, outcome="released", text="新しい仕事の受付を開けた")


def cmd_rollback(a) -> Out:
    ledger = Ledger()
    if not a.execute:
        return Out(ledger.status(a.run), outcome="preview", run_id=a.run, text="コピーを閉じ、差分だけを残す。あなたのファイルには触らない。実行は --execute")
    got = engine_run.rollback(ledger, a.run, policy.principal())
    return Out(got, exit=70 if got["original_changed"] else 0, outcome="rolled_back", run_id=a.run, text=f"差分: {got['kept'] or 'なし'}\n元のリポジトリの変化: {got['original_changed'] or 'なし'}")


# --- 合否 ----------------------------------------------------------------------------
def last_candidate(ledger, run_id) -> dict:
    cands = ledger.status(run_id)["candidates"]
    if not cands:
        raise Conflict("候補が無い")
    return ledger.candidate(cands[-1]["id"])


def cmd_history(a) -> Out:
    ledger = Ledger()
    with ledger.tx():
        project = ledger.run(a.run)["project"]
        head = ledger.one("SELECT candidate FROM heads WHERE project=?", (project,))
        current = head["candidate"] if head else None
        rows = []
        for row in ledger.all("SELECT id FROM candidates WHERE run_id=? ORDER BY rowid", (a.run,)):
            c = ledger.candidate(row["id"])
            checks = [{"gate": v["gate"], "result": v["result"], "findings": len(v["findings"])}
                      for v in ledger.verdicts(c["id"])]
            rows.append({**{k: c[k] for k in ("id", "parent", "state", "generation", "sha256")},
                         "current": c["id"] == current, "gates": checks})
    lines = [[str(c["generation"]), c["id"], c["parent"] or "—", P.state(c["state"]),
              " ".join(f"{g['gate']}={g['result']}({g['findings']})" for g in c["gates"]) or "—"] for c in rows]
    text = f"{project}  現在の採用版  {current or 'なし'}\n"
    text += table(lines, ["世代", "候補", "親", "状態", "判定（指摘数）"]) if rows else "候補なし"
    return Out({"project": project, "head": current, "candidates": rows}, run_id=a.run, text=text)


def cmd_gate(a) -> Out:
    ledger = Ledger()
    c = last_candidate(ledger, a.run)
    rows = ledger.verdicts(c["id"])
    lines = [f"候補 {c['id']}  {P.state(c['state'])}"]
    for v in rows:
        lines.append(f"{v['gate']}  {P.state(v['result'])}  判定: {v['judge']['name']}")
        lines += [f"    {f['severity']}  {f['where']}  {f['why']}\n      原文: {f['quote'][:160]}" for f in v["findings"]]
    return Out({"candidate": c["id"], "state": c["state"], "verdicts": rows}, run_id=a.run, text="\n".join(lines))


def cmd_verify(a) -> Out:
    got = engine_run.verify(Ledger(), a.run)
    return Out(got, exit=got["exit"], outcome=got["result"], run_id=a.run, text=f"{P.state(got['result'])}  {got['why']}\n" + table([[g["gate"], P.state(g["result"]), P.state(g["recorded"])] for g in got["gates"]], ["ゲート", "いま", "記録"]))


def cmd_standards(a) -> Out:
    from ..govern import standards
    if a.what == "judge":
        from datetime import datetime
        from ..cockpit import judge
        if not a.samples or not a.out:
            raise Usage("--samples 標本20件の置き場 --out 判定表 が要る")
        name = a.seat or config()["seats"].get("reviewer")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        got = judge.run(Ledger(), Path(a.samples), name, Path(a.out), keep=home() / "state/calibration" / stamp, execute=a.execute)
        if got["did"] == "preview":
            text = f"予行です。{name} に標本{got['samples']}件（{got['bytes']} バイト）を1回で判定させる。流すには --execute（利用枠を1回使う）"
        else:
            text = f"{name}（{got['model'] or 'モデル名なし'}）の判定: 不合格 {got['rejects']}/{got['samples']}。{got['out']}"
        return Out(got, outcome="preview" if got["did"] == "preview" else "judged", text=text)
    if a.what == "calibrate":
        if not a.file or not a.rounds:
            raise Usage("--file 本人の判定 --rounds 1回目 2回目 が要る")
        sheets = [standards.read(Path(p)) for p in (a.file, *a.rounds)]
        if a.samples:
            from ..cockpit import judge
            sheets[0] = judge.by_hash(Path(a.samples), sheets[0])
        if a.execute:
            owner_only()
            result = standards.record_calibration(Ledger(), *sheets, policy.principal())
        else:
            result = standards.calibrate(*sheets)
        rows = [[i, r["errors"], r["fatal_misses"]] for i, r in enumerate(result["rounds"], 1)]
        return Out(result, exit=0 if result["ok"] else 1, outcome="pass" if result["ok"] else "fail",
                   text=table(rows, ["回", "誤り", "致命的見逃し"]) + f"\n判定のぶれ {result['disagreements']} 件。審査権限は本人のまま")
    ledger = Ledger()
    if a.what == "confirm":
        owner_only()
        if not a.file or not a.execute:
            raise Usage("確定は --file 判定表 --execute を指定する")
        got = standards.confirm(ledger, standards.read(Path(a.file)), policy.principal())
    else:
        got = standards.catalogue(ledger)
    lines = [[r["id"], r["severity"], r["status"], r["text"]] for r in got["rules"]]
    return Out(got, text=("本人の確定済み" if got["confirmed"] else "提案・未確定") + "  " + got["version"]
               + "\n" + table(lines, ["基準", "重大度", "状態", "本文"]))


def cmd_review(a) -> Out:
    ledger = Ledger()
    c = last_candidate(ledger, a.run)
    rules = decisions.checklist(c, ledger)
    if a.passing or a.fail or a.candidate:
        owner_only()
        if a.candidate != c["id"]:
            raise Usage("表示した候補の番号を --candidate に付ける")
        record = decisions.review(ledger, a.run, a.candidate, a.passing, a.fail, principal=policy.principal())
        ledger.export(a.run, engine_run.folder(a.run))
        ok = record["result"] == "pass"
        return Out(record, exit=0 if ok else 1, outcome=record["result"], run_id=a.run,
                   text=f"G3  {a.candidate}  {P.state(record['result'])}",
                   next=[{"command": name, "args": [a.run]} for name in ("accept", "reject")] if ok else [])
    record = ledger.review(c["id"])
    marks = record["marks"] if record else {}
    rows = [[r["id"], r["severity"] + ("" if r["severity_confirmed"] else " (案)"), P.state(marks[r["id"]]) if r["id"] in marks else "未審査", r["text"]] for r in rules]
    artifact = engine_run.folder(a.run) / "candidates" / c["id"] / c["body"]["file"]
    lines = [f"G3  {c['id']}  {P.state(c['state'])}", f"成果物  {artifact}", f"SHA-256  {c['body']['content_sha256']}",
             table(rows, ["条文", "重大度", "本人判定", "基準"])]
    if record and record["rules"] != audit.digest(rules):
        lines.append("審査時と基準が違う。再提出が必要")
    if not record and c["state"] == "passed":
        lines.append(f"各条文を一度ずつ指定  zeyin review {a.run} --candidate {c['id']} --pass ID ... [--fail ID ...]")
    return Out({"candidate": c["id"], "state": c["state"], "artifact": str(artifact), "sha256": c["body"]["content_sha256"],
                "standards": rules, "review": record}, run_id=a.run, text="\n".join(lines))


def cmd_accept(a) -> Out:
    owner_only()
    ledger = Ledger()
    c = last_candidate(ledger, a.run)
    if a.branch and c["body"]["kind"] != "coding":
        raise Usage("--branch はコードの候補だけに使える")
    decisions.require_review(ledger, c)
    again = engine_run.verify(ledger, a.run)
    if again["result"] != "pass":
        return Out(again, exit=again["exit"], outcome="refused", run_id=a.run, text=f"採用しない。証拠から計算し直すと {P.state(again['result'])}: {again['why']}")
    if again["candidate"] != c["id"]:
        raise Usage("再検証中に候補が替わった。history で確認してからやり直す")
    ledger.adopt(c["id"], effect={"target": "git.branch"} if a.branch else None)
    s = ledger.status(a.run)
    if a.branch:
        eid = s["effects"][-1]["id"]
        engine_run.apply_effect(ledger, eid, principal="owner")
        s = ledger.status(a.run)
    ledger.export(a.run, engine_run.folder(a.run))
    return Out(s, outcome="adopted", run_id=a.run, text=f"採用した: {c['id']}" + (f"\n枝: zeyin/{c['id']}  {P.state(s['effects'][-1]['state'])}" if a.branch else "\n反映は未申請（--branch で、採用した変更の枝を作れる）"))


def cmd_reject(a) -> Out:
    owner_only()
    ledger = Ledger()
    c = last_candidate(ledger, a.run)
    ledger.reject(c["id"], reason=a.why or "")
    ledger.export(a.run, engine_run.folder(a.run))
    return Out({"candidate": c["id"], "why": a.why}, outcome="rejected", run_id=a.run, text=f"却下した: {c['id']}\nこの判断を規則にするなら: zeyin rule propose")


def cmd_rule(a) -> Out:
    if a.what == "list":
        rows = json.loads((home() / "rules.json").read_text(encoding="utf-8")) if (home() / "rules.json").exists() else []
        return Out(rows, text=table([[r["id"], r["status"], r["domain"], r["scope"], r["why"]] for r in rows], ["規則", "状態", "領域", "範囲", "理由"]) if rows else "規則は無い")
    if a.what == "propose":
        rule = gates.save_rule(gates.propose_rule(a.id, a.domain, a.scope, a.pattern, a.why or "本人の却下", a.fail or [], a.passing or []))
        return Out(rule, outcome="draft", text=f"下書き: {rule['id']}。確定は zeyin rule confirm {rule['id']}")
    owner_only()
    rows = json.loads((home() / "rules.json").read_text(encoding="utf-8")) if (home() / "rules.json").exists() else []
    rule = next((r for r in rows if r["id"] == a.id), None)
    if not rule:
        raise KeyError(f"規則が無い: {a.id}")
    if a.what == "off":
        return Out(gates.save_rule({**rule, "status": "retired"}), outcome="retired", text=f"止めた: {a.id}")
    ledger = Ledger()
    history = []
    for c in ledger.all("SELECT id,run_id FROM candidates WHERE state IN ('passed','adopted')"):
        cand = ledger.candidate(c["id"])
        path = engine_run.folder(c["run_id"]) / "candidates" / c["id"] / cand["body"]["file"]
        if cand["body"]["kind"] == rule["domain"] and path.is_file():
            history.append((c["id"], path.read_text(encoding="utf-8", errors="replace")))
    got = gates.save_rule(rule, activate_by="owner", history=history)
    with ledger.tx():
        ledger.event("governance.changed", ref=("rule", a.id, audit.digest(got)), outcome="active", principal="owner")
    return Out({**got, "checked_against": len(history)}, outcome="active", text=f"確定した: {a.id}（過去の合格 {len(history)} 件に当てて、巻き添え 0）")


# --- 承認・反映 -------------------------------------------------------------------------
def cmd_approval(a) -> Out:
    ledger = Ledger()
    if a.what == "revoke":
        owner_only()
        ledger.revoke(a.id)
        return Out({"id": a.id}, outcome="revoked", text=f"取り消した: {a.id}")
    rows = ledger.approvals(include_dead=True)
    if a.what == "show":
        rows = [r for r in rows if r["id"] == a.id]
        if not rows:
            raise KeyError(f"承認が無い: {a.id}")
    return Out(rows, text=table([[r["id"], r["action"], r["scope"], "常設" if r["standing"] else f"残り{r['uses_left']}", r["expires_at"][:16]] for r in rows], ["承認", "行為", "対象", "回数", "期限"]) if rows else "承認は無い")


def cmd_approve(a) -> Out:
    owner_only()
    ledger = Ledger()
    if a.run:  # この run が待っている、外部の席への送信をまとめて許す
        from ..cockpit import seats
        where = engine_run.folder(a.run)
        task, planned = (json.loads((where / n).read_text(encoding="utf-8")) for n in ("task.json", "plan.json"))
        scopes = []
        for s in planned["stages"]:
            seat = seats.get(s["seat"])
            if engine_run.decide_share(seat, planned["domain"], "owner", planned["profile"], task, ledger)["decision"] == "ask":
                scopes.append(engine_run.share_scope(seat, planned["domain"], "writing" if planned["domain"] == "writing" else "internal"))
        made = [approval.grant(ledger, "provider.share", s, principal="owner", proof=a.proof or "", standing=True) for s in dict.fromkeys(scopes)]
        return Out(made, outcome="granted", run_id=a.run, text="\n".join(f"許した: {m['scope']}（{limits()['standing_approval_days']}日）" for m in made) or "待っている許可は無い", next=[{"command": "run resume", "args": [a.run, "--execute"]}])
    if not a.action or not a.scope:
        raise Usage("RUN か、--action と --scope を付ける")
    if approval.tier(a.action) == 3 and not a.signature:
        paper = approval.request_strong(a.action, a.scope, a.sha256 or "")
        return Out({"paper": str(paper)}, exit=11, outcome="waiting", text=f"段3の操作。別の端末でこの紙に署名して、--paper と --signature で渡す:\n{paper}\n署名: ssh-keygen -Y sign -f <鍵> -n {approval.NAMESPACE} {paper.name}")
    body = approval.grant(ledger, a.action, a.scope, principal="owner", request_sha256=a.sha256, proof=a.proof or "", standing=a.standing,
                          paper=Path(a.paper) if a.paper else None, signature=Path(a.signature) if a.signature else None)
    return Out(body, outcome="granted", text=f"承認 {body['id']}: {body['action']} → {body['scope']}（{body['expires_at'][:16]} まで）")


def cmd_effect(a) -> Out:
    ledger = Ledger()
    if a.what == "reconcile":
        state = engine_run.reconcile(ledger, a.id)
    elif a.what == "apply":
        owner_only()
        state = engine_run.apply_effect(ledger, a.id, principal="owner")
    e = ledger.effect(a.id)
    return Out({k: e[k] for k in ("id", "run_id", "candidate", "target", "state")}, exit=70 if e["state"] == "unknown" else 0, run_id=e["run_id"], text=f"{e['id']}  {e['target']}  {P.state(e['state'])}")


# --- 席・パケット・記憶 --------------------------------------------------------------------
def cmd_seat(a) -> Out:
    from ..cockpit import probe, seats
    if a.what == "list":
        rows = []
        for n, s in seats.all_seats().items():
            c = seats.card(s)
            rows.append({"seat": n, "binary": bool(s["host"]["binary"]) and os.path.exists(os.path.expanduser(s["host"]["binary"])), "model": s["pilot"]["model"], "family": s["pilot"]["family"], "card": c[0],
                         "capabilities": engine_run._capabilities(s, c[1]) if c[0] != "none" else [], "why": c[2], "expires": s["auth"]["expires"]})
        return Out(rows, text=table([[r["seat"], "ある" if r["binary"] else "無い", r["model"], r["family"], P.state(r["card"]), ",".join(r["capabilities"]) or "—", r["expires"]] for r in rows], ["席", "実体", "モデル", "系統", "搭乗証", "確かめた能力", "認証の期限"]))
    if not a.seat:
        raise Usage("席の名前を付ける")
    seat = seats.get(a.seat)
    if a.what == "card":
        status, held, why = seats.card(seat)
        return Out({"status": status, "card": held, "why": why}, exit=0 if status != "none" else 10, text=f"{a.seat}  {P.state(status)}  {why}" + ("\n" + table([[t["id"], P.state(t["result"]), t["evidence"]] for t in held["tests"]]) if held else ""))
    got = probe.run(Ledger(), a.seat, execute=a.execute, write=a.write, plan=a.plan, research=a.research, assets=a.assets, keep=home() / "state/probes" if a.execute else None)
    failed = [t for t in got["tests"] if t["result"] == "fail"]
    text = table([[t["id"], P.state(t["result"]), t["evidence"]] for t in got["tests"]], ["試験", "結果", "証拠"])
    after = "\n\n席を呼んで確かめるには --execute（読む・欠けた依頼・止める・時間切れで4回、--write・--plan・--research・--assets は各1回追加。止める2回は数秒で止める）"
    if a.execute:
        after = "\n\n落ちたので、前の搭乗証を取り下げた（名前を変えて残した）。直してから probe をやり直す" if got.get("withdrawn") else ""
    return Out(got, exit=1 if failed else 0, outcome="probed" if a.execute else "preview", text=text + after)


def cmd_packet(a) -> Out:
    from ..cockpit import packet
    folder = home() / "packets"
    if a.what == "import":
        request, text = packet.import_reply(folder, sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8"))
        out = folder / f"reply-{request['packet_sha256'][:12]}.md"
        out.write_text(text, encoding="utf-8")
        return Out({"run_id": request["run_id"], "stage_id": request["stage_id"], "saved": str(out), "trust": "未信頼の候補"}, outcome="imported", run_id=request["run_id"], text=f"受け取った（未信頼の候補）: {out}")
    goal = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
    parts = [packet.discipline(), packet.role(a.role), packet.standards(a.domain), packet.part("task", "依頼", goal, "writing" if a.domain == "writing" else "internal", "owner")]
    request, data = packet.build(parts, run_id=a.run or "R-web", stage_id="web", role_name=a.role, seat="web", level="L0", domain=a.domain, writable=[], wall_s=1, form=a.form, secrets=secret_values(dict(os.environ)))
    out = packet.export(request, data, folder)
    return Out({"file": str(out), "sha256": request["packet_sha256"]}, outcome="exported", text=f"書き出した: {out}\nウェブの席に貼り、返答を zeyin packet import --file … で戻す")


def cmd_brain(a) -> Out:
    from ..brain import store
    need = lambda: a.domain or (_ for _ in ()).throw(Usage("--domain coding か writing を付ける"))
    if a.what == "query":
        got = store.query(need(), a.terms, work=a.work, branch=a.branch, at=a.at)
        return Out(got, exit=2 if got["unavailable"] and not got["picked"] else 0, outcome="read", text=f"[{got['state']}]  候補 {got['candidates']} 件\n" + "\n".join(f"{p['n']:>2}. {p['key']}\n    {p['text'][:200]}" for p in got["picked"]) + "".join(f"\n{P('bad', u)}" for u in got["unavailable"]))
    if a.what == "stats":
        rows = [{"domain": d, **r} for d in store.DOMAINS for r in store.stats(d)]
        return Out(rows, text=table([[r["domain"], r["name"], r["kind"], r["pages"] if r["pages"] is not None else "測れない"] for r in rows], ["領域", "口", "種類", "頁"]))
    if a.what == "canary":
        rows = [store.canary(d) for d in store.DOMAINS]
        ok = all(r["pass"] for r in rows)
        return Out(rows, exit=0 if ok else 1, text=table([[r["domain"], r["own"], r["other"], P.state("pass" if r["pass"] else "fail")] for r in rows], ["領域", "自分の側", "反対の側", "結果"]))
    if a.what == "inbox":
        rows = store.inbox()
        return Out(rows, text=table([[r["note"]["id"], r["note"]["domain"], r["note"]["kind"], r["note"]["body"][:60]] for r in rows], ["候補", "領域", "種類", "中身"]) if rows else "候補箱は空")
    ledger = Ledger()
    if a.what == "propose":
        if not (a.body and a.source and a.quote):
            raise Usage("--body・--source・--quote が要る")
        note = store.propose(ledger, need(), a.kind, a.body, {"ref": a.source, "quote": a.quote}, policy.principal(), {"work": a.work, "branch": a.branch, "at": a.at})
        return Out(note, outcome="candidate", text=f"候補箱に入れた: {note['id']}")
    if a.what == "review":
        if not a.terms or not (a.yes or a.no):
            raise Usage("候補の番号と、--yes か --no を付ける")
        note = store.review(ledger, a.terms[0], a.yes, principal=policy.principal())
        return Out(note, outcome=note["status"], text=f"{note['id']}: {'覚えた' if a.yes else '捨てた'}")
    got = store.export(need(), Path(a.to).expanduser() if a.to else home() / "dist" / f"brain-{a.domain}")
    return Out(got, outcome="exported", text=f"{got['files']} 件 → {got['to']}")


# --- 供給・点検 ----------------------------------------------------------------------------
def cmd_catalog(a) -> Out:
    from ..supply import catalog
    if a.what == "build":
        got = catalog.build()
        return Out(got, outcome="built", text=f"{got['assets']} 件  {'書き直した' if got['changed'] else '差分 0'}")
    if a.what == "skills":
        source = Path(a.source or config().get("skills") or "~/.claude/skills").expanduser()
        got = catalog.lock_skills(source) if a.lock else {k: v for k, v in catalog.skills(source).items() if k != "now"}
        return Out(got, exit=0 if a.lock or not (got["added"] or got["removed"] or got["changed"]) else 1, text=f"{got['source']}  {got['count']} 件\n増えた {len(got['added'])}・消えた {len(got['removed'])}・変わった {len(got['changed'])}")
    problems = catalog.check()
    return Out({"problems": problems, "undecided": catalog.undecided()}, exit=1 if problems else 0, text="\n".join(problems) or f"問題なし（公開区分が未決定 {len(catalog.undecided())} 件）")


def cmd_dist(a) -> Out:
    from ..supply import dist
    if a.what == "build":
        base = Path(a.source).expanduser()
        got = dist.build(a.target, [p.parent for p in base.glob("*/SKILL.md")] if not (base / "SKILL.md").exists() else [base], vessel=a.vessel, split=a.split)
        return Out(got, outcome="built", text=f"{got['skills']} 件  束 {got['bundle_id'][:16]}\n{got['folder']}")
    if a.what == "receipt":
        got = dist.receipt(Ledger(), a.target, a.bundle, sys.stdin.read())
        return Out(got, exit=0 if got["state"] == "受領" else 2, text=f"{a.target}: {got['state']}")
    if a.what == "deliver":
        if not a.target:
            raise Usage("配る先を --target に付ける")
        pre = dist.deliver(a.target)
        approve = f"zeyin approve --action dist.deliver --scope {a.target} --sha256 {pre['plan_digest']} --proof \"<どこで許したか>\""
        text = f"足す {len(pre['add'])}・置き換える {len(pre['replace'])}・検査で止めた {len(pre['blocked'])}・余分（消さない） {len(pre['extra'])}"
        text += "".join(f"\n{P('bad', '止めた')}  {b['name']}（{'・'.join(b['kinds'])} {b['count']} 件）" for b in pre["blocked"][:40])
        if pre["extra"]:
            text += f"\n余分: {', '.join(pre['extra'])}"
        text += f"\n番号  {pre['plan_digest']}"
        if not a.execute:
            return Out(pre, outcome="preview", text=text + f"\n\n予行です。配るのは本人の承認のあと（R-022）。承認: {approve}\n配る: zeyin dist deliver --target {a.target} --execute")
        if not pre["add"] and not pre["replace"]:
            return Out(pre, outcome="ok", text=text + "\n\n配る物なし")
        gate = dist_gate(a.target, pre["plan_digest"])
        if gate["authority"]["decision"] == "ask":
            return Out(pre, exit=11, outcome="waiting", text=text + f"\n\n本人の承認が要る（{gate['authority']['rule']}: 配布先を書き換える）。何も配っていない。\n本人の端末で: {approve}",
                       diagnostics=[{"class": "POLICY_DENIED", "reason": "dist.deliver は承認が要る", "evidence": gate["authority"]["rule"], "next_action": approve}])
        got = dist.deliver(a.target, execute=True, expect=pre["plan_digest"])
        ledger = Ledger()
        if gate["authority"]["approval"]:
            ledger.consume(gate["authority"]["approval"])
        machine_event(gate, ("dist", f"{a.target}/{got['id']}", pre["plan_digest"]), "failed" if got["failed"] else "delivered")
        got["after"] = dist.check(a.target)["rows"][0]
        text += f"\n\n配った {len(got['done'])} 件（承認 {gate['authority']['approval']}）。記録: {got['id']}（戻す: zeyin dist rollback {got['id']} --execute）" + (f"\n{P('bad', '止まった')}: {got['failed']['name']} {got['failed']['why']}" if got["failed"] else "")
        return Out(got, exit=70 if got["failed"] else 0, outcome="failed" if got["failed"] else "delivered", text=text)
    if a.what == "rollback":
        if not a.id or not a.execute:
            raise Usage("戻す記録の番号と --execute を付ける")
        gate = machine_gate("配布を戻すこと")
        got = dist.undeliver(a.id)
        machine_event(gate, ("dist", f"{got['target']}/{a.id}", audit.digest(got)), "rolled_back")
        return Out(got, exit=0 if not got["changed_since"] else 1, outcome="rolled_back", text=f"戻した {len(got['restored'])}・配ったあとに変わっていて触らなかった {len(got['changed_since'])}")
    if a.what == "check":
        got = dist.check(a.target)
        text = table([[r["id"], P.state(r["state"]) if r["state"] in ("一致", "対象外") else P("bad", r["state"]), r["why"]] for r in got["rows"]], ["配布先", "照合", ""])
        return Out(got, exit=0 if got["ok"] else 1, outcome="pass" if got["ok"] else "fail", text=text + "\n\n配ってはいない。照合の結果は zeyin dist status に出る")
    if a.what == "status":
        got = dist.status()
        text = table([[r["id"], r["name"], r["delivery"] or "—", r["bundle"] or "—", P.state(r["state"]) if r["state"] in ("一致", "受領") else P("bad", r["state"]), r["why"]] for r in got["rows"]],
                     ["配布先", "名前", "配り方", "束", "状態", ""])
        text += f"\n\n埋まっていない: {', '.join(got['open'])}" if got["open"] else "\n\n全部の配布先に状態がある"
        return Out(got, exit=0 if got["ok"] else 1, outcome="pass" if got["ok"] else "fail", text=text)
    got = dist.verify(Path(a.source).expanduser(), Path(a.deployed).expanduser() if a.deployed else None)
    if a.target:
        got["noted"] = dist.note(a.target, got)
    return Out(got, exit=1 if got["states"]["不一致"] else 2 if got["states"]["照合不能"] else 0, text="  ".join(f"{k} {v}" for k, v in got["states"].items()))


def machine_gate(what: str, action: str = "machine.install") -> dict:
    """作業環境を変える前の判定（R-043・R-044。常駐を起こすだけなら machine.service と R-045）。断られたら何も変えない。"""
    from ..engine.run import load
    who = policy.principal()
    d = policy.decide(load("governance/policy.yaml"), {"action": action, "principal": who, "profile": "machine"})
    if d["decision"] != "allow":
        raise PermissionError(f"{what} は断られた（{d['rule']}: {d['why']}。いまの発端: {who}）")
    return {"principal": who, "authority": {"decision": d["decision"], "rule": d["rule"], "approval": d["approval"]}}


def dist_gate(target: str, digest: str) -> dict:
    """配布先を書き換える前の判定（R-022 は承認が要る）。承認があれば、その番号を返す。断られたら何も変えない。"""
    from datetime import datetime
    from ..engine.run import load
    who = policy.principal()
    d = policy.decide(load("governance/policy.yaml"), {"action": "dist.deliver", "principal": who, "profile": "release", "scope": target, "request_sha256": digest},
                      approvals=Ledger().approvals(), now=datetime.now().astimezone())
    if d["decision"] == "deny":
        raise PermissionError(f"配布は断られた（{d['rule']}: {d['why']}。いまの発端: {who}）")
    return {"principal": who, "authority": {"decision": d["decision"], "rule": d["rule"], "approval": d["approval"]}}


def last_boot_digest(ledger) -> str | None:
    """台帳に残る、起動時の単位の最後の書き込み（または書き戻し）の番号。外したあとなら無い。"""
    for event in reversed(ledger.events()):
        thing = event.get("object") or {}
        if event.get("type") == "machine.changed" and thing.get("kind") == "service" and thing.get("ref") == "boot-units":
            return thing.get("sha256") if event.get("outcome") in ("written", "restored") else None
    return None


def machine_event(gate: dict, ref: tuple, outcome: str) -> None:
    ledger = Ledger()
    with ledger.tx():
        ledger.event("machine.changed", ref=ref, outcome=outcome, principal=gate["principal"], authority=gate["authority"])


def cmd_env(a) -> Out:
    from ..supply import env
    if a.what in ("plan", "verify"):
        got = env.plan(a.only) if a.what == "plan" else env.verify(a.only)
        rows = [[t["id"], t["want"], ", ".join(b["version"] or "—" for b in t["bins"]), P.state(t["state"]), t["role"]] for t in got["tools"]] + [[s["id"], f"{s['at_least']} 以上", s["version"], P.state(s["state"]), "土台"] for s in got["system"]]
        text = table(rows, ["道具", "目録の版", "いまの版", "状態", "役目"])
        if a.what == "verify":
            return Out(got, exit=0 if got["ok"] else 1, outcome="pass" if got["ok"] else "fail", text=text + (f"\n\n必須の不足: {', '.join(got['bad'])}" if got["bad"] else "\n\n必須はそろっている") + (f"\n任意で無い物: {', '.join(got['optional_missing'])}" if got["optional_missing"] else ""))
        text += f"\n\n入れる物  {', '.join(x['id'] + ' ' + x['version'] for x in got['actions']) or 'なし'}" + "".join(f"\n入れられない  {b['id']}: {b['why']}" for b in got["blocked"]) + f"\n番号      {P('op', got['plan_digest'])}"
        return Out(got, outcome="preview", text=text, next=[{"command": "env apply", "args": ["--expect-plan", got["plan_digest"], "--execute"]}] if got["actions"] else [])
    if a.what == "service" and a.boot:
        from ..supply import services
        # PATH の zeyin は旧い起動子のことがある。いま動いている環境（install.sh の venv）の zeyin だけを単位に書く
        zeyin = shutil.which("zeyin", path=str(Path(sys.executable).parent))
        if not zeyin:
            raise Usage(f"{Path(sys.executable).parent} に zeyin が無い。install.sh で入れた zeyin から呼ぶ")
        gate = machine_gate("起動時の単位") if a.execute else None
        got = services.boot(zeyin, execute=a.execute, remove=a.remove)
        if gate and got["did"] in ("written", "removed"):
            machine_event(gate, ("service", "boot-units", audit.digest(got["text"] or "")), got["did"])
        names = "\n".join(f"  {r['unit']:<26} {dict(same='そのまま', write='書いて有効にする', remove='外す')[r['change']]}" for r in got["units"])
        text = {"nothing": "起動時の単位は、もうこの中身", "written": "書いて有効にした（見張りの時計も動かした）", "removed": "外した",
                "preview": "予行です。実行するには --execute"}[got["did"]] + "\n" + names
        if got.get("forgets"):
            from ..engine.paths import home
            got["boot_hook"] = f"HOME={Path.home()} ZEYIN_HOME={home()} ZEYIN_PRINCIPAL=scheduler {zeyin} env service --execute --plain"
            text += (f"\n{P('wait', '[注意]')} この機械は再起動で単位を忘れる（{got['forgets']}）。起動時に必ず動く仕組みから次の1行を呼ぶと、"
                     f"常駐を起こし、単位を記録どおりに戻す（中身が台帳の番号と合うときだけ）:\n  {got['boot_hook']}")
        return Out(got, outcome={"preview": "preview", "nothing": "ok"}.get(got["did"], got["did"]), text=(got["text"] or "") + "\n" + text)
    if a.what == "service":
        from ..supply import services
        gate = machine_gate("常駐の起こし直し", "machine.service") if a.execute else None
        diagnostics, after = [], []
        # 再起動で /etc を忘れる機械では、起動時の単位も消える。記録どおりの中身で、台帳の番号と合うときだけ書き戻す。
        # 常駐より先に戻す：単位があれば、常駐は単位を通して起こす（呼んだ端末が片付けられても残る）
        saved = services.saved()
        lost = services.drift(saved) if saved else []
        boot = {"lost": lost, "restored": [], "refused": None}
        if lost and a.execute:
            actual = services.content_digest(saved)  # 記録の自己申告（sha256 欄）は信じない
            if last_boot_digest(Ledger()) == actual:
                boot["restored"] = services.restore(saved)
                machine_event(gate, ("service", "boot-units", actual), "restored")
                after.append(f"起動時の単位を記録どおりに戻した: {', '.join(lost)}")
            else:
                boot["refused"] = "記録の中身が、台帳に残る最後の書き込みと合わない"
                after.append(f"{P('bad', '[失敗]')} 起動時の単位が消えているが、記録が台帳と合わないので戻さない: {', '.join(lost)}")
                diagnostics.append({"class": "CONTRACT_VIOLATION", "reason": boot["refused"], "evidence": "state/env/boot.json", "next_action": "zeyin env service --boot"})
        elif lost:
            after.append(f"起動時の単位が消えている: {', '.join(lost)}（--execute で記録どおりに戻す）")
        got = services.ensure(execute=a.execute)
        got["boot"] = boot
        if gate and got["did"] == "started":
            machine_event(gate, ("service", "pueued", audit.digest(got["after"])), "started")
        b = got["before"]
        text = f"pueued  {b['state']}  pid {b['pid'] or '—'}  ソケット {'繋がる' if b['listening'] else '繋がらない'}  待ちの仕事 {b['waiting']}"
        if got["did"] == "preview":
            text += f"\n予行です。片付ける: {', '.join(got['would_remove']) or 'なし'}\n起こすには: zeyin env service --execute（{got['would_start']}）"
            diagnostics.insert(0, {"class": "SPAWN_FAILED", "reason": "pueued が動いていない", "evidence": "socket", "next_action": "zeyin env service --execute"})
        elif got["did"] == "started":
            text += f"\n片付けた: {', '.join(got['removed']) or 'なし'}\n起こした: pid {got['after']['pid']}（{got['via']}）"
        text += "".join("\n" + line for line in after)
        bad = got["did"] not in ("nothing", "started") or (lost and not boot["restored"])
        return Out(got, exit=1 if bad else 0, outcome={"nothing": "ok", "started": "started"}.get(got["did"], "preview") if not boot["restored"] else "restored", text=text,
                   diagnostics=diagnostics)
    if a.what == "rebuild":
        from ..supply import rebuild
        gate = machine_gate("機械の作り直し") if a.execute else None
        change = (lambda ref, outcome: machine_event(gate, ref, outcome)) if gate else (lambda *x: None)
        got = rebuild.rebuild(execute=a.execute, say=lambda s: print(s, file=sys.stderr), on_change=change)
        if gate:
            machine_event(gate, ("rebuild", got["journal"] or "-", audit.digest(got["rows"])), "rebuilt" if got["ok"] else "failed")
        mark = {"ok": P.state("ok"), "done": P.state("ok"), "fail": P("bad", "不合格"), "warn": "注意", "skip": "なし", "would": "予行"}
        text = table([[r["step"], mark.get(r["state"], r["state"]), r["detail"]] for r in got["rows"]], ["段", "結果", ""])
        if got["stopped_at"]:
            text += f"\n\n{P('bad', '止まった')}: {got['stopped_at']}" + (f"\n戻す: {got['rollback']}" if got["rollback"] else "")
        elif not a.execute:
            text += "\n\n予行です。作り直すには: zeyin env rebuild --execute"
        else:
            text += f"\n\n作り直した: {got['home']}" + (f"\n戻す: {got['rollback']}" if got["rollback"] else "")
        failed = bool(got["stopped_at"])
        return Out(got, exit=(70 if a.execute and got["journal"] and got["stopped_at"] == "apply" else 1) if failed else 0,
                   outcome="failed" if failed else "rebuilt" if a.execute else "preview", text=text,
                   diagnostics=[{"class": got["class"], "reason": f"{got['stopped_at']} で止まった", "evidence": got["rows"][-1]["detail"][:300],
                                 "next_action": got["rollback"] or "表の理由を直して zeyin env rebuild をやり直す"}] if failed else [])
    if a.what == "capture":
        gate = machine_gate("目録への書き込み") if a.execute else None
        got = env.capture(keep=a.keep, execute=a.execute)
        if gate:
            machine_event(gate, ("environment", "capture", audit.digest(got["captured"])), "captured")
        rows = [[r["id"], r["method"], r.get("version") or "（ハッシュ）", ", ".join(b["name"] for b in r["bin"]), r.get("note", "")] for r in got["captured"]]
        tail = (f"\n\n{got['file']} に足した: {', '.join(got['added']) or 'なし（全部書いてある）'}" + (f"\n保管庫へ写した: {got['kept']} 件" if got["kept"] else "")) if got["written"] else \
            f"\n\n予行です。書くには: zeyin env capture{' --keep' if a.keep else ''} --execute"
        bad = "".join(f"\n{P('bad', '壊れた起動子')}  {b['name']} → {b['to']}（{b['why']}）" for b in got["broken"])
        return Out(got, exit=1 if got["broken"] else 0, outcome="captured" if got["written"] else "preview",
                   text=table(rows, ["道具", "入れ方", "版", "起動子", "メモ"]) + bad + tail,
                   diagnostics=[{"class": "SPAWN_FAILED", "reason": f"{b['name']} → {b['to']}", "evidence": "readlink", "next_action": "入れ直すか、起動子を外す"} for b in got["broken"]])
    if a.what == "rollback":
        if not a.id or not a.execute:
            raise Usage("戻す記録の番号と --execute を付ける")
        gate = machine_gate("作業環境を戻すこと")
        got = env.rollback(a.id, environment_only=True)
        machine_event(gate, ("environment", a.id, audit.digest(got)), "rolled_back")
        return Out(got, exit=0 if not got["changed_since"] else 1, outcome="rolled_back", text=f"戻した {len(got['restored'])}・替えたあとに変わっていて触らなかった {len(got['changed_since'])}")
    if not a.execute or not a.expect_plan:
        raise Usage("入れるには --execute と、env plan で出た番号を --expect-plan に付ける")
    gate = machine_gate("道具を入れること")
    got = env.apply(a.expect_plan, a.only, say=lambda s: print(s, file=sys.stderr))
    machine_event(gate, ("environment", got["id"], a.expect_plan), "failed" if got["failed"] else "applied")
    return Out(got, exit=0 if not got["failed"] else 70, outcome="applied" if not got["failed"] else "failed", text=f"入れた: {', '.join(got['done']) or 'なし'}\n記録: {got['id']}（戻す: zeyin env rollback {got['id']} --execute）" + (f"\n{P('bad', '止まった')}: {got['failed']['id']} {got['failed']['why']}" if got["failed"] else ""))


def _cutover_clear(ledger):
    if not stop.closed():
        raise PermissionError("起動子を替える前に、全体停止で新規受付を閉じる")
    if ledger.one("SELECT id FROM runs WHERE state IN ('running','judging') LIMIT 1"):
        raise PermissionError("実行中の仕事があるため切り替えられない")
    if stop.groups() or stop.unwatched():
        raise PermissionError("子プロセスの停止を確認できない")


def cmd_launchers(a) -> Out:
    from ..supply import env, launchers
    restoring = a.what == "restore"
    if restoring:
        if not a.id or not a.execute:
            raise Usage("戻す記録の番号と --execute を付ける")
        owner_only()
        record = env.read_journal(a.id)
        if record.get("kind") == "environment" or any(Path(s["link"]).parent != env.bin_dir() for s in record["swaps"]):
            raise Usage("この入口の起動子の記録ではない")
        scope, target = "launchers.restore/" + a.id, audit.digest(record)
    else:
        p = launchers.plan()
        if a.what == "plan" or not a.execute:
            return Out(p, outcome="preview", text=table([[r["name"], r["from"], r["to"], "替える" if r["change"] else "そのまま"] for r in p["rows"]], ["起動子", "いま", "行き先", ""]) + f"\n番号  {p['plan_digest']}")
        owner_only()
        scope, target = "launchers.switch", p["plan_digest"]
        if a.expect_plan != target:
            raise Usage("予行の番号と --expect-plan が一致しない")
    ledger = Ledger()
    _cutover_clear(ledger)
    if not a.paper or not a.signature:
        paper = approval.request_strong("governance.edit", scope, target)
        return Out({"paper": str(paper), "scope": scope, "digest": target}, exit=11, outcome="waiting",
                   text=f"別の端末で署名し、同じ命令に --paper と --signature を付ける\n{paper}")
    body = approval.grant(ledger, "governance.edit", scope, principal="owner", request_sha256=target,
                          paper=Path(a.paper), signature=Path(a.signature))
    ledger.consume(body["id"])
    with ledger.tx():
        _cutover_clear(ledger)
        if restoring:
            got = env.rollback(a.id, expected=target)
            outcome = "partial" if got["changed_since"] else "rolled_back"
        else:
            got = launchers.switch(target, [])
            outcome = "failed" if got["failed"] else "switched"
        ledger.event("governance.changed", ref=("launchers", got["id"], target), outcome=outcome, principal="owner",
                     authority={"decision": "allow", "rule": "R-023", "approval": body["id"]})
    if restoring:
        return Out(got, exit=1 if got["changed_since"] else 0, outcome=outcome,
                   text=f"戻した {len(got['restored'])} 本・変更があり触らなかった {len(got['changed_since'])} 本")
    message = f"切替失敗: {got['failed']['why']}。復元結果を記録で確認" if got["failed"] else f"{len(got['swaps'])} 本を替えた"
    return Out(got, exit=70 if got["failed"] else 0, outcome=outcome, text=f"{message}\n記録: {got['id']}（戻す: zeyin launchers restore {got['id']} --execute）")


def cmd_backup(a) -> Out:
    from ..supply import backup
    if a.what == "drill":
        from ..supply import drill
        try:
            if not a.execute:
                got = drill.plan()
                return Out(got, outcome="preview", text=f"予行です。退避 {got['snapshot']}（{got['taken_at'][:19]}）から {len(got['paths'])} 置き場を使い捨ての場所へ戻し、実物と照合する。流すには --execute")
            gate = machine_gate("復元の訓練")
            got = drill.run(Ledger(), gate["principal"])
        except drill.DrillError as e:
            raise Usage(str(e))
        machine_event(gate, ("drill", got["stamp"], audit.digest(got)), "pass" if got["ok"] else "failed")
        text = (f"{P('ok', '[合格]') if got['ok'] else P('bad', '[失敗]')} 退避 {got['snapshot']} から戻して照合: ファイル {got['files']}・違い {got['missing']}・余り {got['extra']}"
                f"・除外の混入 {len(got['excluded_present'])}・退避に無いリンク先 {len(got['unbacked_links'])}・台帳 {'合格' if got['ledger']['ok'] else '不合格'}")
        for row in got["examples"][:10] + got["unbacked_links"][:10]:
            text += f"\n  {row}"
        return Out(got, exit=0 if got["ok"] else 70, outcome="done" if got["ok"] else "failed", text=text)
    if a.what == "restore":
        if not a.to:
            raise Usage("戻し先の新しいフォルダを --to に付ける")
        if not a.execute:
            if bool(a.repo) != bool(a.password_file):
                raise Usage("--repo と --password-file は2つ一緒に付ける")
            return Out({"to": a.to, "snapshot": a.snapshot, "repo": a.repo}, outcome="preview", text=f"予行です。{a.snapshot} の退避を {a.to} へ戻す（上書きはしない）。戻すには --execute")
        gate = machine_gate("退避からの復元")
        got = backup.restore(Path(a.to), a.snapshot, repo=a.repo, password_file=a.password_file)
        machine_event(gate, ("backup", a.snapshot, audit.digest(got)), "restored" if got["ok"] else "failed")
        proof = got["ledger"] or {}
        return Out(got, exit=0 if got["ok"] else 70, outcome="restored" if got["ok"] else "failed",
                   text=f"戻した: {got['to']}  ファイル {got['files']} 件\n台帳 {proof.get('events', '—')} 件・整合 {proof.get('integrity', '—')}・鎖 {proof.get('chain', '—')}"
                        + (f"\n今の世代として始め直した: 承認 {len(got['sealed']['revoked'])} 件を取り消し、動いていた run {len(got['sealed']['stopped'])} 件を止めた（続けるなら今の許可で）" if got.get("sealed") else "")
                        + f"\n次: {got['next']}" + (f"\n{got['note']}" if got["note"] else ""))
    got = backup.run(Ledger())
    return Out(got, exit=0 if got["ok"] else 70, outcome="done", text=f"退避して、復元で確かめた: 台帳 {got['restored']['events']} 件・整合 {got['restored']['integrity']}・鎖 {got['restored']['chain']}\n{got['note']}")


def cmd_watch(a) -> Out:
    from ..supply import watch
    if a.last:
        got = watch.last()
        if got is None:
            return Out({"last": None}, text="見張りはまだ動いていない（zeyin watch、時計は zeyin env service --boot --execute）")
        text = f"最後の見張り {got['at']}（{got['age_min']} 分前{'・古い' if got['stale'] else ''}）  失敗 {got['fails']}  注意 {got['warns']}" + (f"\n失敗: {', '.join(got['bad'])}" if got["bad"] else "")
        return Out(got, outcome="pass" if got["ok"] and not got["stale"] else "fail", exit=0 if got["ok"] and not got["stale"] else 1, text=text)
    got = watch.run()
    mark = {"ok": P("ok", "[良し]"), "warn": P("wait", "[注意]"), "fail": P("bad", "[失敗]"), "skip": "[省略]"}
    lines = [f"{mark[r['level']]} {r['check']:<13} {r['detail']}" + (f"  → {r['next']}" if r["next"] and r["level"] != "ok" else "") for r in got["checks"]]
    return Out(got, outcome="pass" if got["ok"] else "fail", exit=0 if got["ok"] else 1, text="\n".join(lines) + f"\n\n失敗 {got['fails']}  注意 {got['warns']}  （state/watch.json に残した）")


def cmd_acceptance(a) -> Out:
    import subprocess
    import tempfile
    from ..govern import acceptance as accept
    try:
        if a.what == "certify":
            got = accept.certify()
            names = {"fail": P("bad", "不合格"), "part": P("wait", "一部"), "manual": "手で", "missing": "無い"}
            text = (P("ok", "[認定できる]") if got["ok"] else P("wait", "[まだ認定できない]")) + f"  版 {got['version'] or '—'}  回 {got.get('record') or '—'}"
            text += "".join(f"\n・{b}" for b in got["blockers"])
            if got["open"]:
                text += "\n\n" + table([[r["id"], names.get(r["state"], r["state"]), r["reason"]] for r in got["open"]], ["番号", "結果", "理由"])
            text += "".join(f"\n{x}" for x in got.get("after", []))
            return Out(got, outcome="pass" if got["ok"] else "incomplete", exit=0 if got["ok"] else 1, text=text)
        if a.what == "history":
            got = accept.history()
            rows = [[r["at"] or "—", r["version"] or "—", (r["head"] or "—")[:9], "合格" if r["ok"] else "不合格" if r.get("counts") else "壊れた",
                     " ".join(f"{k} {v}" for k, v in (r.get("counts") or {}).items() if v)] for r in got["runs"]]
            text = table(rows, ["流した時", "版", "複製の版", "結果", "数"]) if rows else "まだ流していない（zeyin acceptance --fresh REPO）"
            text += f"\n\n日数 {len(got['days'])}（{', '.join(got['days'][-5:])}）  番号 {len(got['items'])}"
            if got["missing_records"]:
                text += f"\n{P('bad', '[失敗]')} 台帳にあるのに記録が無い回: {', '.join(got['missing_records'][:5])}（消した回がある）"
            bad = bool(got["missing_records"])
            return Out(got, outcome="fail" if bad else "pass", exit=1 if bad else 0, text=text,
                       diagnostics=[{"class": "CONTRACT_VIOLATION", "reason": "受入の記録が消えている", "evidence": "state/acceptance", "next_action": "zeyin audit verify"}] if bad else [])
        catalogue = Path(a.catalogue) if a.catalogue else home() / "acceptance.json"
        only = [x.strip() for x in a.only.split(",") if x.strip()] if a.only else None
        with tempfile.TemporaryDirectory(prefix="zeyin-acceptance-src-") as tmp:
            if a.fresh:
                if a.source:
                    raise Usage("--source と --fresh は片方だけ")
                done = subprocess.run(["git", "clone", "-q", *(["--branch", a.ref] if a.ref else []), a.fresh, str(Path(tmp) / "r")],
                                      capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)
                if done.returncode:
                    raise accept.AcceptError(f"複製できない: {done.stderr.strip()[-200:]}")
                source = Path(tmp) / "r"
            elif a.source:
                source = Path(a.source)
            else:
                raise Usage("試験の入った置き場を --source DIR か --fresh REPO で渡す")
            got = accept.run(catalogue, source, only=only, python=a.python, principal=policy.principal(), jobs=a.jobs)
        if a.fresh:
            got["source"]["path"] = f"{a.fresh}（まっさらな複製{'・' + a.ref if a.ref else ''}）"
    except accept.AcceptError as e:
        return Out({"error": str(e)}, outcome="fail", exit=1, text=f"{P('bad', '[失敗]')} {e}",
                   diagnostics=[{"class": "CONTRACT_VIOLATION", "reason": str(e), "evidence": "acceptance", "next_action": "zeyin acceptance history"}])
    name = {"pass": P("ok", "[合格]"), "fail": P("bad", "不合格"), "part": P("wait", "一部"), "manual": "手で", "missing": "無い"}
    rows = [[r["id"], name[r["state"]], r["reason"]] for r in got["items"]]
    c = got["counts"]
    text = table(rows, ["番号", "結果", "理由"]) + (f"\n\n合格 {c['pass']}  不合格 {c['fail']}  一部 {c['part']}  手で {c['manual']}  無い {c['missing']}"
                                                f"\n版 {got['version']}  複製 {(got['source']['head'] or '—')[:12]}{'（未保存の変更あり）' if got['source']['dirty'] else ''}"
                                                f"\n{got.get('record', '残していない')}")
    told = got.get("failures") or {}
    if told:  # 落ちた試験ごとに、例外の最後の行（全文は記録の failures）
        last = lambda t: next((l.strip() for l in reversed(t.splitlines()) if l.strip()), "")
        text += "\n\n落ちた理由:\n" + "\n".join(f"  {k.rsplit('.', 1)[-1]}: {last(v)[:200]}" for k, v in list(told.items())[:10])
    return Out(got, outcome="pass" if got["ok"] else "fail", exit=0 if got["ok"] else 1, text=text)


def cmd_mcp(a) -> Out:
    from . import mcp
    if a.what == "config":
        try:
            text = mcp.config(a.host)
        except ValueError as e:
            raise Usage(str(e)) from None
        return Out({"host": a.host, "config": text}, text=text)
    mcp.serve()  # 標準入出力は MCP の会話に使う
    raise SystemExit(0)  # 会話が終わったあとに、この命令の封筒を標準出力へ書かない


def cmd_runbook(a) -> Out:
    from ..govern import runbooks
    if not a.name:
        rows = [[n, runbooks.title(n), ", ".join(k for k, v in runbooks.BY_CLASS.items() if v == n), ", ".join(k for k, v in runbooks.BY_COMMAND.items() if v == n)] for n in runbooks.names()]
        return Out(rows, outcome="read", text=table(rows, ["名前", "手順書", "失敗の種類", "落ちた命令"]))
    try:
        text = runbooks.read(a.name)
    except runbooks.RunbookError as e:
        raise Usage(str(e.args[0])) from None
    return Out({"name": a.name, "text": text}, outcome="read", text=text.rstrip())


def cmd_push_check(a) -> Out:
    from ..supply import guard
    got = guard.push_check(Path(a.repo or "."), a.remote, expect=a.expect, base=a.base)
    kinds = {}
    for f in got["findings"]:
        kinds.setdefault(f["kind"], []).append(f"{f['file']}:{f['line']}")
    text = f"送り先  {got['destination']['name']}（{got['destination']['visibility']}）\n" + "\n".join(got["problems"] + [f"{k} {len(v)} 件: {', '.join(v[:6])}" for k, v in kinds.items()])
    return Out(got, exit=0 if got["ok"] else 10, outcome="ok" if got["ok"] else "refused", text=text + ("\n送ってよい" if got["ok"] else "\n送らない"))


def cmd_version(a) -> Out:
    from ..supply import release
    if not a.verify:
        return Out({"version": release.current()}, text=f"ZEYIN Agent {release.current()}")
    got = release.verify(tuple(config().get("launchers") or release.LAUNCHERS))
    return Out(got, exit=0 if got["ok"] else 1, text=table([[r["what"], r["value"], P.state(r["state"]), r["why"]] for r in got["rows"]], ["見るところ", "値", "照合", "理由"]))


def cmd_selfcheck(a) -> Out:
    from ..supply import release, selfcheck
    got = selfcheck.run()
    if a.tests:
        root = release.project()
        if not root:
            raise Usage("--tests は、リポジトリから動かしている時だけ使える")
        got["tests"] = selfcheck.suite(root)
        got["ok"] = got["ok"] and got["tests"]["ok"]
    return Out(got, exit=0 if got["ok"] else 1, outcome="pass" if got["ok"] else "fail",
               text=table([[r["check"], P.state(r["state"]), "; ".join(r["problems"])] for r in got["rows"]], ["点検", "結果", ""]) + (f"\n試験: {' '.join(got['tests']['tail'])}" if a.tests else ""))


def cmd_audit(a) -> Out:
    ledger, store = Ledger(), audit.Checkpoints()
    if a.what == "checkpoint":
        return Out(ledger.checkpoint(store), outcome="signed", text="台帳の外に控えを取った")
    if a.what == "verify":
        problems = ledger.verify(store)
        return Out({"problems": problems, "events": len(ledger.events())}, exit=70 if [p for p in problems if "控えが無い" not in p] else 0, text="\n".join(problems) or f"{len(ledger.events())} 件、鎖と控えに問題なし")
    rows = ledger.events(a.run)[-a.limit:]
    return Out(rows, run_id=a.run, text=table([[e["seq"], e["at"][:19], e["type"], e["outcome"], e["actor"]["principal"] if "actor" in e else e.get("principal", ""), (e.get("authority") or {}).get("rule", "")] for e in rows], ["番号", "時刻", "出来事", "結果", "発端", "規則"]))


def cmd_doctor(a) -> Out:
    from ..cockpit import seats
    rows, disk = [], shutil.disk_usage(home())
    mem = {l.split(":")[0]: int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines()} if Path("/proc/meminfo").exists() else {}
    for n, s in seats.all_seats().items():
        path = os.path.expanduser(s["host"]["binary"] or "")
        there = bool(path) and os.path.exists(path)
        version = seats.version_of(s) if there else None
        rows.append({"seat": n, "binary": there, "version": version, "expected": s["host"]["version"], "card": seats.card(s)[0], "expires": s["auth"]["expires"], "soon": bool(seats.expiring(s))})
    from ..supply import env as machine, services
    links = machine.bin_dir()
    broken = sorted(p.name for p in links.iterdir() if p.is_symlink() and not p.exists()) if links.is_dir() else []
    data = {"seats": rows, "protected_ready": protected.ready(), "disk_free_gib": round(disk.free / 2**30, 1), "memory_available_mib": mem.get("MemAvailable", 0) // 1024 or None,
            "stop_can_confirm": os.access("/sys/fs/cgroup", os.W_OK), "strong_approval": approval.signers().is_file(), "closed": stop.closed(), "home": str(home()),
            "broken_launchers": broken, "scheduler": services.state()["state"]}
    from ..supply import dist
    try:
        data["dist_open"] = dist.status()["open"]
    except (OSError, KeyError, ValueError):  # 配布先の一覧が読めない時は、調べられないと出す
        data["dist_open"] = None
    notes = [t for ok, t in ((data["protected_ready"], "保護対象に空欄がある。実際の案件は登録できない"), (data["stop_can_confirm"], "cgroup に書けない。停止を確かめられない"),
                             (data["strong_approval"], "強い確認の鍵が未登録。段3の操作は断る"), (not data["closed"], "全体停止中"),
                             (data["memory_available_mib"] is None or data["memory_available_mib"] > 800, "空きメモリが少ない"),
                             (not broken, f"行き先の無い起動子: {', '.join(broken)}（zeyin env capture で見る）"),
                             (data["scheduler"] != "dead", "予約の常駐 pueued が止まっている（zeyin env service --execute で起こす）"),
                             (data["dist_open"] is not None, "配布先の一覧が読めない"),
                             (not data["dist_open"], f"合っていない配布先 {len(data['dist_open'] or [])} 件（状態が無い・不一致・古いなど。zeyin dist status で見る）")) if not ok]
    text = table([[r["seat"], "ある" if r["binary"] else "無い", r["version"] or "未確認", P.state(r["card"]), (P("wait", r["expires"]) if r["soon"] else r["expires"])] for r in rows], ["席", "実体", "版", "搭乗証", "認証の期限"])
    return Out(data, text=text + f"\n\n空き  ディスク {data['disk_free_gib']} GiB・メモリ {data['memory_available_mib']} MiB" + "".join(f"\n{P('wait', '[注意]')} {n}" for n in notes))


def cmd_config(a) -> Out:
    data = {"home": str(home()), "config": config(), "limits": limits(), "principal": policy.principal()}
    return Out(data, text=f"置き場  {data['home']}\n発端    {data['principal']}\n席の割り当て\n" + "\n".join(f"  {k}: {v}" for k, v in data["config"]["seats"].items()))


# --- 旧い入口 -------------------------------------------------------------------------------
OLD_RUNNERS = {"run", "council", "workflow", "z7", "harness"}  # 席を直接起こす旧命令。新しい通り道を通らないので、実行は断る


def passthrough(kind, args) -> int:
    """設定した旧い実体へ、そのまま渡す。無ければ、組み込みの版を探す。"""
    import yaml
    path = home() / "legacy.yaml"
    known = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    if known.get(kind):
        target = os.path.expanduser(known[kind])
        sys.stdout.flush()
        os.execv(target, [target, *args])
    if kind == "novel":
        try:
            from ..novel.cli import main as novel
        except ImportError:
            raise Usage("この導入には novel が入っていない（ZEYIN_HOME/legacy.yaml に実体を書く）") from None
        sys.argv = ["zeyin-novel", *args]
        return novel() or 0
    raise Usage(f"{kind} の実体が、ZEYIN_HOME/legacy.yaml に無い")


def old_cli(args) -> int:
    from .. import orchestrator
    sys.argv = ["zeyin", *args]
    return orchestrator.main() or 0


# --- 命令の表 ---------------------------------------------------------------------------------
def _job(p):
    p.add_argument("goal", nargs="*")
    p.add_argument("--file")
    p.add_argument("--repo")
    p.add_argument("--test", action="append")
    p.add_argument("--writable", action="append")
    p.add_argument("--source", action="append")
    p.add_argument("--seat", action="append")
    p.add_argument("--disposable", action="store_true")
    p.add_argument("--allow-edits", action="store_true")
    _go(p)


def _go(p):
    p.add_argument("--execute", action="store_true")
    p.add_argument("--expect-plan")


def _args(*specs):
    def add(p):
        for flags, kw in specs:
            p.add_argument(*flags, **kw)
    return add


def arg(*flags, **kw):
    return flags, kw


F = lambda name, **kw: arg(name, action="store_true", **kw)
COMMANDS = {
    # 名前: (区分, 目的, 使い方, 引数, 処理, 終了値の例, 例, 関連)
    "team": ("始める", "段取り→実装→別系統のレビューで、コードを直す", "[依頼文] [--file F] [--repo DIR] [--test 命令]", _job, cmd_job, "0 合格  1 不合格  2 検証不能  11 承認待ち  13 停止", 'zeyin team "add の符号を直す" --test "python -m unittest"', "run show, accept"),
    "autodev": ("始める", "team と同じ段を、無人向けに流す", "[依頼文] [--file F]", _job, cmd_job, "team と同じ", "zeyin autodev --file task.json", "team"),
    "studio": ("始める", "設定の確認→執筆→別系統の編集で、本文を作る", "[依頼文] [--file F] [--source 資料]", _job, cmd_job, "team と同じ", "zeyin studio --file scene.json", "rp"),
    "team-research": ("始める", "出典付きの調べもの。出典の無い主張は通さない", "[依頼文] --source 資料", _job, cmd_job, "team と同じ", 'zeyin team-research "違いを整理" --source a.md', "brain query"),
    "rp": ("始める", "相手役との対話を始める。毎ターン状態を保存する", "[設定] [--file F]", _job, cmd_job, "0 開始", "zeyin rp --file rp.json", "rp-turn"),
    "rp-turn": ("始める", "RP の1ターンと、巻き戻し・取り消し・交代", "RUN [--say 文 | --redo | --reject | --rewind TURN | --swap 席 | --close | --confirm 項目]",
                _args(arg("run"), arg("--say"), arg("--name", default="本人"), F("--redo"), F("--reject"), arg("--rewind"), arg("--swap"), F("--close"), arg("--confirm", nargs="+")), cmd_rp_turn, "0 成功  30 形が違う返答", 'zeyin rp-turn R-1 --say "こんばんは"', "rp"),
    "status": ("追う", "動いている仕事・採否待ち・席の期限を1画面で見る", "", _args(), cmd_status, "0", "zeyin status", "run list, doctor"),
    "run": ("追う", "run を見る・続ける・席を替える", "list | show RUN | resume RUN [--execute] | swap RUN --role 役 --seat 席 [--execute]",
            _args(arg("what", choices=["list", "show", "resume", "swap"]), arg("run", nargs="?"), arg("--limit", type=int, default=30), arg("--role"), arg("--seat"), F("--execute")), cmd_run, "0 予行成功  11 承認待ち  13 停止中  70 結果不明", "zeyin run resume R-code", "status, effect show"),
    "stop": ("止める", "止める。画面・モデル・台帳のどれが壊れていても動く", "RUN | --now RUN | --all", _args(arg("run", nargs="?"), F("--now"), F("--all")), cmd_stop, "0 受け付けた  70 止まったと確かめられない", "zeyin stop --now R-code", "run show, control"),
    "rollback": ("止める", "作業コピーを閉じて、差分だけを残す", "RUN [--execute]", _args(arg("run"), F("--execute")), cmd_rollback, "0", "zeyin rollback R-code --execute", "run show"),
    "control": ("止める", "全体停止を解除する（本人だけ）", "reopen", _args(arg("what", choices=["reopen"]), arg("--paper"), arg("--signature")), cmd_control, "0 解除  11 本人の確認待ち", "zeyin control reopen", "stop"),
    "verify": ("確かめる", "モデルを呼ばずに、保存した証拠から合否を計算し直す", "RUN", _args(arg("run")), cmd_verify, "0 合格  1 不合格  2 検証不能", "zeyin verify R-code", "gate"),
    "history": ("確かめる", "候補の世代・親・採否・全判定を見る", "RUN", _args(arg("run")), cmd_history, "0", "zeyin history R-code", "gate, verify"),
    "gate": ("確かめる", "ゲートごとの判定と、指摘の原文を見る", "RUN", _args(arg("run")), cmd_gate, "0", "zeyin gate R-code", "verify"),
    "audit": ("確かめる", "監査の記録を見る・鎖と控えを照合する", "show | verify | checkpoint", _args(arg("what", choices=["show", "verify", "checkpoint"]), arg("--run"), arg("--limit", type=int, default=40)), cmd_audit, "0  70 改竄か欠け", "zeyin audit verify", "status"),
    "selfcheck": ("確かめる", "スーツ自身を点検する（通信なし）", "[--tests]", _args(F("--tests")), cmd_selfcheck, "0 合格  1 不合格", "zeyin selfcheck", "version"),
    "standards": ("確かめる", "基準の確認・重大度の確定・審査役の盲検の判定と照合",
                  "list | confirm --file JSON --execute | judge --samples DIR --out JSON [--seat 席] [--execute] | calibrate --file JSON --rounds JSON JSON [--samples DIR] [--execute]",
                  _args(arg("what", choices=["list", "confirm", "judge", "calibrate"]), arg("--file"), arg("--samples"), arg("--out"), arg("--seat"), arg("--rounds", nargs=2), F("--execute")),
                  cmd_standards, "0 成功  1 校正不合格  10 拒否", "zeyin standards list", "review, gate"),
    "review": ("決める", "G3 の基準と成果物を表示し、本人が条文ごとに審査する", "RUN [--candidate ID --pass ID ... --fail ID ...]",
               _args(arg("run"), arg("--candidate"), arg("--pass", dest="passing", nargs="+", default=[]), arg("--fail", nargs="+", default=[])),
               cmd_review, "0 表示・合格  1 却下  10 拒否", "zeyin review R-code", "gate, verify, accept, reject"),
    "accept": ("決める", "合格した候補を採用する（本人だけ）。採用の前に、証拠から計算し直す", "RUN [--branch]", _args(arg("run"), F("--branch")), cmd_accept, "0 採用  1・2 計算し直して不合格・検証不能", "zeyin accept R-code --branch", "verify, reject"),
    "reject": ("決める", "全ゲート合格の物でも却下する（本人だけ）", "RUN [--why 理由]", _args(arg("run"), arg("--why")), cmd_reject, "0", 'zeyin reject R-code --why "名前が長い"', "rule"),
    "rule": ("決める", "却下を、次から自動で落とす規則に変える", "list | propose --id ID --pattern 式 --fail 例 --pass 例 | confirm ID | off ID",
             _args(arg("what", choices=["list", "propose", "confirm", "off"]), arg("id_", nargs="?"), arg("--id"), arg("--domain", default="writing", choices=["coding", "writing", "research"]), arg("--scope", default="all"), arg("--pattern"), arg("--why"), arg("--fail", action="append"), arg("--pass", dest="passing", action="append")), cmd_rule, "0", "zeyin rule confirm X-1", "reject"),
    "approval": ("決める", "承認の一覧・取り消し", "list | show ID | revoke ID", _args(arg("what", choices=["list", "show", "revoke"]), arg("id", nargs="?")), cmd_approval, "0", "zeyin approval list", "approve"),
    "approve": ("決める", "許可する（本人だけ）。どこで許したかを必ず残す", "RUN --proof 場所 | --action A --scope S --sha256 H --proof 場所", _args(arg("run", nargs="?"), arg("--action"), arg("--scope"), arg("--sha256"), arg("--proof"), F("--standing"), arg("--paper"), arg("--signature")), cmd_approve, "0 許可  10 断る  11 署名待ち", 'zeyin approve R-code --proof "端末 12/22"', "approval"),
    "effect": ("決める", "反映の状態を見る・確かめ直す", "show ID | reconcile ID | apply ID", _args(arg("what", choices=["show", "reconcile", "apply"]), arg("id")), cmd_effect, "0  70 結果不明", "zeyin effect reconcile E-1", "accept"),
    "seat": ("調べる", "席の一覧・搭乗証・適合試験", "list | card 席 | probe 席 [--execute] [--write] [--plan] [--research] [--assets]", _args(arg("what", choices=["list", "card", "probe"]), arg("seat", nargs="?"), F("--execute"), F("--write"), F("--plan"), F("--research"), F("--assets")), cmd_seat, "0  1 不合格  10 搭乗証なし", "zeyin seat probe codex", "doctor"),
    "packet": ("調べる", "ウェブの席へ手渡しで依頼し、返答を戻す", "export --file F --role 役 | import --file F", _args(arg("what", choices=["export", "import"]), arg("--file", required=True), arg("--role", default="planner"), arg("--domain", default="coding", choices=["coding", "writing", "research"]), arg("--form", default="plan"), arg("--run")), cmd_packet, "0  10 別の依頼への返答", "zeyin packet export --file q.md", "seat"),
    "brain": ("調べる", "記憶を引く・候補を入れる・認める", "query 語… --domain D | propose | inbox | review ID --yes|--no | stats | canary | export",
              _args(arg("what", choices=["query", "propose", "inbox", "review", "stats", "canary", "export"]), arg("terms", nargs="*"), arg("--domain", choices=["coding", "writing"]), arg("--work"), arg("--branch"), arg("--at"), arg("--kind", default="fact", choices=["fact", "decision", "procedure", "state"]), arg("--body"), arg("--source"), arg("--quote"), F("--yes"), F("--no"), arg("--to")), cmd_brain, "0  2 引けない", "zeyin brain query 停止 stop --domain coding", "team-research"),
    "doctor": ("調べる", "席の実体・版・搭乗証・期限と、機械の空きを見る", "", _args(), cmd_doctor, "0", "zeyin doctor", "env verify"),
    "env": ("構築", "作業環境を、目録どおりに作る・照合する・戻す・写し取る", "plan | apply --execute --expect-plan D | verify | rollback ID --execute | capture [--keep] [--execute] | service [--boot [--remove]] [--execute] | rebuild [--execute]",
            _args(arg("what", choices=["plan", "apply", "verify", "rollback", "capture", "service", "rebuild"]), arg("id", nargs="?"), arg("--only", action="append"), F("--execute"), arg("--expect-plan"), F("--keep"), F("--boot"), F("--remove")), cmd_env, "0  1 目録と違う  70 途中で止まった", "zeyin env plan", "doctor, launchers"),
    "launchers": ("構築", "起動子をまとめて切り替える・戻す", "plan | switch --execute --expect-plan D | restore ID --execute", _args(arg("what", choices=["plan", "switch", "restore"]), arg("id", nargs="?"), F("--execute"), arg("--expect-plan"), arg("--paper"), arg("--signature")), cmd_launchers, "0  11 署名待ち  70 切替失敗", "zeyin launchers plan", "env"),
    "backup": ("構築", "台帳と記録を退避し、復元して確かめる。退避から新しいフォルダへ戻す。退避だけから戻せるかを訓練する", "[run] | restore --to DIR [--snapshot ID] [--repo R --password-file F] --execute | drill [--execute]",
               _args(arg("what", nargs="?", default="run", choices=["run", "restore", "drill"]), arg("--to"), arg("--snapshot", default="latest"), arg("--repo"), arg("--password-file"), F("--execute")), cmd_backup,
               "0  70 復元できない", "zeyin backup", "audit, env"),
    "catalog": ("供給", "資産の目録を作り直す・照合する", "build | check | skills [--source DIR] [--lock]", _args(arg("what", choices=["build", "check", "skills"]), arg("--source"), F("--lock")), cmd_catalog, "0  1 ずれている", "zeyin catalog check", "dist"),
    "dist": ("供給", "スキルの束を作る・照合する・受領を記録する", "build --target T --source DIR | verify --source 束 [--deployed DIR] [--target T] | receipt --target T --bundle B | status | check [--target T] | deliver --target T [--execute] | rollback ID --execute",
             _args(arg("what", choices=["build", "verify", "receipt", "status", "check", "deliver", "rollback"]), arg("id", nargs="?"), arg("--target"), arg("--source"), arg("--vessel", default="plain", choices=["plain", "claude", "chatgpt"]), F("--split"), F("--execute"), arg("--deployed"), arg("--bundle")), cmd_dist, "0  1 不一致  2 照合不能", "zeyin dist build --target chatgpt --source skills --vessel chatgpt", "catalog"),
    "push-check": ("供給", "外へ送る前に、送り先・秘密・私的な語・履歴を調べる", "[--remote R] [--expect 所有者/名前] [--base 版]", _args(arg("--repo"), arg("--remote", default="origin"), arg("--expect"), arg("--base")), cmd_push_check, "0 送ってよい  10 送らない", "zeyin push-check --remote origin", "version"),
    "watch": ("調べる", "見張り：台帳の鎖・結果不明の変更・常駐・作業環境・配布先・席の期限・空きを、何も変えずに点検して残す", "[--last]",
              _args(F("--last")), cmd_watch, "0 失敗なし  1 失敗あり（--last では古すぎる時も）", "zeyin watch", "status, doctor, env service --boot"),
    "acceptance": ("調べる", "受入試験：番号ごとに目録の試験を流し、流した回を日付つきで全部残す。別の日の回と比べる。1.0 に何が足りないかを出す", "[run] [--catalogue F] (--source DIR | --fresh REPO [--ref R]) [--only A-01,F-02] [--python PY] [--jobs N] | history | certify",
               _args(arg("what", nargs="?", default="run", choices=["run", "history", "certify"]), arg("--catalogue"), arg("--source"), arg("--fresh"), arg("--ref"), arg("--only"), arg("--python"), arg("--jobs", type=int)),
               cmd_acceptance, "0 不合格なし  1 不合格あり・記録が消えている", "zeyin acceptance --fresh ~/src/zeyin-agent", "watch, audit verify"),
    "mcp": ("始める", "MCP が使える AI から ZEYIN に乗る入口。子は bridge として動き、本人だけの操作は出さない", "[serve] | config [--host claude|codex|opencode|json]",
            _args(arg("what", nargs="?", default="serve", choices=["serve", "config"]), arg("--host", default="claude")), cmd_mcp, "0  64 host が違う",
            "zeyin mcp config --host claude", "status, stop"),
    "runbook": ("調べる", "手順書を引く。失敗の種類（AUTH_EXPIRED など）からも引ける", "[名前 | 失敗の種類]", _args(arg("name", nargs="?")), cmd_runbook, "0  64 無い", "zeyin runbook stop", "doctor, stop"),
    "config": ("調べる", "いまの設定を見る", "show", _args(arg("what", choices=["show"], nargs="?", default="show")), cmd_config, "0", "zeyin config show", "doctor"),
    "version": ("調べる", "版を出す・全部の宣言と起動子を照合する", "[--verify]", _args(F("--verify")), cmd_version, "0  1 ずれている", "zeyin version --verify", "selfcheck"),
}
ALIAS = {"/" + k: k for k in COMMANDS} | {"/team-status": "status", "team-status": "status", "runs": "run"}
OUTSIDE = {"novel": "小説の作業場（zeyin-novel）へ渡す", "muse": "旧い zeyin-muse の命令へ渡す", "legacy": "旧い omega の命令へ渡す（席を起こさないものだけ）"}

TOP = """ZEYIN Agent    依頼を予行し、根拠を確認して採用する

使い方
  zeyin                       行対話を開く
  zeyin --tui                 作業と根拠を並べて見る
  zeyin <命令> [引数]          一度だけ実行する

始める    team  studio  rp  team-research  novel
追う      status  run show  run resume  run swap
止める    stop RUN  stop --now RUN  stop --all
確かめる  verify  gate  standards  history  audit  selfcheck
決める    review  accept  reject  approval  approve  effect
構築      env plan  env apply  env verify  launchers  backup
調べる    doctor  version  help  completion

例
  zeyin team "add の符号を直す" --test "python -m unittest"
  zeyin run show R-code
  zeyin help run

作業は予行から。--execute は実行要求です。許可を別途確認します。
全命令は zeyin help all    旧名は zeyin help legacy"""


def help_text(name=None) -> str:
    if name is None:
        return TOP
    if name == "all":
        groups = {}
        for k, c in COMMANDS.items():
            groups.setdefault(c[0], []).append([k, c[1]])
        return "\n\n".join(f"{g}\n" + "\n".join("  " + l for l in table(rows).splitlines()) for g, rows in groups.items()) + "\n\nほか\n" + "\n".join("  " + l for l in table([[k, v] for k, v in OUTSIDE.items()] + [["help", "使い方"], ["completion", "bash・zsh の補完"]]).splitlines())
    if name == "legacy":
        return ("旧い名前と行き先\n" + "\n".join("  " + l for l in table([[k, "zeyin " + v] for k, v in ALIAS.items()] + [["zenith", "zeyin と同じ"], ["zeyin-muse・zenith-muse", "zeyin muse"], ["zeyin-novel", "zeyin novel"],
                ["doctor・status 以外の omega の命令", "zeyin legacy <命令>"], ["・".join(sorted(OLD_RUNNERS)) + " の --execute", "使えない。新しい通り道（予行・搭乗証・停止・監査）を通らないため。team を使う"]]).splitlines()))
    if name in OUTSIDE:
        return f"zeyin {name}\n\n{OUTSIDE[name]}"
    c = COMMANDS[name]
    return "\n".join([f"使い方  zeyin {name} {c[2]}", f"目的    {c[1]}", "既定    予行。何も変えない" if "--execute" in c[2] or c[3] is _job else "既定    その場で行う", f"終了    {c[5]}  10 許可なし  64 使い方の誤り", f"例      {c[6]}", f"関連    {c[7]}",
                      "共通    --json 機械向け  --plain 飾りなし"])


def completion(shell) -> str:
    """命令の名前だけを出す。依頼の文・作品名・ほかの案件の番号は、候補に出さない。"""
    names = " ".join([*COMMANDS, *OUTSIDE, "help", "completion"])
    subs = {k: c[2] for k, c in COMMANDS.items()}
    cases = "\n".join(f"    {k}) words=\"{' '.join(sorted({w for w in __import__('re').findall(r'--[a-z-]+', v)} | {p.split()[0] for p in v.split('|') if p.strip() and p.split()[0].isascii() and p.split()[0].islower() and p.split()[0].isalpha()}))}\";;" for k, v in subs.items())
    body = f"""_zeyin() {{
  local cur="${{COMP_WORDS[COMP_CWORD]}}" words="{names}"
  if [ "$COMP_CWORD" -gt 1 ]; then case "${{COMP_WORDS[1]}}" in
{cases}
    *) words="";;
  esac; fi
  COMPREPLY=($(compgen -W "$words --json --plain --help" -- "$cur"))
}}
complete -F _zeyin zeyin"""
    return ("autoload -U +X bashcompinit && bashcompinit\n" if shell == "zsh" else "") + body


# --- 実行 --------------------------------------------------------------------------------------
P = Paint(False)


def envelope(command, out: Out) -> dict:
    return {"schema": "zeyin.command-result", "command": command, "exit_code": out.exit, "outcome": out.outcome, "run_id": out.run_id, "result": out.result, "diagnostics": out.diagnostics, "next": out.next}


def _parse(name, argv):
    p = Parser(prog=f"zeyin {name}", add_help=False, allow_abbrev=False)
    COMMANDS[name][3](p)
    a = p.parse_args(argv)
    a.command = name
    if name == "rule":
        a.id = a.id_ or a.id
    return a


def call(name, argv) -> Out:
    """1つの命令。失敗は、必ず分類・理由・証拠・次の一手にして返す。"""
    try:
        a = _parse(name, argv)
        need = {"run": a.__dict__.get("what") in ("show", "resume", "swap") and not a.__dict__.get("run")}.get(name)
        if need:
            raise Usage("RUN を付ける")
        return COMMANDS[name][4](a)
    except Usage as e:
        return Out(exit=64, outcome="usage", diagnostics=[{"class": "USAGE", "reason": str(e), "evidence": f"zeyin {name}", "next_action": f"zeyin {name} --help"}])
    except engine_run.Halt as e:
        return Out(exit=e.exit, outcome="refused", diagnostics=[e.failure])
    except (approval.Refused, PermissionError) as e:
        return bad("POLICY_DENIED", e, "principal")
    except (KeyError, FileNotFoundError) as e:
        return Out(exit=64, outcome="usage", diagnostics=[{"class": "USAGE", "reason": str(e.args[0] if isinstance(e, KeyError) else f"ファイルが無い: {e.filename}"), "evidence": "引数", "next_action": "zeyin run list"}])
    except Conflict as e:
        return bad("POLICY_DENIED", e, "ledger", next_action="zeyin run show で、いまの状態を見る")
    except KeyboardInterrupt:
        return Out(exit=13, outcome="stopped", diagnostics=[{"class": "STOPPED", "reason": "中断した", "evidence": "端末", "next_action": "zeyin status"}])
    except ValueError as e:  # 供給・記憶・配布・席が、理由を付けて断ったもの
        named = getattr(e, "name", None)
        return bad(named if named in codes()["exit"] else "CONTRACT_VIOLATION", getattr(e, "why", None) or e, type(e).__module__.rsplit(".", 1)[-1], next_action=codes()["next"].get(named) or "理由の欄を直して、もう一度")
    except Exception as e:
        return bad("INTERNAL", f"{type(e).__name__}: {e}", "cli")


def emit(command, out: Out, as_json: bool) -> int:
    from ..govern import runbooks
    for name in runbooks.for_failure(command, out.diagnostics, out.exit):  # 落ちた時は、開く手順書を次の手に足す
        if {"command": "runbook", "args": [name]} not in out.next:
            out.next = [*out.next, {"command": "runbook", "args": [name]}]
    if as_json:
        print(json.dumps(envelope(command, out), ensure_ascii=False, default=str))
        return out.exit
    if out.text:
        print(out.text)
    err = Paint.of(sys.stderr, plain=not P.on)
    for d in out.diagnostics:
        if not out.text or d.get("class") == "USAGE":
            print(failure_view(err, {"stage": command, **d}), file=sys.stderr)
    if out.next and out.outcome not in ("read",):
        print("\n次      " + "\n        ".join("zeyin " + " ".join([n["command"], *n["args"]]) for n in out.next), file=sys.stderr)
    return out.exit


def main(argv=None) -> int:
    global P
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in OUTSIDE:
        name, rest = argv[0], argv[1:]
        try:
            if name == "muse" and rest and ALIAS.get(rest[0], rest[0]) in (*JOBS, "status"):
                # 旧い名前でも、席を起こす命令は新しい通り道へ回す。旧い実体へ渡すと、停止・監査・搭乗証を通らない
                return main([ALIAS.get(rest[0], rest[0]), *rest[1:]])
            if name == "legacy":
                if rest and rest[0] in OLD_RUNNERS and "--execute" in rest:
                    print("この旧命令の実行は、搭乗証・停止・監査を通らないので断る。zeyin team を使う", file=sys.stderr)
                    return 10
                return old_cli(rest)
            return passthrough(name, rest)
        except Usage as e:
            print(e, file=sys.stderr)
            return 64
    as_json, plain = "--json" in argv, "--plain" in argv
    tui, wants_help = "--tui" in argv, "--help" in argv or "-h" in argv
    argv = [x for x in argv if x not in ("--json", "--plain", "--tui", "--help", "-h")]
    if as_json and plain:
        print("--json と --plain は、いっしょに使えない", file=sys.stderr)
        return 64
    P = Paint.of(sys.stdout, plain or as_json)
    if argv and argv[0] in ("--version", "-V"):
        argv[0] = "version"
    if as_json and tui:
        return emit("status", bad("CONTRACT_VIOLATION", "--json と --tui は併用できない", exit=64), True)
    if as_json and not argv and not wants_help:
        argv = ["status"]
    if not wants_help and (not argv or (tui and argv == ["status"])):
        if tui:
            from .tui import run as screen
            return screen()
        if sys.stdin.isatty() and sys.stdout.isatty():
            from .repl import run as talk
            return talk(plain=plain)
        print(TOP)
        return 0
    if wants_help or argv[0] == "help":
        words = [w for w in argv if w != "help"]
        name = ALIAS.get(words[0], words[0]) if words else None
        if name is not None and name not in COMMANDS and name not in OUTSIDE and name not in ("all", "legacy"):
            return emit("help", unknown(words[0]), as_json)
        print(help_text(name))
        return 0
    if argv[0] == "completion":
        if as_json or len(argv) != 2 or argv[1] not in ("bash", "zsh"):
            print("使い方: zeyin completion bash|zsh", file=sys.stderr)
            return 64
        print(completion(argv[1]))
        return 0
    name = ALIAS.get(argv[0], argv[0])
    as_json = as_json or (not plain and not sys.stdout.isatty() and name != "version")
    if name not in COMMANDS:
        return emit(argv[0], unknown(argv[0]), as_json)
    try:
        code = emit(" ".join([name] + [x for x in argv[1:2] if COMMANDS[name][2].startswith(x) or f"| {x}" in COMMANDS[name][2]]), call(name, argv[1:]), as_json)
        sys.stdout.flush()
        return code
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


def unknown(word) -> Out:
    near = difflib.get_close_matches(word, [*COMMANDS, *OUTSIDE], 1)
    old = word in {"dashboard", "tui", "workspace", "contra", "mem0", "learn", "recall", "agents", "council", "workflow", "harness", "z7"}
    hint = f"候補は {near[0]}。使い方は zeyin {near[0]} --help" if near else f"旧い命令は zeyin legacy {word}" if old else "一覧は zeyin help all"
    return Out(exit=64, outcome="usage", diagnostics=[{"class": "USAGE", "reason": f"命令 {word} は未登録です。{hint}", "evidence": "命令の表", "next_action": f"zeyin {near[0]} --help" if near else "zeyin help all"}])


def muse_main() -> int:
    return main(["muse", *sys.argv[1:]])


def novel_main() -> int:
    return main(["novel", *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())
