"""見張り（zeyin watch）：安く、オフラインで、何も変えない点検だけを集める。①失敗が見える。

失敗（fail）は直すまで仕事が正しく回らないもの、注意（warn）は人が見ておけばよいもの。
結果は state/watch.json（最新）と state/watch.jsonl（履歴、最後の 500 行）に残し、zeyin status が最新とその古さを出す。
点検そのものが落ちても、落ちたこと自体を失敗として残す。
"""
from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..engine.paths import home

KEEP = 500
STALE_MIN = 180  # 時計は1時間ごと。3時間を過ぎて新しい結果が無ければ、見張り自体が止まっている


def _folder() -> Path:
    path = home() / "state"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _checks():
    """（名前, 関数）。関数は (level, detail, next) を返す。level は ok・warn・fail・skip。"""

    def ledger():
        from ..engine.ledger import Ledger
        from ..govern import audit
        if not (home() / "ledger.db").exists():
            return "skip", "台帳がまだ無い", None
        bad = [m for m in Ledger().verify(audit.Checkpoints()) if "控えが無い" not in m]
        return ("fail", "; ".join(bad)[:400], "zeyin runbook audit") if bad else ("ok", "監査の鎖はつながっている", None)

    def runs():
        from ..engine.ledger import Ledger
        from ..engine import stop
        if not (home() / "ledger.db").exists():
            return "skip", "台帳がまだ無い", None
        ledger = Ledger()
        rows = [ledger.status(r["id"]) for r in ledger.all("SELECT id FROM runs ORDER BY rowid DESC LIMIT 200")]
        # 動いている run の「実行中」は普通。動いていない run に残った実行中・意図だけ・不明は、結果が分からない
        moving = ("planned", "waiting", "running", "judging")
        unknown = [r["id"] for r in rows if any(e["state"] == "unknown" or (e["state"] in ("intent", "running") and r["phase"] not in moving) for e in r["effects"])]
        if unknown:
            return "fail", f"結果の分からない変更がある: {', '.join(unknown[:5])}", "zeyin run show " + unknown[0]
        if stop.closed():
            return "warn", "全体停止中（受付が閉じている）。開け直すのは本人だけ", "zeyin runbook stop"
        return "ok", "結果の分からない変更は無い", None

    def scheduler():
        from . import services
        got = services.state()
        if got["state"] == "running":
            return "ok", f"pueued pid {got['pid']}・待ちの仕事 {got['waiting']}", None
        # 起動時の単位を書いた機械では、常駐は居るはずの物。居なければ「入っていない」ではなく失敗
        expected = services.UNIT in ((services.saved() or {}).get("units") or {})
        if got["state"] == "dead" or expected:
            return "fail", "pueued が止まっている" + ("（起動時の単位を書いた機械なのに居ない）" if got["state"] != "dead" else ""), "zeyin env service --execute"
        return "warn", "pueued が入っていない", "zeyin env service --execute"

    def boot():
        from . import services
        got = services.saved()
        if not got:
            return "skip", "起動時の単位は書いていない", None
        lost = services.drift(got)
        if lost:
            return "fail", f"起動時の単位が消えた・変わった: {', '.join(lost)}", "zeyin env service --execute"
        why = services.forgets_on_reboot()
        if why:
            return "warn", f"単位はあるが、この機械は再起動で忘れる（{why}）。起動時に動く仕組みから戻す", "zeyin env service --boot"
        return "ok", "起動時の単位は書いたとおり", None

    def environment():
        from . import env
        try:
            env.manifest()
        except env.EnvError:
            return "skip", "作業環境の目録がまだ無い（zeyin env capture）", None
        got = env.verify()
        if got["bad"]:
            return "fail", f"必須の道具がそろっていない: {', '.join(got['bad'])}", "zeyin env plan"
        if got["optional_missing"]:
            return "warn", f"任意の道具が無い: {', '.join(got['optional_missing'])}", "zeyin env plan"
        return "ok", f"{len(got['tools'])} 個の道具が目録どおり", None

    def distribution():
        from . import dist
        try:
            got = dist.status()
        except Exception as e:  # noqa: BLE001 — 配布先の記述が壊れていても、他の点検は続ける
            return "warn", f"配布先を読めない: {type(e).__name__}: {e}"[:300], "zeyin dist status"
        open_ = got.get("open") or []
        return ("warn", f"合っていない配布先 {len(open_)} 件", "zeyin dist status") if open_ else ("ok", "配布先は合っている", None)

    def seats():
        from ..cockpit import seats as cockpit
        soon = [name for name, seat in cockpit.all_seats().items() if cockpit.expiring(seat)]
        return ("warn", f"期限が近い席: {', '.join(soon)}", "zeyin doctor") if soon else ("ok", "期限が近い席は無い", None)

    def disk():
        free = shutil.disk_usage(home()).free / 2**30
        return ("warn", f"空きが {free:.1f} GiB しかない", None) if free < 2 else ("ok", f"空き {free:.1f} GiB", None)

    return [("ledger", ledger), ("runs", runs), ("scheduler", scheduler), ("boot", boot), ("environment", environment), ("distribution", distribution), ("seats", seats), ("disk", disk)]


def run(record: bool = True) -> dict:
    rows = []
    for name, check in _checks():
        try:
            level, detail, step = check()
        except Exception as e:  # noqa: BLE001 — 点検が落ちたことも失敗として見せる
            level, detail, step = "fail", f"点検が落ちた: {type(e).__name__}: {e}"[:400], "zeyin doctor"
        rows.append({"check": name, "level": level, "detail": detail, "next": step})
    got = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "principal": os.environ.get("ZEYIN_PRINCIPAL") or None,
           "ok": not any(r["level"] == "fail" for r in rows),
           "fails": sum(r["level"] == "fail" for r in rows), "warns": sum(r["level"] == "warn" for r in rows), "checks": rows}
    if record:
        folder = _folder()
        temp = folder / ".watch.json.new"
        temp.write_text(json.dumps(got, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, folder / "watch.json")
        history = folder / "watch.jsonl"
        lines = history.read_text(encoding="utf-8").splitlines()[-(KEEP - 1):] if history.exists() else []
        brief = {k: got[k] for k in ("at", "ok", "fails", "warns")} | {"bad": [r["check"] for r in rows if r["level"] == "fail"]}
        temp = folder / ".watch.jsonl.new"
        temp.write_text("\n".join([*lines, json.dumps(brief, ensure_ascii=False)]) + "\n", encoding="utf-8")
        os.replace(temp, history)
    return got


def last(now: datetime | None = None) -> dict | None:
    """最後の見張りの結果と、その古さ（分）。古すぎれば stale。"""
    path = home() / "state" / "watch.json"
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        at = datetime.fromisoformat(got["at"])
    except (OSError, ValueError, KeyError):
        return None
    age = int(((now or datetime.now(timezone.utc)) - at).total_seconds() // 60)
    return {"at": got["at"], "age_min": age, "stale": age > STALE_MIN, "ok": got.get("ok"), "fails": got.get("fails", 0), "warns": got.get("warns", 0),
            "bad": [r["check"] for r in got.get("checks", []) if r.get("level") == "fail"]}
