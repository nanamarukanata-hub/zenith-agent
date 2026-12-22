"""課題（run）ごとの実使用量。

席が報告した数だけを数える。報告の無い段は「報告なし」として分けて出し、推計では埋めない。
席を起こす前に落ちた段（起動できない・旗の誤り・搭乗証・規則）は、何も使っていないので数えない。
"""
from __future__ import annotations

COUNTED = ("input_tokens", "output_tokens")
NOT_LAUNCHED = {"SPAWN_FAILED", "FLAG_INVALID", "CARD_INVALID", "POLICY_DENIED"}


def of_run(ledger, run_id: str) -> dict:
    rows, unreported = [], []
    measured = {k: 0 for k in COUNTED}
    for st in ledger.stages(run_id):
        result = st["result"]
        if not result:
            continue  # まだ終わっていない段
        if (result.get("failure") or {}).get("class") in NOT_LAUNCHED:
            continue
        got = result.get("usage") or {"reported": False}
        reported = bool(got.get("reported")) and any(isinstance(got.get(k), int) for k in COUNTED)
        row = {"stage": st["stage_id"], "attempt": st["attempt"], "seat": st["seat"], "reported": reported,
               **{k: got.get(k) if reported and isinstance(got.get(k), int) else None for k in COUNTED}}
        rows.append(row)
        if reported:
            for k in COUNTED:
                measured[k] += row[k] or 0
        else:
            unreported.append(f"{st['stage_id']}#{st['attempt']}")
    measured["total"] = sum(measured[k] for k in COUNTED)
    basis = "none" if not rows or len(unreported) == len(rows) else "partial" if unreported else "measured"
    budget = ledger.run(run_id)["body"].get("budget") or {}
    return {"run_id": run_id, "stages": rows, "measured": measured, "unreported": unreported, "basis": basis,
            "estimated": None, "cost": None, "budget": {"tokens": budget.get("tokens"), "cost": budget.get("cost")}}


def check(ledger, run_id: str) -> str | None:
    """トークンの上限がある run で、次の段へ進んではいけない理由。上限が無ければ見ない。"""
    used = of_run(ledger, run_id)
    cap = used["budget"]["tokens"]
    if not cap:
        return None
    if used["unreported"]:
        return (f"トークンの上限（{cap}）があるのに、使用量を報告しない段がある（{', '.join(used['unreported'][:3])}）。"
                "使った量が分からないので、上限の内とは言えず進まない")
    if used["measured"]["total"] >= cap:
        return f"トークンの上限 {cap} に達した（実測 {used['measured']['total']}）"
    return None
