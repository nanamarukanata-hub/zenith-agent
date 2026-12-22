"""スーツ自身の点検。通信もモデルも使わない。どれか1つでも壊れていれば落ちる。"""
from __future__ import annotations

import ast
import os
import subprocess
import tempfile
from pathlib import Path

from ..engine import contracts, gates
from ..engine.paths import codes, limits, load, suit_root
from ..govern import audit, protected

# 子プロセスを起こしてよい場所。増えたら、どうして要るかを確かめてから足す。
SPAWN_OK = {"engine/stage.py", "engine/isolate.py", "cockpit/seats.py", "brain/store.py", "supply/env.py", "supply/guard.py", "supply/release.py", "supply/selfcheck.py",
            "supply/backup.py", "supply/launchers.py", "govern/approval.py", "ui/cli.py",
            "supply/services.py",  # 機械の常駐（pueued）だけ。席は起こさない。machine.install の判定と台帳を通る
            "ui/mcp.py",  # MCP の入口。決まった形の zeyin 命令を bridge として呼ぶだけ。席は zeyin の中の段が起こす
            "govern/acceptance.py"}  # 受入試験。複製の試験を python で流し、git で版を読むだけ。席は起こさない
CORE = ("engine", "govern", "cockpit", "brain", "supply", "ui")


def _spawns() -> list[str]:
    base, out = Path(__file__).resolve().parents[1], []
    for folder in CORE:
        for path in sorted((base / folder).rglob("*.py")):
            rel = str(path.relative_to(base))
            if rel in SPAWN_OK:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                name = ast.unparse(node.func) if isinstance(node, ast.Call) else ""
                if name.startswith("subprocess.") or name in ("os.system", "os.popen", "os.execv", "os.execve", "os.spawnv", "Popen"):
                    out.append(f"{rel}:{node.lineno}")
    return out


def _examples() -> list[str]:
    bad = []
    for e in load("contracts/examples.yaml")["examples"]:
        if e["ok"] == bool(contracts.check(e["contract"], e["data"])):
            bad.append(e["why"])
    return bad


def _ledger() -> list[str]:
    from ..engine.ledger import Ledger
    old = {k: os.environ.get(k) for k in ("ZEYIN_HOME", "ZEYIN_CHECKPOINTS")}
    with tempfile.TemporaryDirectory(prefix="zeyin-selfcheck-") as tmp:
        try:
            os.environ["ZEYIN_HOME"], os.environ["ZEYIN_CHECKPOINTS"] = tmp + "/home", tmp + "/checkpoints"
            ledger, store = Ledger(), audit.Checkpoints()
            for n in range(3):
                with ledger.tx():
                    ledger.event("governance.changed", ref=("check", str(n)), outcome="ok")
            ledger.checkpoint(store)
            clean = ledger.verify(store)
            events = ledger.events()
            tampered = audit.verify([events[0], {**events[1], "outcome": "x"}, events[2]])
            ledger.close()
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    return clean + ([] if tampered else ["改竄を見つけられない"])


def _standards() -> list[str]:
    return [f"{s.get('id')}: {p}" for s in gates.severities().values() for p in contracts.check("standard", s)]


def _seats() -> list[str]:
    from ..cockpit import seats
    out = []
    for path in sorted((suit_root() / "seats").glob("*.yaml")):
        out += [f"{path.stem}: {p}" for p in contracts.check("seat", load(f"seats/{path.name}"))]
    return out + ([] if seats.all_seats() else ["席の定義が1つも無い"])


def _cgroup() -> list[str]:
    from ..engine.stage import cgroup_ready
    return [] if cgroup_ready() else ["cgroup v2 に子グループを作れない。停止を確かめられないので、止めた run は STOP_UNCONFIRMED になる"]


def _env_manifest() -> list[str]:
    from . import env
    import yaml
    return env.check(yaml.safe_load((suit_root() / "equipment/environment.yaml").read_text(encoding="utf-8")))


def _docs() -> list[str]:
    need = ["harness/PILOT.md"] + [f"seats/roles/{r}.md" for r in ("planner", "implementer", "reviewer", "continuity", "writer", "editor", "sources", "synthesis", "fact-check", "partner")]
    from ..govern import runbooks
    return [f"無い: {n}" for n in need if not (suit_root() / n).is_file()] + runbooks.problems()


CHECKS = (
    ("契約の見本", _examples, True), ("失敗の語彙", lambda: [] if set(contracts.load()["$defs"]["failure"]["properties"]["class"]["enum"]) == set(codes()["exit"]) else ["型と表が違う"], True),
    ("方針", lambda: contracts.check("policy", load("governance/policy.yaml")), True), ("基準", _standards, True), ("席の定義", _seats, True), ("役割と規律の文", _docs, True),
    ("数値", lambda: [] if limits()["max_auto_retries"] <= 2 else ["自動の再試行が多すぎる"], True), ("台帳と監査", _ledger, True),
    ("子を起こす場所", _spawns, True), ("環境の目録", _env_manifest, True),
    ("止めたことの確認", _cgroup, False), ("保護対象", lambda: [] if protected.ready() else ["空欄がある。実際の案件は登録できない（使い捨ての試走はできる）"], False),
)


def run() -> dict:
    rows = []
    for name, check, required in CHECKS:
        try:
            problems = check()
        except Exception as e:  # 点検そのものが動かないのは、不合格
            problems, required = [f"{type(e).__name__}: {e}"], True
        rows.append({"check": name, "state": "合格" if not problems else "不合格" if required else "注意", "problems": problems[:5]})
    return {"ok": all(r["state"] != "不合格" for r in rows), "rows": rows}


def suite(root: Path) -> dict:
    """リポジトリにいるときは、試験一式も流す。"""
    import sys
    done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], cwd=root, capture_output=True, text=True, timeout=1800)
    return {"ok": done.returncode == 0, "tail": done.stderr.strip().splitlines()[-3:]}
