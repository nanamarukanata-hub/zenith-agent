"""受入の番号のうち、手作業や実物が要る分を、実際の記録から判定する。

目録の項目に {"evidence": "restore"} のように書くと、文章の「手で」「実物が残る」の代わりに、
この機械の記録（搭乗証・本人の確定・照合の結果・復元訓練・実席の段の結果）を読んで合否を出す。
記録が足りなければ「一部」にして、足りない物と次の命令を出す。合格を推測しない。
"""
from __future__ import annotations

import json

from ..engine import stage
from ..engine.paths import codes, home

FAMILIES_NEEDED = 3


def _ledger():
    from ..engine.ledger import Ledger
    return Ledger()


def _cards():
    """読める席ごとの (系統, 搭乗証の状態, 搭乗証)。"""
    from ..cockpit import seats
    out = {}
    for name, seat in seats.all_seats().items():
        try:
            status, card, _ = seats.card(seat)
        except (seats.SeatError, OSError, ValueError):
            continue
        if status != "none":
            out[name] = (seat["pilot"]["family"], status, {t["id"]: t["result"] for t in card.get("tests", [])})
    return out


def restore(ledger) -> tuple[str, str]:
    from ..supply import drill
    got, why = drill.latest(ledger)
    if got is None:
        return "part", why
    if not got["ok"]:
        return "fail", (f"{got['at']} の訓練が不合格: 違い {got['missing']}・余り {got['extra']}・除外の混入 {len(got['excluded_present'])}"
                        f"・退避に無いリンク先 {len(got['unbacked_links'])}・台帳 {'合格' if got['ledger']['ok'] else '不合格'}")
    try:
        wanted = drill.settings()["paths"]
    except (drill.DrillError, OSError):
        return "part", "照合する置き場の設定が無い（backup.yaml の drill）"
    if not set(wanted) <= set(got["paths"]):
        return "part", "設定した置き場が全部そろった訓練がまだ無い"
    return "pass", f"{got['at']} の訓練: {got['files']} ファイルとリンク先・台帳 {got['ledger']['events']} 件を退避だけから戻して差0"


def severity(ledger) -> tuple[str, str]:
    from . import standards
    book = standards.catalogue(ledger)
    lacking = [] if book["confirmed"] else [f"全 {len(book['rules'])} 条の重大度の本人の確定（zeyin standards confirm）"]
    held = standards.recorded(ledger)
    if held is None:
        lacking.append("本人の標本での照合の記録（zeyin standards calibrate --execute）")
    elif any(r["fatal_misses"] for r in held["rounds"]):
        return "fail", "照合で致命的な見逃しがある"
    if lacking:
        return "part", "残り: " + "、".join(lacking)
    return "pass", f"全 {len(book['rules'])} 条を本人が確定し、照合の致命的見逃しは0"


def calibration(ledger) -> tuple[str, str]:
    from . import standards
    held = standards.recorded(ledger)
    if held is None:
        return "part", "本人が合否を付けた20件で、2回の盲検を照合する（zeyin standards calibrate --execute）"
    if not held["ok"]:
        return "fail", f"照合が不合格: 誤り {[r['errors'] for r in held['rounds']]}・ぶれ {held['disagreements']}"
    return "pass", "20件を2回の盲検で照合して合格（誤りは各回1件まで・致命的見逃し0・ぶれ0）"


def families(ledger) -> tuple[str, str]:
    """A-15：同じ読む依頼（B-04）に、異なる3系統の席が合格している。"""
    passed = {}
    for name, (family, status, tests) in _cards().items():
        if tests.get("B-04") == "pass":
            passed.setdefault(family, []).append(name)
    shown = "、".join(f"{f}（{'・'.join(n)}）" for f, n in sorted(passed.items()))
    if len(passed) < FAMILIES_NEEDED:
        return "part", f"同じ依頼に合格した系統 {len(passed)}/{FAMILIES_NEEDED}: {shown or 'なし'}。残りの系統の席で zeyin seat probe 席 --execute"
    return "pass", f"同じ依頼に {len(passed)} 系統が合格: {shown}"


