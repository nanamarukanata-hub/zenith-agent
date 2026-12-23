"""権限の判定。拒否が勝ち、次に「聞く」、最後に許可。どの規則にも当たらなければ拒否。

条件の needs は、席について適合試験で確かめた能力。段位（L0〜L3）は表示だけに使い、判定には使わない。
止める操作（run.stop）は、誰に対しても常に許す。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

PRINCIPALS = ("owner", "pilot", "bridge", "scheduler", "unknown")


def principal(env=None, tty: bool | None = None) -> str:
    """誰が命令したか。席の中（ZEYIN_STAGE）から呼ばれたら、何と名乗っても搭乗者とする。"""
    env = os.environ if env is None else env
    if env.get("ZEYIN_STAGE"):
        return "pilot"
    named = env.get("ZEYIN_PRINCIPAL", "").strip().lower()
    if named:
        return named if named in PRINCIPALS else "unknown"
    return "owner" if (sys.stdin.isatty() if tty is None else tty) else "unknown"


def _match(key, request, expected) -> bool:
    if key == "needs":
        wanted = expected if isinstance(expected, list) else [expected]
        return set(wanted) <= set(request.get("capabilities") or ())
    actual = request.get(key)
    return actual in expected if isinstance(expected, list) else actual == expected


def _usable(approval, request, never_standing, now) -> bool:
    if approval["action"] != request["action"] or approval["scope"] != request.get("scope") or approval["uses_left"] < 1:
        return False
    if now >= datetime.fromisoformat(approval["expires_at"]):
        return False
    if approval["standing"]:
        return request["action"] not in never_standing
    return approval["request_sha256"] == request.get("request_sha256")


def advisory_plan(value: dict | None) -> bool:
    """A plan is descriptive. It cannot carry authority, dispatch fields or nested operations."""
    lists = ("steps", "files", "tests", "unknowns")
    return (isinstance(value, dict) and set(value) == {"summary", *lists}
            and isinstance(value["summary"], str) and bool(value["summary"].strip())
            and all(isinstance(value[k], list) and all(isinstance(v, str) for v in value[k]) for k in lists))


def decide(policy: dict, request: dict, approvals=(), now: datetime | None = None) -> dict:
    action = request["action"]
    hits = [r for r in policy["rules"] if action in r["action"] and all(_match(k, request, v) for k, v in r["when"].items())]

    def result(decision, rule, why, approval=None):
        return {"decision": decision, "rule": rule, "why": why, "approval": approval}

    for rule in hits:  # 出どころ不明の拒否は、プロファイルより先に見せる
        if rule["effect"] == "deny" and rule["when"].get("principal") == "unknown":
            return result("deny", rule["id"], rule["why"])
    if action != "run.stop" and request.get("principal") != "owner":
        if action not in policy["profiles"].get(request.get("profile"), []):
            return result("deny", "PROFILE", f"プロファイル {request.get('profile')} に {action} が無い")
    for effect in ("deny", "ask", "allow"):
        for rule in hits:
            if rule["effect"] != effect:
                continue
            if effect == "ask":
                for a in approvals:
                    if now and _usable(a, request, policy["never_standing"], now):
                        return result("allow", rule["id"], "承認済み", a["id"])
            return result(effect, rule["id"], rule["why"])
    return result("deny", "DEFAULT", "どの規則にも当たらない")
