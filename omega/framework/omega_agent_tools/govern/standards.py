"""基準の重大度の確定と、盲検に使った2回の判定の照合。標本の本文を扱わない。"""
from __future__ import annotations

import json
import re

from ..engine import gates
from ..engine.ledger import Conflict
from . import audit


def catalogue(ledger):
    rules = gates.severities()
    version = audit.digest(rules)
    row = ledger.one("SELECT value FROM meta WHERE key=?", ("standards",))
    saved = json.loads(row[0]) if row else None
    if saved:
        event = next((e for e in reversed(ledger.events()) if e["type"] == "governance.changed"
                      and e["object"]["kind"] == "standards"), None)
        if not event or event["object"]["sha256"] != audit.digest(saved):
            raise Conflict("基準と監査記録が合わない")
    active = bool(saved and saved["version"] == version)
    levels = saved["levels"] if active else {k: r["severity"] for k, r in rules.items()}
    return {"version": version, "confirmed": active, "levels": levels,
            "rules": [{**r, "severity": levels[k], "severity_confirmed": active} for k, r in rules.items()]}


def confirm(ledger, data, principal):
    if principal != "owner":
        raise PermissionError("重大度を確定できるのは本人だけ")
    with ledger.tx():
        current = catalogue(ledger)
        if not isinstance(data, dict) or data.get("version") != current["version"]:
            raise Conflict("基準の版が違う")
        levels = data.get("levels")
        if not isinstance(levels, dict) or levels.keys() != current["levels"].keys() or any(
                v not in ("fatal", "must_fix", "optional", "pre_existing") for v in levels.values()):
            raise Conflict("全条文の重大度を指定する")
        record = {"version": current["version"], "levels": levels}
        ledger.db.execute("INSERT OR REPLACE INTO meta VALUES('standards',?)", (json.dumps(record),))
        ledger.event("governance.changed", ref=("standards", current["version"], audit.digest(record)),
                     outcome="confirmed", principal=principal)
    return catalogue(ledger)


def read(path):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("項目が重複している")
        return dict(pairs)
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def calibrate(truth, first, second):
    """3つの表を標本のハッシュで結ぶ。各回に独立に上限を適用する。"""
    if (not isinstance(truth, dict) or len(truth) != 20 or list(truth.values()).count("pass") != 10
            or "fatal" not in truth.values() or any(v not in ("pass", "reject", "fatal") for v in truth.values())
            or any(not re.fullmatch("[0-9a-f]{64}", k) for k in truth)):
        raise ValueError("異なる標本20件の SHA-256 と本人の判定が必要（合格10、不合格10、致命的を含む）")
    rounds = []
    for marks in (first, second):
        if not isinstance(marks, dict) or marks.keys() != truth.keys() or any(v not in ("pass", "reject") for v in marks.values()):
            raise ValueError("2回とも同じ標本を全件、pass または reject で判定する")
        rounds.append({"errors": sum((truth[k] == "pass") != (v == "pass") for k, v in marks.items()),
                       "fatal_misses": sum(v == "pass" and truth[k] == "fatal" for k, v in marks.items())})
    drift = sum(first[k] != second[k] for k in truth)
    return {"rounds": rounds, "disagreements": drift, "advisory_only": True,
            "ok": not drift and all(r["errors"] <= 1 and not r["fatal_misses"] for r in rounds)}
