"""zeyin mcp：MCP が使える AI なら、どれでも ZEYIN に乗れる入口（stdio、標準ライブラリだけ）。

道具は、決まった形の zeyin 命令に写すだけ。自由な引数の列は受けない（値は --opt=値 の形で渡し、依頼文は -- の後に置く）。
子の命令は必ず bridge として動く。bridge は昇格・公開・規則の変更・採用ができず（R-015）、道具も入れられない（machine.install が無い）。
本人だけの操作（approve・accept・reject・launchers・control・effect apply・rule）は、道具として出さない。
止める（zeyin_stop）は誰にでも出す（② 止まれる）。実行は予行の番号（expect_plan）が要り、席を起こす実行は裏で走らせて、すぐ返す。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

LIMIT = 200_000
PRINCIPAL = "bridge"


def _s(desc, **kw):
    return {"type": "string", "description": desc, **kw}


TOOLS = {
    "zeyin_status": ("受付・動作中の run・子の数を見る", {}, lambda a: ["status"]),
    "zeyin_runs": ("run の一覧", {}, lambda a: ["run", "list"]),
    "zeyin_run_show": ("run の段・候補・反映・失敗を見る", {"run": _s("run の番号")}, lambda a: ["run", "show", _need(a, "run")]),
    "zeyin_team": ("段取り→実装→別系統のレビューでコードを直す。execute を付けなければ予行だけで、計画と番号（plan_digest）を返す。"
                   "実行するには、その番号を expect_plan に渡して execute=true。実行は裏で走り、zeyin_runs と zeyin_run_show で追う。",
                   {"task": _s("依頼文"), "repo": _s("リポジトリのフォルダ"), "test": {"type": "array", "items": {"type": "string"}, "description": "合否を決める試験の命令"},
                    "disposable": {"type": "boolean", "description": "使い捨てのリポジトリとして扱う"}, "allow_edits": {"type": "boolean"},
                    "execute": {"type": "boolean"}, "expect_plan": _s("予行が返した番号")},
                   lambda a: _team(a)),
    "zeyin_stop": ("run を止める（run を渡す）か、全体の受付を閉じる（all=true。開け直すのは本人だけ）",
                   {"run": _s("止める run"), "all": {"type": "boolean"}}, lambda a: ["stop", "--all"] if a.get("all") else ["stop", "--now", _need(a, "run")]),
    "zeyin_history": ("候補の世代・採否・ゲートの履歴", {"run": _s("run の番号")}, lambda a: ["history", "--", _need(a, "run")]),
    "zeyin_verify": ("run の検証を、モデルを呼ばずに計算し直す", {"run": _s("run の番号")}, lambda a: ["verify", _need(a, "run")]),
    "zeyin_watch": ("最後の見張りの結果（last=true）か、いま点検し直した結果。何も変えない", {"last": {"type": "boolean"}},
                    lambda a: ["watch", "--last"] if a.get("last") else ["watch"]),
    "zeyin_doctor": ("席の実体・版・搭乗証・期限、機械の空き、止まった常駐や合っていない配布先", {}, lambda a: ["doctor"]),
    "zeyin_selfcheck": ("スーツ自身の点検（オフライン）", {}, lambda a: ["selfcheck"]),
    "zeyin_env": ("作業環境を目録と比べる（plan は入れる物の予行、verify は必須がそろうか）。何も変えない",
                  {"what": {"type": "string", "enum": ["plan", "verify"]}}, lambda a: ["env", _pick(a, "what", ("plan", "verify"), "plan")]),
    "zeyin_dist_status": ("配布先ごとの状態", {}, lambda a: ["dist", "status"]),
    "zeyin_runbook": ("手順書を引く。名前か失敗の種類（AUTH_EXPIRED など）。無ければ一覧", {"name": _s("手順書の名前か失敗の種類")},
                      lambda a: ["runbook"] + ([str(a["name"])] if a.get("name") else [])),
    "zeyin_brain_query": ("記憶を引く。領域（coding か writing）が要る", {"terms": _s("引く語（空白区切り）"), "domain": {"type": "string", "enum": ["coding", "writing"]}},
                          lambda a: ["brain", "query", f"--domain={_pick(a, 'domain', ('coding', 'writing'), None)}", "--", *_need(a, "terms").split()]),
    "zeyin_audit_verify": ("台帳の監査の鎖を確かめる", {}, lambda a: ["audit", "verify"]),
}
REQUIRED = {"zeyin_history": ["run"], "zeyin_run_show": ["run"], "zeyin_team": ["task"], "zeyin_verify": ["run"], "zeyin_brain_query": ["terms", "domain"]}


class Refused(ValueError):
    pass


def _need(a: dict, key: str) -> str:
    value = str(a.get(key) or "").strip()
    if not value:
        raise Refused(f"{key} が要る")
    return value


def _pick(a: dict, key: str, allowed: tuple, default):
    value = a.get(key) or default
    if value not in allowed:
        raise Refused(f"{key} は {'・'.join(allowed)} のどれか")
    return value


def _team(a: dict) -> list[str]:
    argv = ["team"]
    if a.get("repo"):
        argv.append(f"--repo={a['repo']}")
    argv += [f"--test={t}" for t in a.get("test") or []]
    if a.get("disposable"):
        argv.append("--disposable")
    if a.get("allow_edits"):
        argv.append("--allow-edits")
    if a.get("execute"):
        argv += ["--execute", f"--expect-plan={_need(a, 'expect_plan')}"]
    return argv + ["--", _need(a, "task")]


def child_env(base: dict | None = None) -> dict:
    """子は必ず bridge。席の中（ZEYIN_STAGE）から呼ばれても、名乗りを上書きさせない。"""
    env = {k: v for k, v in (os.environ if base is None else base).items() if k not in ("ZEYIN_STAGE", "ZEYIN_PRINCIPAL")}
    return env | {"ZEYIN_PRINCIPAL": PRINCIPAL, "NO_COLOR": "1"}


def _argv(tool: str, args: dict) -> list[str]:
    if tool not in TOOLS:
        raise LookupError(f"unknown tool: {tool}")
    return TOOLS[tool][2](args or {})


def call(tool: str, args: dict, env: dict | None = None) -> tuple[str, bool]:
    if (os.environ if env is None else env).get("ZEYIN_STAGE"):
        # 席の設定（~/.claude.json・~/.codex/config.toml）にこの入口があると、仕事の中の席から別の仕事を起こせてしまう。席の中では何もしない
        raise Refused("席の中（ZEYIN_STAGE）からは、この入口を使えない。仕事の中から仕事を起こさない")
    argv = _argv(tool, args)
    command = [sys.executable, "-m", "omega_agent_tools.ui.cli", *argv, "--json"]
    if tool == "zeyin_team" and args.get("execute"):
        # 席を起こす実行は長い。待たずに裏で走らせ、出力はファイルへ。止めるのは zeyin_stop
        from ..engine.paths import home
        folder = home() / "state" / "mcp"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        log = folder / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-team.json")
        with open(log, "w", encoding="utf-8") as out:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=child_env(), start_new_session=True)
        return json.dumps({"started": True, "pid": child.pid, "output": str(log), "next": "zeyin_runs → zeyin_run_show。止めるなら zeyin_stop"}, ensure_ascii=False), False
    done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600, env=child_env())
    text = done.stdout.strip()
    # 終了コードは封筒（exit_code）に入る。11（承認待ち）や 1（不合格）は答えであって、道具の失敗ではない
    return (text[:LIMIT], False) if text else (f"zeyin 終了コード {done.returncode}: {done.stderr.strip()[-4000:]}", True)


def describe() -> list[dict]:
    rows = []
    for name, (desc, props, _) in TOOLS.items():
        rows.append({"name": name, "description": desc, "inputSchema": {"type": "object", "properties": props, "required": REQUIRED.get(name, [])}})
    return rows


def handle(msg: dict):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        from .. import __version__
        version = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        return {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": "zeyin", "version": __version__},
                "instructions": "ZEYIN Agent. Preview first (zeyin_team without execute), then execute with the returned plan_digest. "
                                "You act as the bridge origin: you cannot accept, approve, publish or change rules. zeyin_stop always works."}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": describe()}
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            text, bad = call(params.get("name"), params.get("arguments") or {})
        except Refused as e:
            text, bad = str(e), True
        except subprocess.TimeoutExpired:
            text, bad = "zeyin が 600 秒で返らなかった", True
        return {"content": [{"type": "text", "text": text}], "isError": bad}
    if mid is None:
        return None
    raise LookupError(f"method not found: {method}")


def serve(stdin=None, stdout=None) -> None:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        try:
            result = handle(msg)
            reply = None if msg.get("id") is None else {"jsonrpc": "2.0", "id": msg["id"], "result": result}
        except LookupError as e:
            reply = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32601, "message": str(e)}}
        except Exception as e:  # noqa: BLE001 — 落ちずに相手へ返す
            reply = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False, default=str) + "\n")
            stdout.flush()


def config(host: str) -> str:
    """各 AI の CLI に、この入口を登録する書き方。いま動いている環境の python を使う。"""
    py, args = sys.executable, ["-m", "omega_agent_tools.ui.mcp"]
    if host == "claude":
        return f"claude mcp add zeyin --scope user -- {py} {' '.join(args)}"
    if host == "codex":
        return f'[mcp_servers.zeyin]\ncommand = {json.dumps(py)}\nargs = {json.dumps(args)}\n# ~/.codex/config.toml に足す'
    if host == "opencode":
        return json.dumps({"mcp": {"zeyin": {"type": "local", "command": [py, *args], "enabled": True}}}, ensure_ascii=False, indent=1) + "\n// opencode.json に足す"
    if host == "json":
        return json.dumps({"mcpServers": {"zeyin": {"command": py, "args": args}}}, ensure_ascii=False, indent=1)
    raise ValueError(f"host は claude・codex・opencode・json のどれか: {host}")


if __name__ == "__main__":
    serve()
