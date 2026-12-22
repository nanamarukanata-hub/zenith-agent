"""退避から戻した ZEYIN_HOME で、この機械の作業環境を作り直す（T9-3・A-25）。

段は 台帳 → 目録 → 計画 → 入れる → 照合 → 常駐 → 点検 の順に流す。
最初に落ちた段で止まり、それまでにした変更と戻し方を返す（② 止まれる・戻せる）。
予行（execute=False）は読むだけで、何も入れない・起こさない。
"""
from __future__ import annotations

import os
import shutil

from ..engine.paths import home
from . import env, selfcheck, services
from .env import EnvError

# 段の名前と、落ちたときの失敗の種類（codes.yaml の語彙）
CLASS = {"ledger": "CONTRACT_VIOLATION", "manifest": "CONTRACT_VIOLATION", "plan": "RESOURCE_DENIED", "apply": "SPAWN_FAILED",
         "verify": "SPAWN_FAILED", "service": "SPAWN_FAILED", "selfcheck": "INTERNAL"}


def _wants_service(data: dict) -> bool:
    """目録に pueued があるか、この機械に pueued があれば、予約の常駐も作り直す対象にする。"""
    names = {b["name"] for t in data.get("tools") or [] for b in t.get("bin") or []}
    return "pueued" in names or bool(shutil.which("pueued", path=f"{env.bin_dir()}{os.pathsep}{os.environ.get('PATH', '')}"))


def rebuild(execute: bool = False, say=lambda s: None, on_change=lambda ref, outcome: None) -> dict:
    """on_change(ref, outcome) は変えるたびに呼ばれる。ref は台帳の object（kind, ref[, sha256]）。"""
    rows: list[dict] = []
    out = {"ok": False, "executed": execute, "home": str(home()), "rows": rows, "journal": None, "rollback": None, "stopped_at": None}

    def step(name: str, state: str, detail: str) -> bool:
        rows.append({"step": name, "state": state, "detail": detail})
        say(f"{name}: {state}  {detail}")
        if state == "fail":
            out["stopped_at"] = name
            out["class"] = CLASS[name]
            return False
        return True

    # 1. 台帳：戻した台帳が壊れていたら、その上に作り直さない
    db = home() / "ledger.db"
    if db.is_file():
        from .backup import _prove
        p = _prove(db)
        if not step("ledger", "ok" if p["integrity"] and p["chain"] else "fail",
                    f"{p['events']} 件・整合 {p['integrity']}・鎖 {p['chain']}" + (f"・{'; '.join(p['problems'])}" if p["problems"] else "")):
            return out
    else:
        step("ledger", "skip", "台帳が無い（新しい機械）。最初の記録から始まる")

    # 2. 目録：配る見本と、この機械の目録（ZEYIN_HOME/environment.yaml）を合わせて検める
    try:
        data = env.manifest()
    except EnvError as e:
        step("manifest", "fail", str(e))
        return out
    local = home() / "environment.yaml"
    step("manifest", "ok", f"{len(data.get('tools') or [])} 件" + ("（この機械の目録を含む）" if local.exists() else "（見本だけ。この機械の目録は無い）"))

    # 3. 計画：入れられない物があれば先に出す。必須の物が入れられないなら止まる
    planned = env.plan()
    required = {t["id"] for t in data.get("tools") or [] if t.get("required", False)}
    hard = [b for b in planned["blocked"] if b["id"] in required]
    detail = f"入れる {len(planned['actions'])} 件・入れられない {len(planned['blocked'])} 件・番号 {planned['plan_digest']}" + \
        "".join(f"\n  {b['id']}: {b['why']}" for b in planned["blocked"])
    if not step("plan", "fail" if hard else "warn" if planned["blocked"] else "ok", detail):
        return out

    # 4. 入れる：予行の番号で入れる。途中で落ちたら、記録の番号で戻せる
    if not planned["actions"]:
        step("apply", "skip", "入れる物なし")
    elif not execute:
        step("apply", "would", "入れる: " + ", ".join(f"{a['id']} {a['version']}" for a in planned["actions"]))
    else:
        got = env.apply(planned["plan_digest"], say=say)
        out["journal"] = got["id"]
        out["rollback"] = f"zeyin env rollback {got['id']} --execute"
        on_change(("environment", got["id"]), "failed" if got["failed"] else "applied")
        if not step("apply", "fail" if got["failed"] else "done",
                    f"入れた {', '.join(got['done']) or 'なし'}" + (f"・止まった {got['failed']['id']}: {got['failed']['why']}" if got["failed"] else "")):
            return out

    # 5. 照合：必須の道具が目録どおりにそろったか
    if execute or not planned["actions"]:
        v = env.verify()
        if not step("verify", "ok" if v["ok"] else "fail",
                    ("必須はそろっている" if v["ok"] else f"必須の不足: {', '.join(v['bad'])}") +
                    (f"・任意で無い物: {', '.join(v['optional_missing'])}" if v["optional_missing"] else "")):
            return out
    else:
        step("verify", "would", "入れたあとに照合する")

    # 6. 常駐：予約の常駐 pueued。待ちの仕事が残っていたら起こさない（services.ensure が断る）
    if not _wants_service(data):
        step("service", "skip", "目録にもこの機械にも pueued が無い")
    else:
        try:
            s = services.ensure(execute=execute)
        except EnvError as e:
            step("service", "fail", str(e))
            return out
        if s["did"] == "started":
            on_change(("service", "pueued"), "started")
        if s["did"] == "nothing":
            step("service", "ok", "動いている")
        elif s["did"] == "started":
            step("service", "done", f"起こした pid {s['after']['pid']}")
        else:
            step("service", "would", f"起こす（片付ける: {', '.join(s.get('would_remove') or []) or 'なし'}）")

    # 7. 点検：自己点検の全項目
    c = selfcheck.run()
    bad = [r for r in c["rows"] if r["state"] == "不合格"]
    if not step("selfcheck", "ok" if c["ok"] else "fail",
                f"{len(c['rows'])} 項目" + ("すべて合格" if c["ok"] else "・不合格 " + "; ".join(f"{r['check']}（{'; '.join(r['problems'][:2])}）" for r in bad))):
        return out
    out["ok"] = True
    return out
