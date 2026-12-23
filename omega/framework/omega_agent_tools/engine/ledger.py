"""台帳（主本）。採用は1つのトランザクションで決まる。

events.jsonl と status.json は、ここから作り直せる写し。写しを直しても、台帳は変わらない。
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from ..govern import audit
from . import contracts
from .paths import home

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, project TEXT NOT NULL, domain TEXT NOT NULL, template TEXT NOT NULL,
  state TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 0, exit_code INTEGER, body TEXT NOT NULL, failure TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stages(run_id TEXT NOT NULL REFERENCES runs(id), stage_id TEXT NOT NULL, attempt INTEGER NOT NULL,
  generation INTEGER NOT NULL, state TEXT NOT NULL, seat TEXT, request TEXT NOT NULL, result TEXT,
  PRIMARY KEY(run_id, stage_id, attempt));
CREATE TABLE IF NOT EXISTS candidates(id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), project TEXT NOT NULL,
  parent TEXT, sha256 TEXT NOT NULL, state TEXT NOT NULL, generation INTEGER NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS verdicts(n INTEGER PRIMARY KEY, candidate TEXT NOT NULL REFERENCES candidates(id), gate TEXT NOT NULL,
  result TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviews(candidate TEXT PRIMARY KEY REFERENCES candidates(id), body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS candidate_runs ON candidates(run_id);
CREATE INDEX IF NOT EXISTS verdict_candidates ON verdicts(candidate);
CREATE TABLE IF NOT EXISTS adoptions(n INTEGER PRIMARY KEY, project TEXT NOT NULL, candidate TEXT NOT NULL UNIQUE,
  parent TEXT, by TEXT NOT NULL, generation INTEGER NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS heads(project TEXT PRIMARY KEY, candidate TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, action TEXT NOT NULL, scope TEXT NOT NULL, body TEXT NOT NULL,
  uses_left INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS effects(id TEXT PRIMARY KEY, run_id TEXT, candidate TEXT, target TEXT NOT NULL, state TEXT NOT NULL,
  body TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS locks(project TEXT PRIMARY KEY, run_id TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, run_id TEXT, type TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS event_types ON events(type,seq);
CREATE TABLE IF NOT EXISTS sessions(id TEXT NOT NULL, turn INTEGER NOT NULL, branch TEXT NOT NULL, parent INTEGER, body TEXT NOT NULL,
  dropped INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(id, branch, turn));
"""
RUN_MOVES = {
    "planned": {"waiting", "running", "stopped", "failed"},
    "waiting": {"running", "stopped", "failed"},
    "running": {"judging", "waiting", "failed", "stopped", "rejected"},
    "judging": {"passed", "rejected", "failed", "stopped", "running"},
    "stopped": {"running", "waiting"}, "failed": {"running", "waiting"}, "passed": {"rejected"}, "rejected": set(),
}
CANDIDATE_MOVES = {
    "created": {"fixed", "withdrawn"}, "fixed": {"passed", "needs_work", "unverifiable", "rejected", "withdrawn"},
    "passed": {"adopted", "rejected", "withdrawn"}, "needs_work": {"rejected", "withdrawn"},
    "unverifiable": {"fixed", "rejected", "withdrawn"}, "adopted": {"rejected"}, "rejected": set(), "withdrawn": set(),
}
EFFECT_MOVES = {
    "not_requested": {"awaiting", "intent"}, "awaiting": {"intent", "not_requested"}, "intent": {"running", "not_applied"},
    "running": {"applied", "not_applied", "unknown"}, "unknown": {"applied", "not_applied"},
    "applied": {"rolled_back"}, "not_applied": {"intent"}, "rolled_back": set(),
}