def assets(ledger) -> tuple[str, str]:
    """A-22：初見の実席が、AGENTS.md と目録だけから3つの資産を引けた（B-18）。"""
    cards = _cards()
    failed = [n for n, (_, _, tests) in cards.items() if tests.get("B-18") == "fail"]
    good = [n for n, (_, _, tests) in cards.items() if tests.get("B-18") == "pass"]
    if failed:
        return "fail", f"資産を引けなかった席: {', '.join(failed)}"
    if not good:
        return "part", "初見の実席に3資産を引かせる: zeyin seat probe 席 --execute --assets"
    return "pass", f"初見の実席 {'・'.join(good)} が AGENTS.md と目録から3資産を引けた"


def stage_rows() -> list[dict]:
    """この機械に残る、実席の段の結果（run の段と、適合試験の段）。"""
    paths = list((home() / "runs").glob("*/stages/*/*/result.json")) + list((home() / "state" / "probes").glob("*-result.json"))
    rows = []
    for path in paths:
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and row.get("actor", {}).get("seat"):
            rows.append({**row, "_logs": _logs(path)})
    return rows


def _logs(path) -> tuple[str, str]:
    """結果の隣に残った生の出力（run の段は stderr.log、適合試験は 席-段-stderr.log）。"""
    stem = path.name[:-len("result.json")]
    got = []
    for name in ("stderr.log", "stdout.log"):
        try:
            got.append((path.parent / (stem + name)).read_text(encoding="utf-8", errors="replace")[-200_000:])
        except OSError:
            got.append("")
    return got[0], got[1]


def explained(row) -> str | None:
    """記録の時点で分類できなかった失敗を、残った生の出力と今の分類規則で説明できれば、その分類を返す。"""
    err, out = row.get("_logs") or ("", "")
    name, _, _ = stage.classify(codes()["rules"], err + "\n" + str((row.get("failure") or {}).get("reason") or ""), out)
    return None if name == "UNKNOWN" else name


def real_stages(ledger) -> tuple[str, str]:
    """A-02：実席の段に未説明の UNKNOWN が無く、全段を通した実席の run がある。"""
    rows = stage_rows()
    unknown = [r for r in rows if (r.get("failure") or {}).get("class") == "UNKNOWN"]
    later = {id(r): explained(r) for r in unknown}
    open_ = [r for r in unknown if not later[id(r)]]
    if open_:
        return "fail", f"未説明の UNKNOWN が {len(open_)} 段（{open_[0].get('run_id')} {open_[0].get('stage_id')}）"
    note = f"（記録時 UNKNOWN の {len(unknown)} 段は、生の出力から {', '.join(sorted(set(later.values())))} と説明できる）" if unknown else ""
    finished = [r for r in ledger.db.execute("SELECT id FROM runs WHERE state='passed'").fetchall()
                if any(x.get("run_id") == r[0] for x in rows)]
    if not finished:
        return "part", f"実席の段 {len(rows)} 件に未説明の UNKNOWN は0{note}。全段を通して合格した実席の run がまだ無い（zeyin run … --execute）"
    return "pass", f"実席の段 {len(rows)} 件に未説明の UNKNOWN は0{note}・全段を通した run {len(finished)} 件"


KINDS = {"restore": restore, "severity": severity, "calibration": calibration, "families": families,
         "assets": assets, "real-stages": real_stages}


def check(kind: str) -> tuple[str, str]:
    ledger = _ledger()
    try:
        return KINDS[kind](ledger)
    except Exception as e:  # 記録が読めないのは、合格の理由にならない
        return "part", f"証拠を読めない: {type(e).__name__}: {e}"[:300]
    finally:
        ledger.close()
