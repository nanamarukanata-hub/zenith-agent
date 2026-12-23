"""RP。毎ターン、発話と状態の差分をいっしょに保存する。席の会話履歴には頼らない。

  turns.jsonl  … ターンの木（親を指す）。追記だけ。巻き戻しても枝は消さない
  session.json … いまの先頭と、席と、照合の記録
状態は、根から先頭までの差分を当て直せば必ず作れる。鍵が「knows.<人物>.<事柄>」のものは、その人物の席にだけ見せる。
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from ..engine import stop
from ..engine.ledger import Conflict, now
from ..engine.paths import limits
from ..engine.run import Flow, Halt, folder
from ..engine.stage import write_json
from ..govern import audit
from . import packet, seats

HISTORY = 12  # 席に見せる直近のターン数。これより前は状態だけで伝える


class Session:
    def __init__(self, engine, run_id):
        self.engine, self.run_id, self.where = engine, run_id, folder(run_id)
        self.path = self.where / "session.json"
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None

    # --- 始める ---------------------------------------------------------------
    @classmethod
    def open(cls, engine, task, *, principal, expect=None) -> "Session":
        run_id = engine.start("rp", task, principal=principal, expect=expect)
        s = cls(engine, run_id)
        s.data = {"head": None, "seat": task["seats"]["partner"], "initial": task.get("state") or {}, "since_check": 0, "closed": False}
        (s.where / "turns.jsonl").write_text("")
        s._save()
        return s

    def _save(self):
        write_json(self.path, self.data)

    # --- 木 ---------------------------------------------------------------------
    def turns(self) -> dict[str, dict]:
        rows = {}
        for line in (self.where / "turns.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            body = {k: v for k, v in row.items() if k != "hash"}
            if audit.digest(body) != row["hash"]:
                raise Conflict(f"ターンの記録が書き換わっている: {row.get('id')}")
            rows[row["id"]] = row
        return rows

    def path_to(self, head) -> list[dict]:
        rows, out = self.turns(), []
        while head:
            if head not in rows:
                raise Conflict(f"ターンが無い: {head}")
            out.append(rows[head])
            head = rows[head]["parent"]
        return out[::-1]

    def state(self, head="now") -> dict:
        """根から当て直した状態。保存してある値は使わない。"""
        state = dict(self.data["initial"])
        for row in self.path_to(self.data["head"] if head == "now" else head):
            for key, value in row["delta"].items():
                if value is None:
                    state.pop(key, None)
                else:
                    state[key] = value
        return dict(sorted(state.items()))

    def view(self, who) -> dict:
        """その人物の席に見せてよい状態。ほかの人物の知識は隠す。"""
        return {k: v for k, v in self.state().items() if not k.startswith("knows.") or k.startswith(f"knows.{who}.")}

    def check(self) -> None:
        """10ターンごと・交代・終了のとき、履歴から作り直した状態と、各ターンに残した状態の指紋を照合する。"""
        state = dict(self.data["initial"])
        for row in self.path_to(self.data["head"]):
            for key, value in row["delta"].items():
                state.pop(key, None) if value is None else state.__setitem__(key, value)
            if audit.digest(dict(sorted(state.items()))) != row["state_sha256"]:
                raise Conflict(f"状態が履歴と合わない: {row['id']}")
        self.data["since_check"] = 0
        self._save()

    # --- ターン -----------------------------------------------------------------
    def add(self, who, speech, delta, seat=None) -> dict:
        parent = self.data["head"]
        state = self.state()
        for key, value in delta.items():
            if value is None:
                state.pop(key, None)
            else:
                state[key] = value
        body = {"id": "T-" + uuid.uuid4().hex[:8], "parent": parent, "who": who, "speech": speech, "delta": delta, "seat": seat,
                "state_sha256": audit.digest(dict(sorted(state.items()))), "at": now()}
        row = {**body, "hash": audit.digest(body)}
        # 発話と状態を1行でいっしょに書いてから、先頭を動かす。途中で落ちても、半分だけのターンは残らない。
        with open(self.where / "turns.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.data["head"] = row["id"]
        self.data["since_check"] += 1
        self._save()
        if self.data["since_check"] >= limits()["rp_state_commit_turns"]:
            self.check()
        return row

    def owner(self, who, text, delta=None) -> dict:
        self._open()
        return self.add(who, text, delta or {})

    def _open(self):
        if self.data["closed"]:
            raise Conflict("この RP は終わっている")

    def reply(self, *, principal) -> dict:
        """相手役の1ターン。検査に通ったものだけを、発話と状態の両方で保存する。"""
        self._open()
        run = self.engine.ledger.run(self.run_id)
        task, planned = (json.loads((self.where / n).read_text(encoding="utf-8")) for n in ("task.json", "plan.json"))
        self.engine.ledger.check_plan(self.run_id, planned, task)
        who = task["characters"][0] if task.get("characters") else "相手"
        spec = {**planned["stages"][0], "seat": self.data["seat"]}
        if spec["seat"] != planned["stages"][0]["seat"]:
            seat = seats.get(spec["seat"])
            spec |= {"seat_sha256": self.data.get("seat_sha256"), "family": seat["pilot"]["family"], "model": seat["pilot"]["model"]}
        if stop.closed():
            raise Halt("STOPPED", "全体が停止中（解除は本人だけ）", "STOP", "stopped")
        for flag in stop.flags(self.run_id):
            flag.unlink(missing_ok=True)
        if run["state"] != "running":
            self.engine.ledger.move_run(self.run_id, "running", principal=principal)
        generation = self.engine.ledger.run(self.run_id)["generation"]
        flow = Flow(self.engine, run, task, planned, self.where, generation, principal)
        flow.extra = [packet.part("state", "いまの状態", json.dumps(self.view(who), ensure_ascii=False, indent=1), "writing", "owner"),
                      packet.part("source", "直近のやりとり", "\n".join(f"{r['who']}: {r['speech']}" for r in self.path_to(self.data["head"])[-HISTORY:]) or "（まだ無い）", "writing", "untrusted")]
        if task.get("persona"):
            flow.extra.append(packet.part("persona", who, task["persona"], "writing", "owner"))
        head = self.data["head"]
        stage_id = f"turn-{len(self.turns()):04d}-{uuid.uuid4().hex[:4]}"
        try:
            text = flow.stage(stage_id, spec)
        except Halt as e:
            self.engine._finish(self.run_id, e.state, e.exit, e.failure, principal)
            self.engine.ledger.export(self.run_id, self.where)
            raise
        if self.engine.ledger.run(self.run_id)["generation"] != generation or self.data["head"] != head:
            raise Conflict("席の交代か巻き戻しの前の返答なので、採らない")
        got = packet.last_json(text) or {}
        speech, delta = got.get("speech"), got.get("state", {})
        if not isinstance(speech, str) or not speech.strip() or not isinstance(delta, dict):
            raise Halt("CONTRACT_VIOLATION", "返答に speech と state が無い", stage_id)
        for key in delta:
            if key.startswith("knows.") and not key.startswith(f"knows.{who}."):
                raise Halt("CONTRACT_VIOLATION", f"ほかの人物の知識を書き換えようとした: {key}", stage_id)
        row = self.add(who, speech.strip(), delta, spec["seat"])
        self.engine.ledger.export(self.run_id, self.where)
        return row

    # --- 本人の操作 -------------------------------------------------------------
    def _bump(self, what, ref):
        ledger = self.engine.ledger
        with ledger.tx():
            ledger.bump(self.run_id)
            ledger.event("run.state", ref=("turn", str(ref)), outcome=what, run_id=self.run_id, principal="owner")

    def rewind(self, turn_id) -> dict:
        """その時点から枝を作る。前の枝は消さないが、検索・要約・状態のどこにも出さない。"""
        if turn_id not in {r["id"] for r in self.path_to(self.data["head"])}:
            raise Conflict("いまの枝に無いターンへは戻れない")
        self._bump("rewind", turn_id)
        self.data["head"] = turn_id
        self._save()
        return self.state()

    def back(self, what) -> dict:
        """直前の相手のターンを取り消す（redo は同じ親から別案、reject は却下）。"""
        row = self.turns().get(self.data["head"])
        if not row or not row["seat"]:
            raise Conflict("取り消せる相手のターンが先頭に無い")
        self._bump(what, row["id"])
        self.data["head"] = row["parent"]
        self._save()
        return self.state()

    def swap(self, seat) -> None:
        self.check()
        definition = seats.get(seat)
        status, held, _ = seats.card(definition)
        if status == "none" or "propose" not in held["capabilities"]:
            raise Halt("CARD_INVALID", f"{seat} に有効な搭乗証が無い", "seat")
        self._bump("swap", seat)
        self.data["seat_sha256"] = audit.digest(definition)
        self.data["seat"] = seat
        self._save()

    def close(self) -> dict:
        """終わる。変わったことの一覧だけを返す。確定するかは本人が決める。"""
        self.check()
        start, end = self.data["initial"], self.state()
        changes = {k: {"前": start.get(k), "後": end.get(k)} for k in sorted(set(start) | set(end)) if start.get(k) != end.get(k)}
        write_json(self.where / "changes.json", changes)
        self.data["closed"] = True
        self._save()
        ledger = self.engine.ledger
        for state in (["running"] if ledger.run(self.run_id)["state"] != "running" else []) + ["judging", "passed"]:
            ledger.move_run(self.run_id, state, exit_code=0 if state == "passed" else None, principal="owner")
        self.engine.ledger.export(self.run_id, self.where)
        return changes

    def confirm(self, keys: list[str]) -> Path:
        """本人が認めた変化だけを、SAVE に書く。"""
        changes = json.loads((self.where / "changes.json").read_text(encoding="utf-8"))
        unknown = [k for k in keys if k not in changes]
        if unknown:
            raise Conflict(f"変化の一覧に無い項目: {unknown}")
        out = self.where / "SAVE.json"
        write_json(out, {**self.data["initial"], **{k: changes[k]["後"] for k in keys if changes[k]["後"] is not None}})
        return out