class Conflict(ValueError):
    """別の候補が先に採用された・状態が進んだ・世代が古い。上書きしない。"""


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class Ledger:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or home() / "ledger.db")
        self.db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT OR IGNORE INTO meta VALUES('id',?)", (uuid.uuid4().hex,))
        self.path.chmod(0o600)

    def close(self):
        self.db.close()

    @property
    def id(self) -> str:
        return self.one("SELECT value FROM meta WHERE key='id'")["value"]

    @contextlib.contextmanager
    def tx(self):
        """全部書けるか、何も書かないか。"""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def one(self, sql, args=()):
        return self.db.execute(sql, args).fetchone()

    def all(self, sql, args=()):
        return self.db.execute(sql, args).fetchall()

    # --- 監査 -------------------------------------------------------------
    def event(self, kind: str, *, ref: tuple, outcome: str, run_id=None, stage_id=None, principal="engine", role=None,
              model=None, authority=None) -> dict:
        """tx() の中で呼ぶ。契約に合わない記録は例外になり、操作ごと取り消される。"""
        last = self.one("SELECT body FROM events ORDER BY seq DESC LIMIT 1")
        body = {"schema": "zeyin/event@1", "at": now(), "run_id": run_id, "stage_id": stage_id, "type": kind,
                "actor": {"principal": principal, "role": role, "model": model},
                "object": {"kind": ref[0], "ref": ref[1], "sha256": ref[2] if len(ref) > 2 else None},
                "authority": authority or {"decision": "allow", "rule": "ENGINE", "approval": None}, "outcome": outcome}
        event = audit.link(body, json.loads(last["body"]) if last else None)
        problems = contracts.check("event", event)
        if problems:
            raise ValueError(f"監査の記録が契約に合わない: {problems}")
        self.db.execute("INSERT INTO events VALUES(?,?,?,?)", (event["seq"], run_id, kind, _json(event)))
        return event

    def events(self, run_id=None) -> list[dict]:
        rows = self.all("SELECT body FROM events WHERE run_id=? ORDER BY seq", (run_id,)) if run_id else \
            self.all("SELECT body FROM events ORDER BY seq")
        return [json.loads(r["body"]) for r in rows]

    def head(self) -> tuple[int, str]:
        row = self.one("SELECT seq, body FROM events ORDER BY seq DESC LIMIT 1")
        return (row["seq"] + 1, json.loads(row["body"])["hash"]) if row else (0, audit.ZERO)

    def checkpoint(self, store=None) -> dict:
        return (store or audit.Checkpoints()).write(self.id, *self.head())

    def verify(self, store=None) -> list[str]:
        problems = [r[0] for r in self.db.execute("PRAGMA integrity_check") if r[0] != "ok"]
        point, notes = (store or audit.Checkpoints()).last(self.id)
        return problems + audit.verify(self.events(), point) + notes

    # --- run --------------------------------------------------------------
    def create_run(self, body: dict, project: str, plan=None) -> None:
        problems = contracts.check("run", body)
        if problems:
            raise ValueError(f"run が契約に合わない: {problems}")
        with self.tx():
            self.db.execute("INSERT INTO runs VALUES(?,?,?,?,?,0,NULL,?,NULL,?,?)",
                            (body["run_id"], project, body["domain"], body["template"], "planned", _json(body), now(), now()))
            self.event("run.created", ref=("run", body["run_id"], audit.digest(body)), outcome="planned", run_id=body["run_id"],
                       principal=body["created_by"])
            if plan is not None:
                self.event("run.state", ref=("plan", body["run_id"], audit.digest(plan)), outcome="fixed", run_id=body["run_id"])

    def check_plan(self, run_id, plan, task):
        run = self.run(run_id)
        event = next((e for e in reversed(self.events(run_id)) if e["object"]["kind"] == "plan"), None)
        if (not event or event["object"]["sha256"] != audit.digest(plan)
                or audit.digest(task) != run["body"]["task_sha256"] or plan["task_sha256"] != run["body"]["task_sha256"]):
            raise Conflict("依頼・計画の固定記録と一致しない。新しく予行する")

    def run(self, run_id: str) -> dict:
        row = self.one("SELECT * FROM runs WHERE id=?", (run_id,))
        if not row:
            raise KeyError(f"run が無い: {run_id}")
        return {**dict(row), "body": json.loads(row["body"]), "failure": json.loads(row["failure"]) if row["failure"] else None}

    def move_run(self, run_id: str, state: str, *, generation=None, exit_code=None, failure=None, principal="engine") -> None:
        with self.tx():
            run = self.run(run_id)
            if generation is not None and generation != run["generation"]:
                raise Conflict(f"古い世代の結果（{generation}、いまは {run['generation']}）")
            if state != run["state"] and state not in RUN_MOVES[run["state"]]:
                raise Conflict(f"{run['state']} から {state} へは移れない")
            self.db.execute("UPDATE runs SET state=?, exit_code=?, failure=?, updated_at=? WHERE id=?",
                            (state, exit_code, _json(failure) if failure else None, now(), run_id))
            self.event("run.state", ref=("run", run_id), outcome=state, run_id=run_id, principal=principal)

    def bump(self, run_id: str) -> int:
        """世代を進める。古い世代から届いた結果は、以後どこにも採られない。"""
        self.db.execute("UPDATE runs SET generation=generation+1, updated_at=? WHERE id=?", (now(), run_id))
        return self.run(run_id)["generation"]

    def lock(self, project: str, run_id: str) -> None:
        with self.tx():
            row = self.one("SELECT run_id FROM locks WHERE project=?", (project,))
            if row and row["run_id"] != run_id:
                raise Conflict(f"{project} には、書いている run がある: {row['run_id']}")
            self.db.execute("INSERT OR REPLACE INTO locks VALUES(?,?,?)", (project, run_id, now()))

    def unlock(self, run_id: str) -> None:
        self.db.execute("DELETE FROM locks WHERE run_id=?", (run_id,))

    # --- 段 ---------------------------------------------------------------
    def stage_start(self, run_id, stage_id, attempt, generation, seat, request) -> None:
        """意図を、起動の前に書く。書けなければ例外になり、起動しない。"""
        with self.tx():
            self.db.execute("INSERT INTO stages VALUES(?,?,?,?,?,?,?,NULL)",
                            (run_id, stage_id, attempt, generation, "requested", seat, _json(request)))
            self.event("stage.requested", ref=("stage", f"{stage_id}/{attempt}", audit.digest(request)), outcome="requested",
                       run_id=run_id, stage_id=stage_id, role=request.get("role"))

    def stage_end(self, run_id, stage_id, attempt, generation, result, reply=None) -> bool:
        """結果は必ず残す。世代が古ければ stale とし、呼んだ側に「採らない」と伝える。"""
        with self.tx():
            fresh = self.run(run_id)["generation"] == generation
            state = result["status"] if fresh else "stale"
            self.db.execute("UPDATE stages SET state=?, result=? WHERE run_id=? AND stage_id=? AND attempt=?",
                            (state, _json(result), run_id, stage_id, attempt))
            fail = result.get("failure")
            self.event("stage.result", ref=("stage", f"{stage_id}/{attempt}", audit.digest(result)), run_id=run_id, stage_id=stage_id,
                       role=result.get("role"), model=result["actor"].get("model"), outcome=fail["class"] if fail and fresh else state)
            if fresh and state == "ok" and reply is not None:
                self.event("stage.result", ref=("reply", f"{stage_id}/{attempt}", audit.digest(reply)),
                           run_id=run_id, stage_id=stage_id, outcome="fixed")
        return fresh

    def reply_matches(self, run_id, stage_id, text):
        event = next((e for e in reversed(self.events(run_id)) if e["object"]["kind"] == "reply" and e["stage_id"] == stage_id), None)
        return bool(event and event["object"]["sha256"] == audit.digest(text))

    def stages(self, run_id) -> list[dict]:
        return [{**dict(r), "request": json.loads(r["request"]), "result": json.loads(r["result"]) if r["result"] else None}
                for r in self.all("SELECT * FROM stages WHERE run_id=? ORDER BY rowid", (run_id,))]

    # --- 候補と採用 ---------------------------------------------------------
    def candidate(self, cid: str) -> dict:
        row = self.one("SELECT * FROM candidates WHERE id=?", (cid,))
        if not row:
            raise KeyError(f"候補が無い: {cid}")
        return {**dict(row), "body": json.loads(row["body"])}

    def add_candidate(self, run_id, generation, body: dict) -> str:
        cid = "C-" + uuid.uuid4().hex[:12]
        with self.tx():
            run = self.run(run_id)
            if run["generation"] != generation:
                raise Conflict("古い世代の候補は受け取らない")
            head = self.one("SELECT candidate FROM heads WHERE project=?", (run["project"],))
            parent = body.get("parent", head["candidate"] if head else None)
            body = {**body, "parent": parent}
            self.db.execute("INSERT INTO candidates VALUES(?,?,?,?,?,?,?,?,?)",
                            (cid, run_id, run["project"], parent, audit.digest(body), "fixed", generation, _json(body), now()))
            self.event("candidate.state", ref=("candidate", cid, audit.digest(body)), outcome="fixed", run_id=run_id)
        return cid

    def _move_candidate(self, cid, state, principal="engine", authority=None) -> dict:
        cand = self.candidate(cid)
        if state not in CANDIDATE_MOVES[cand["state"]]:
            raise Conflict(f"候補 {cid} は {cand['state']}。{state} にはできない")
        self.db.execute("UPDATE candidates SET state=? WHERE id=?", (state, cid))
        kind = {"adopted": "owner.accepted", "rejected": "owner.rejected" if principal == "owner" else "candidate.state"}
        self.event(kind.get(state, "candidate.state"), ref=("candidate", cid, cand["sha256"]), outcome=state, run_id=cand["run_id"],
                   principal=principal, authority=authority)
        return cand

    def move_candidate(self, cid, state, principal="engine", authority=None) -> dict:
        with self.tx():
            if state == "adopted" or self.candidate(cid)["state"] == "adopted":
                raise Conflict("採用と採用後の却下は専用の操作で行う")
            return self._move_candidate(cid, state, principal, authority)

    def add_verdict(self, cid, verdict) -> None:
        with self.tx():
            if verdict["gate"] not in ("G0", "G1", "G2") or self.candidate(cid)["state"] != "fixed":
                raise Conflict("固定直後の候補にだけ自動判定を書ける")
            self._verdict(cid, verdict)

    def _verdict(self, cid, verdict, record=None):
        problems = contracts.check("verdict", verdict)
        if problems:
            raise ValueError(f"判定が契約に合わない: {problems}")
        self.db.execute("INSERT INTO verdicts(candidate,gate,result,body) VALUES(?,?,?,?)",
                        (cid, verdict["gate"], verdict["result"], _json(verdict)))
        self.event("gate.verdict", ref=("candidate", cid, audit.digest(record or verdict)),
                   outcome=f"{verdict['gate']}:{verdict['result']}", run_id=verdict["run_id"], principal=verdict["judge"]["name"])

    def save_review(self, cid, record, verdict):
        self.db.execute("INSERT INTO reviews VALUES(?,?)", (cid, _json(record)))
        self._verdict(cid, verdict, record)

    def review(self, cid):
        row = self.one("SELECT body FROM reviews WHERE candidate=?", (cid,))
        if not row:
            return None
        record = json.loads(row[0])
        events = [e for e in self.events(self.candidate(cid)["run_id"]) if e["type"] == "gate.verdict"
                  and e["object"]["ref"] == cid and e["outcome"].startswith("G3:")]
        if len(events) != 1 or events[0]["object"]["sha256"] != audit.digest(record):
            raise Conflict("G3 と監査記録が一致しない")
        return record

    def verdicts(self, cid) -> list[dict]:
        return [json.loads(r["body"]) for r in self.all("SELECT body FROM verdicts WHERE candidate=? ORDER BY n", (cid,))]

    def adopt(self, cid, principal="owner", approval: str | None = None, effect: dict | None = None, authority=None) -> None:
        """採用版の更新・承認の消費・監査・反映の依頼を、1つのトランザクションで書く。"""
        with self.tx():
            cand = self.candidate(cid)
            if audit.digest(cand["body"]) != cand["sha256"]:
                raise Conflict("候補の中身が、固定した時から変わっている")
            if cand["generation"] != self.run(cand["run_id"])["generation"]:
                raise Conflict("止めたか席を替えたあとの、古い世代の候補")
            head = self.one("SELECT candidate FROM heads WHERE project=?", (cand["project"],))
            if (head["candidate"] if head else None) != cand["parent"]:
                raise Conflict(f"先に別の候補が採用されている: {head['candidate'] if head else 'なし'}")
            from . import decisions
            if principal != "owner":
                raise PermissionError("採用は本人だけ")
            decisions.require_review(self, cand)
            self._verdict(cid, decisions.owner_verdict(cand, "G4"))
            if approval:
                self._consume(approval, cand["run_id"])
            self._move_candidate(cid, "adopted", principal, authority)
            self.db.execute("INSERT INTO adoptions(project,candidate,parent,by,generation,at) VALUES(?,?,?,?,?,?)",
                            (cand["project"], cid, cand["parent"], principal, cand["generation"], now()))
            self.db.execute("INSERT OR REPLACE INTO heads VALUES(?,?)", (cand["project"], cid))
            if effect:
                self._add_effect(effect, cand)

    def reject(self, cid, principal="owner", reason="") -> None:
        """全ゲート合格の物でも、採用したあとでも却下できる。採用版は1つ前へ戻る。"""
        with self.tx():
            from . import decisions
            if principal != "owner":
                raise PermissionError("却下は本人だけ")
            cand = self._move_candidate(cid, "rejected", principal)
            self._verdict(cid, decisions.owner_verdict(cand, "G4", ["owner"]))
            head = self.one("SELECT candidate FROM heads WHERE project=?", (cand["project"],))
            if head and head["candidate"] == cid:
                parent, seen = cand["parent"], {cid}
                while parent:
                    if parent in seen:
                        raise Conflict("採用履歴が循環している")
                    seen.add(parent)
                    prev = self.candidate(parent)
                    if prev["project"] != cand["project"]:
                        raise Conflict("別の案件の親")
                    if prev["state"] == "adopted":
                        break
                    parent = prev["parent"]
                if parent:
                    self.db.execute("UPDATE heads SET candidate=? WHERE project=?", (parent, cand["project"]))
                else:
                    self.db.execute("DELETE FROM heads WHERE project=?", (cand["project"],))
            self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (f"reject:{cid}", reason or "（理由なし）"))

    # --- 承認 --------------------------------------------------------------
    def add_approval(self, body: dict) -> None:
        problems = contracts.check("approval", body)
        if problems:
            raise ValueError(f"承認が契約に合わない: {problems}")
        with self.tx():
            self.db.execute("INSERT INTO approvals VALUES(?,?,?,?,?,0)",
                            (body["id"], body["action"], body["scope"], _json(body), body["uses_left"]))
            self.event("approval.granted", ref=("approval", body["id"], audit.digest(body)), outcome=body["action"], principal="owner")

    def approvals(self, include_dead=False) -> list[dict]:
        sql = "SELECT * FROM approvals" + ("" if include_dead else " WHERE revoked=0 AND uses_left>0")
        return [{**json.loads(r["body"]), "uses_left": r["uses_left"], **({"revoked": bool(r["revoked"])} if include_dead else {})}
                for r in self.all(sql)]

    def _consume(self, approval_id, run_id=None) -> None:
        row = self.one("SELECT * FROM approvals WHERE id=?", (approval_id,))
        if not row or row["revoked"] or row["uses_left"] < 1:
            raise Conflict(f"使える承認が無い: {approval_id}")
        if not json.loads(row["body"])["standing"]:
            self.db.execute("UPDATE approvals SET uses_left=uses_left-1 WHERE id=?", (approval_id,))
        self.event("approval.used", ref=("approval", approval_id), outcome=row["action"], run_id=run_id)

    def consume(self, approval_id, run_id=None) -> None:
        with self.tx():
            self._consume(approval_id, run_id)

    def revoke(self, approval_id, principal="owner") -> None:
        with self.tx():
            if not self.db.execute("UPDATE approvals SET revoked=1 WHERE id=? AND revoked=0", (approval_id,)).rowcount:
                raise KeyError(f"取り消せる承認が無い: {approval_id}")
            self.event("approval.granted", ref=("approval", approval_id), outcome="revoked", principal=principal)

    # --- 反映 --------------------------------------------------------------
    def _add_effect(self, effect: dict, cand=None) -> str:
        eid = "E-" + uuid.uuid4().hex[:12]
        self.db.execute("INSERT INTO effects VALUES(?,?,?,?,?,?,?)",
                        (eid, cand["run_id"] if cand else None, cand["id"] if cand else None, effect["target"], "not_requested",
                         _json(effect), now()))
        self.event("effect.state", ref=("effect", eid, audit.digest(effect)), outcome="not_requested",
                   run_id=cand["run_id"] if cand else None)
        return eid

    def add_effect(self, effect: dict, cid=None) -> str:
        with self.tx():
            return self._add_effect(effect, self.candidate(cid) if cid else None)

    def effect(self, eid) -> dict:
        row = self.one("SELECT * FROM effects WHERE id=?", (eid,))
        if not row:
            raise KeyError(f"反映の記録が無い: {eid}")
        return {**dict(row), "body": json.loads(row["body"])}

    def move_effect(self, eid, state, receipt=None, principal="engine") -> None:
        with self.tx():
            effect = self.effect(eid)
            if state not in EFFECT_MOVES[effect["state"]]:
                raise Conflict(f"反映 {eid} は {effect['state']}。{state} にはできない")
            body = {**effect["body"], **({"receipt": receipt} if receipt else {})}
            self.db.execute("UPDATE effects SET state=?, body=?, at=? WHERE id=?", (state, _json(body), now(), eid))
            self.event("effect.state", ref=("effect", eid), outcome=state, run_id=effect["run_id"], principal=principal)

    # --- 写し --------------------------------------------------------------
    def status(self, run_id) -> dict:
        run = self.run(run_id)
        cands = self.all("SELECT id,state,sha256 FROM candidates WHERE run_id=? ORDER BY rowid", (run_id,))
        return {"schema": "zeyin.status", "id": run_id, "project": run["project"], "domain": run["domain"], "team": run["template"],
                "phase": run["state"], "generation": run["generation"], "exit_code": run["exit_code"], "failure": run["failure"],
                "attempts": self.one("SELECT COUNT(*) c FROM stages WHERE run_id=?", (run_id,))["c"],
                "stages": [{"stage": s["stage_id"], "attempt": s["attempt"], "seat": s["seat"], "state": s["state"],
                            "failure": (s["result"] or {}).get("failure")} for s in self.stages(run_id)],
                "candidates": [dict(c) for c in cands],
                "effects": [dict(e) for e in self.all("SELECT id,target,state FROM effects WHERE run_id=? ORDER BY rowid", (run_id,))]}

    def export(self, run_id, folder: Path) -> None:
        """写しを作り直す。何度作っても同じ内容になる。"""
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name, data in (("events.jsonl", b"".join(audit.canonical(e) + b"\n" for e in self.events(run_id))),
                           ("status.json", json.dumps(self.status(run_id), ensure_ascii=False, indent=1).encode())):
            tmp = folder / (name + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(folder / name)

    def snapshot(self, to: Path) -> None:
        """退避に使う写し。動いているファイルをそのまま写さない。"""
        self.db.execute("VACUUM INTO ?", (str(to),))
        Path(to).chmod(0o600)
