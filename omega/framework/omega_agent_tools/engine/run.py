"""実行エンジン。どの席・どの命令から来ても、同じ10工程を通る。

 1 依頼の固定 → 2 搭乗証 → 3 方針 → 4 資源 → 5 パケット → 6 起動 → 7 監視 → 8 結果の固定 → 9 ゲート → 10 記録
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path

from ..cockpit import packet, seats
from ..govern import audit, policy, protected
from ..govern.redact import mask, secret_values
from . import gates, isolate, stop, usage
from .ledger import Conflict, Ledger, now
from .paths import codes, home, limits, load
from .stage import failure, run_stage, write_json

# 段: (役割, 書くか, 返答の形)。順番と役割だけが任務ごとに違い、通り道は同じ。
TEMPLATES = {
    "team": ("coding", "edit", [("planner", False, "plan"), ("implementer", True, "patch"), ("reviewer", False, "review")]),
    "autodev": ("coding", "edit", [("planner", False, "plan"), ("implementer", True, "patch"), ("reviewer", False, "review")]),
    "studio": ("writing", "read", [("continuity", False, "plan"), ("writer", False, "prose"), ("editor", False, "review")]),
    "team-research": ("research", "research", [("sources", False, "claims"), ("synthesis", False, "claims"), ("fact-check", False, "review")]),
    "rp": ("writing", "rp", [("partner", False, "turn")]),  # 段は1ターンごとに cockpit/session.py が足す
}
MAKERS = {"implementer", "writer", "synthesis"}
REVIEWERS = {"reviewer", "editor", "fact-check"}


class Halt(Exception):
    """工程の途中で止まる。分類・理由を必ず持つ。"""

    def __init__(self, name, reason, evidence="engine", state="failed"):
        super().__init__(f"{name}: {reason}")
        self.failure = failure(name, reason, evidence, codes()["next"])
        self.exit, self.state = codes()["exit"][name], state


def folder(run_id) -> Path:
    return home() / "runs" / run_id


def validate_task(task: dict) -> dict:
    known = {"goal", "accept", "project", "repo", "domain", "writable", "tests", "checks", "sources", "seats", "disposable", "carry_dirty",
             "voices", "facts", "intended", "characters", "wall_s", "tokens", "work", "branch", "at", "persona", "state"}
    extra, missing = set(task) - known, [k for k in ("goal", "project") if not str(task.get(k) or "").strip()]
    if missing or extra:
        raise Halt("CONTRACT_VIOLATION", f"依頼の欄: 足りない {missing}、知らない {sorted(extra)}", "task.json")
    if len(task["goal"].encode()) > 60000 or "\0" in task["goal"]:
        raise Halt("CONTRACT_VIOLATION", "依頼が長すぎるか、読めない文字がある", "task.json")
    if task.get("tokens") is not None and (not isinstance(task["tokens"], int) or isinstance(task["tokens"], bool) or task["tokens"] < 1):
        raise Halt("CONTRACT_VIOLATION", "tokens（トークンの上限）は1以上の整数で書く", "task.json")
    return task


def sources_for(task, domain):
    """送れない領域の資料を開かない。公開用の台帳には本文を返さない。"""
    sources = {}
    for item in task.get("sources") or []:
        classification = item.get("data_class", "writing" if domain == "writing" else "internal")
        if classification not in ("public", "internal") and not (domain == classification == "writing"):
            raise Halt("POLICY_DENIED", "この領域では使えない資料", "sources")
        path = Path(item["path"]).expanduser().resolve()
        name = item.get("name") or Path(item["path"]).name
        if name in sources:
            raise Halt("CONTRACT_VIOLATION", "同じ名前の資料が複数ある", "sources")
        if protected.hits([path], "") or not path.is_file():
            raise Halt("POLICY_DENIED", "保護対象か、読み出せない資料", "sources")
        text, hidden = mask(path.read_text(encoding="utf-8"), secret_values(dict(os.environ)))
        if hidden:
            raise Halt("POLICY_DENIED", "資料を伏せ字にしてから予行する", "sources")
        sources[name] = text
    return sources


def fixed_sources(where, planned):
    if not planned.get("source_hashes"):
        return {}
    try:
        sources = json.loads((where / "sources.json").read_text(encoding="utf-8"))
        if isinstance(sources, dict) and {k: audit.digest(v) for k, v in sources.items()} == planned["source_hashes"]:
            return sources
    except (ValueError, OSError):
        pass
    raise Halt("CONTRACT_VIOLATION", "固定した資料が無いか、内容が変わった", "sources.json")


def _capabilities(seat, held) -> list[str]:
    if not held:
        return []
    caps = set(held["capabilities"]) & set(seat.get("capabilities") or [])
    if held["provisional"] and not any(t["id"] == "B-13" and t["result"] == "pass" for t in held["tests"]):
        caps.discard("plan")
    return sorted(caps)


def plan(template: str, task: dict, principal: str) -> dict:
    """予行。何も起動せず、何も書かない。同じ入力なら plan_digest は同じ。"""
    domain, profile, steps = TEMPLATES[template]
    validate_task(task)
    repo = Path(task["repo"]).expanduser().resolve() if task.get("repo") else None
    if domain == "coding" and (not repo or not repo.is_dir()):
        raise Halt("CONTRACT_VIOLATION", "対象のリポジトリが無い", "task.json")
    base = None
    if repo:
        try:
            base = isolate.git(repo, "rev-parse", "HEAD")
        except isolate.GitError as e:
            raise Halt("GIT_FAILED", str(e), "git") from None
    touched = protected.hits([repo] if repo else [], json.dumps({k: task.get(k) for k in ("goal", "writable", "sources", "tests")}, ensure_ascii=False))
    rows, problems, maker = [], [f"保護対象に触れる依頼: {', '.join(touched)}"] if touched else [], None
    for role, write, form in steps:
        name = (task.get("seats") or {}).get(role)
        if not name:
            problems.append(f"{role} の席が決まっていない")
            continue
        try:
            seat = seats.get(name)
        except seats.SeatError as e:
            problems.append(e.why)
            continue
        status, held, why = seats.card(seat)
        if role == "planner" and status != "none" and "plan" not in _capabilities(seat, held):
            problems.append(f"{role}: 段取りの実証が無い。zeyin seat probe {name} --execute --plan が必要")
        family = seat["pilot"]["family"]
        if role in MAKERS:
            maker = family
        if role in REVIEWERS and not gates.independent(maker, family):
            problems.append(f"{role}: 作り手と同じ系統か、系統が分からない（{maker} と {family}）")
        ask = decide_share(seat, domain, principal, profile, task)
        rows.append({"role": role, "write": write, "form": form, "seat": name, "family": family, "model": seat["pilot"]["model"],
                     "card": status, "why": why, "seat_sha256": audit.digest(seat), "capabilities": _capabilities(seat, held if status != "none" else None), "level": held["level"] if held else "L0",
                     "share": ask["decision"], "external": seat.get("external", True)})
    sources = sources_for(task, domain) if not touched else {}
    body = {"source_hashes": {k: audit.digest(v) for k, v in sources.items()}, "schema": "zeyin.plan", "template": template, "domain": domain, "profile": profile, "project": task["project"],
            "task_sha256": audit.digest(task), "repo": str(repo) if repo else None, "base": base, "stages": rows, "problems": problems,
            "writable": task.get("writable") or ([] if domain != "coding" else ["."]), "tests": task.get("tests") or [],
            "target_kind": "disposable" if task.get("disposable") or repo is None else "registered", "protected_ready": protected.ready(),
            "standards": gates.standards_version(), "wall_s": task.get("wall_s"), "tokens": task.get("tokens"), "carry_dirty": bool(task.get("carry_dirty"))}
    return {**body, "plan_digest": audit.digest(body)}


def decide_share(seat, domain, principal, profile, task, ledger=None) -> dict:
    """席に見せたものは、提供元へ送ったとみなす。執筆の資料は、執筆の仕事でだけ送れる。"""
    if not seat.get("external", True):
        return {"decision": "allow", "rule": "LOCAL-SEAT", "why": "外へ出ない席", "approval": None}
    classes = {s.get("data_class", "internal") for s in task.get("sources") or []} | ({"writing"} if domain == "writing" else {"internal"})
    worst = "secret" if "secret" in classes else "writing" if "writing" in classes else "internal"
    request = {"action": "provider.share", "principal": principal, "profile": profile, "domain": domain, "data_class": worst,
               "scope": share_scope(seat, domain, worst)}
    return policy.decide(load("governance/policy.yaml"), request, ledger.approvals() if ledger else (), datetime.now().astimezone())


def share_scope(seat, domain, data_class) -> str:
    return f"{seat['id']}/{seat['account_pool'] or seat['pilot']['family']}/{domain}/{data_class}"


class Engine:
    def __init__(self, ledger: Ledger | None = None, *, resource=None, sleep=time.sleep):
        self.ledger = ledger or Ledger()
        self.sleep = sleep
        if resource is None:
            from .resource_manager import decide as judge, read_snapshot, writing_mode_enabled

            def resource(weight):
                try:
                    snapshot = read_snapshot()
                except FileNotFoundError as exc:
                    if weight != "light" or exc.filename not in ("/proc/pressure/memory", "/proc/pressure/cpu"):
                        raise
                    from .resource_manager.pressure import limited_snapshot
                    snapshot = limited_snapshot()
                return judge(snapshot, weight, writing_mode=writing_mode_enabled())
        self.resource = resource

    # --- 始める・続ける -------------------------------------------------------
    def start(self, template, task, *, principal, expect=None, allow_edits=False) -> str:
        planned = plan(template, task, principal)
        if expect and expect != planned["plan_digest"]:
            raise Halt("POLICY_DENIED", "予行のあとで、入力・対象・席・規則のどれかが変わった。予行からやり直す", "plan")
        if planned["problems"]:
            name = "POLICY_DENIED" if any("保護対象" in p for p in planned["problems"]) else "CARD_INVALID"
            raise Halt(name, "／".join(planned["problems"]), "plan")
        if any(s["write"] for s in planned["stages"]) and not allow_edits:
            raise Halt("POLICY_DENIED", "編集を含む実行には --allow-edits が要る", "plan")
        run_id = "R-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        write = any(s["write"] for s in planned["stages"])
        run = {"schema": "zeyin/run@1", "run_id": run_id, "template": template, "domain": planned["domain"], "target_repo": planned["repo"],
               "base_commit": planned["base"], "profile": planned["profile"], "task_sha256": planned["task_sha256"],
               "budget": {"wall_s": int(task.get("wall_s") or 7200), "tokens": task.get("tokens"), "cost": None}, "created_by": principal, "created_at": now()}
        saved = sources_for(task, planned["domain"])
        if planned["source_hashes"] != {k: audit.digest(v) for k, v in saved.items()}:
            raise Halt("POLICY_DENIED", "資料が予行から変わった", "sources")
        where = folder(run_id)
        where.mkdir(parents=True, mode=0o700)
        write_json(where / "task.json", task)
        write_json(where / "plan.json", planned)
        if saved:
            write_json(where / "sources.json", saved)
        self.ledger.create_run(run, task["project"], planned)
        if write:
            try:
                self.ledger.lock(task["project"], run_id)
            except Conflict as e:
                self.ledger.move_run(run_id, "failed", exit_code=12, failure=failure("RESOURCE_WAIT", str(e), "ledger", codes()["next"]))
                raise Halt("RESOURCE_WAIT", str(e), "ledger", "waiting") from None
        return run_id

    def go(self, run_id, principal) -> int:
        """工程を進める。途中で終わっていたら、終わった段はやり直さない。"""
        run = self.ledger.run(run_id)
        where = folder(run_id)
        task, planned = (json.loads((where / n).read_text(encoding="utf-8")) for n in ("task.json", "plan.json"))
        if run["state"] in ("passed", "rejected"):
            return run["exit_code"] or 0
        try:
            try:
                self.ledger.check_plan(run_id, planned, task)
            except Conflict as exc:
                raise Halt("CONTRACT_VIOLATION", str(exc), "plan") from exc
            if stop.closed():
                raise Halt("STOPPED", "全体が停止中（解除は本人だけ）", "STOP", "stopped")
            open_effects = [e["id"] for e in self.ledger.all("SELECT id FROM effects WHERE run_id=? AND state IN ('running','unknown','intent')", (run_id,))]
            if open_effects:
                raise Halt("EFFECT_UNKNOWN", f"結果の分からない反映がある。先に確かめる: {', '.join(open_effects)}", "ledger")
            for flag in stop.flags(run_id):
                flag.unlink(missing_ok=True)
            self.ledger.move_run(run_id, "running", principal=principal)
            generation = self.ledger.run(run_id)["generation"]
            code = Flow(self, run, task, planned, where, generation, principal).run()
        except Halt as e:
            self._finish(run_id, e.state, e.exit, e.failure, principal)
            code = e.exit
        except Conflict as e:
            self.ledger.export(run_id, where)
            return self._conflict(run_id, str(e))
        except isolate.GitError as e:
            self._finish(run_id, "failed", 70, failure("GIT_FAILED", mask(str(e))[0], "git", codes()["next"]), principal)
            code = 70
        except Exception as e:  # スーツ自身の欠陥。隠さずに INTERNAL で残す
            self._finish(run_id, "failed", 70, failure("INTERNAL", mask(f"{type(e).__name__}: {e}")[0], "engine", codes()["next"]), principal)
            code = 70
        self.ledger.unlock(run_id)
        self.ledger.export(run_id, where)
        return code

    def _conflict(self, run_id, why) -> int:
        run = self.ledger.run(run_id)
        return run["exit_code"] or 13

    def _finish(self, run_id, state, code, fail, principal):
        if state == "stopped":
            with self.ledger.tx():
                self.ledger.bump(run_id)
        self.ledger.move_run(run_id, state, exit_code=code, failure=fail, principal=principal)


class Flow:
    """1つの run の、段の並び。"""

    def __init__(self, engine, run, task, planned, where, generation, principal):
        self.e, self.ledger, self.run_row, self.task, self.plan = engine, engine.ledger, run, task, planned
        self.where, self.generation, self.principal = where, generation, principal
        self.run_id, self.domain = run["id"], planned["domain"]
        self.deadline = time.monotonic() + run["body"]["budget"]["wall_s"]
        self.repo = Path(planned["repo"]) if planned["repo"] else None
        self.secrets = secret_values(dict(os.environ))
        self.replies: dict[str, str] = {}
        self.before = None
        self.extra: list[dict] = []  # RP のターンなど、呼び出し側が足すパケットの部品

    # 再開: 終わった段の返答を拾う。段の名前は「番号-役割-周」なので、やり直しと取り違えない。
    def _done(self, stage_id) -> dict | None:
        for s in reversed(self.ledger.stages(self.run_id)):
            if s["stage_id"] == stage_id and s["state"] == "ok":
                return s
        return None

    def run(self) -> int:
        spec = {s["role"]: s for s in self.plan["stages"]}
        roles = [s["role"] for s in self.plan["stages"]]
        maker, reviewer = next(r for r in roles if r in MAKERS), next(r for r in roles if r in REVIEWERS)
        if self.repo:
            self._baseline()
        for n, role in enumerate(r for r in roles if r not in MAKERS | REVIEWERS):
            stage_id = f"{n:02d}-{role}"
            text = self.stage(stage_id, spec[role])
            if spec[role]["form"] == "plan":
                # Recheck resumed stages. Forward only the advisory fields, without the raw wrapper.
                proposal = packet.last_json(text)
                if not policy.advisory_plan(proposal):
                    decision = {"decision": "deny", "rule": "PLAN_FORMAT", "approval": None}
                    self.deny(stage_id, decision, "run.execute")
                    raise Halt("POLICY_DENIED", "段取りに操作・権限の指定か、形式外の欄がある", stage_id)
                text = json.dumps(proposal, ensure_ascii=False, sort_keys=True)
            self.replies[role] = text
        feedback, reviews = "", 0
        for loop in range(limits()["max_rework_loops"] + 1):
            self.replies[maker] = self.stage(f"10-{maker}-{loop}", spec[maker], feedback=feedback)
            cid, subject, ctx = self.fix_candidate(spec[maker], loop)
            v = self.machine_gates(cid, ctx, loop)
            if v["result"] == "pass" and reviews < limits()["max_review_rounds"]:
                reviews += 1
                reply = self.stage(f"20-{reviewer}-{loop}", spec[reviewer], subject=subject)
                judge = {"kind": "pilot", "name": spec[reviewer]["seat"], "version": None, "family": spec[reviewer]["family"]}
                v = self.record(cid, gates.g2_review(ctx, reply, (self.where / "candidates" / cid / "subject.txt").read_text(encoding="utf-8"), judge))
            elif v["result"] == "pass":
                v = self.record(cid, gates.verdict(ctx, "G2", "unverifiable", [], gates._tool("review-limit")))
                v["_note"] = "レビュー回数の上限"
            if v["result"] == "pass":
                self.ledger.move_candidate(cid, "passed")
                self.ledger.move_run(self.run_id, "judging", generation=self.generation)
                self.ledger.move_run(self.run_id, "passed", generation=self.generation, exit_code=0)
                return 0
            self.ledger.move_candidate(cid, "unverifiable" if v["result"] == "unverifiable" else "needs_work")
            if v["result"] == "unverifiable":
                self.ledger.move_run(self.run_id, "rejected", generation=self.generation, exit_code=2,
                                     failure=v.get("_failure") or failure("CONTRACT_VIOLATION", f"{v['gate']} を確かめられない（検証不能は不合格）{v.get('_note', '')}", cid, codes()["next"]))
                return 2
            feedback = "\n".join(f"- [{f['standard']}/{f['severity']}] {f['where']}: {f['why']}\n  原文: {f['quote'][:300]}\n  直し方: {f['fix']}" for f in v["findings"])[-8000:]
        self.ledger.move_run(self.run_id, "rejected", generation=self.generation, exit_code=1,
                             failure=failure("CONTRACT_VIOLATION", f"差し戻し {limits()['max_rework_loops']} 回でも通らない", cid, codes()["next"]))
        return 1

    # --- 作業場所 --------------------------------------------------------------
    def _baseline(self):
        path = self.where / "before.json"
        if path.exists():
            self.before = json.loads(path.read_text(encoding="utf-8"))
        else:
            self.before = isolate.state(self.repo)
            write_json(path, self.before)

    def fresh_copy(self, name) -> Path:
        to = self.where / name
        shutil.rmtree(to, ignore_errors=True)
        isolate.copy(self.repo, to, self.plan["base"], bool(self.task.get("carry_dirty")))
        return to

    def workdir(self, spec) -> Path:
        if not self.repo:
            path = self.where / "desk"
            path.mkdir(exist_ok=True)
            return path
        # 毎回まっさらなコピーから始める。書きかけや、前の席が残した物を引き継がない。
        # 直前の候補がある（差し戻しか、見る側）ときだけ、その差分を当てる。見る側が書いた物は捨てる。
        copy = self.fresh_copy("work" if spec["write"] else "review" if spec["role"] in REVIEWERS else "read")
        patch = self.where / "latest.patch"
        if copy.name != "read" and patch.exists() and patch.stat().st_size:
            isolate.git(copy, "apply", "--binary", str(patch))
        return copy

    # --- 1つの段（工程 2〜8） ------------------------------------------------------
    def stage(self, stage_id, spec, feedback="", subject=None) -> str:
        done = self._done(stage_id)
        reply_file = self.where / "stages" / stage_id / "reply.md"
        if done and reply_file.exists():
            text = reply_file.read_text(encoding="utf-8")
            if not self.ledger.reply_matches(self.run_id, stage_id, text):
                raise Halt("CONTRACT_VIOLATION", "保存した返答が固定時と違う", stage_id)
            return text
        last = None
        tries = len([s for s in self.ledger.stages(self.run_id) if s["stage_id"] == stage_id])
        for retry in range(limits()["max_auto_retries"] + 1):
            result, text = self.attempt(stage_id, spec, tries + retry + 1, feedback, subject)
            fail = result["failure"]
            if not fail:
                reply_file.parent.mkdir(parents=True, exist_ok=True)
                reply_file.write_text(text, encoding="utf-8")
                return text
            if fail["class"] == "STOPPED":
                raise Halt("STOPPED", fail["reason"], f"stages/{stage_id}", "stopped")
            if codes()["exit"][fail["class"]] != 20:
                raise Halt(fail["class"], fail["reason"], f"stages/{stage_id}/{tries + retry + 1}/{fail['evidence']}")
            if last == (fail["class"], fail["reason"]):
                raise Halt("RUNAWAY", f"同じ失敗が続けて2回: {fail['reason']}", f"stages/{stage_id}")
            last = (fail["class"], fail["reason"])
            if retry < limits()["max_auto_retries"]:
                self.e.sleep(5 * 2 ** retry)
        raise Halt("PROVIDER_ERROR", last[1], f"stages/{stage_id}")

    def attempt(self, stage_id, spec, attempt, feedback, subject):
        now_flag, soft_flag = stop.flags(self.run_id)
        if stop.closed() or now_flag.exists() or soft_flag.exists():
            raise Halt("STOPPED", "停止要求を受けた", "STOP", "stopped")
        if time.monotonic() > self.deadline:
            raise Halt("BUDGET_EXCEEDED", "run 全体の時間予算を使い切った")
        over = usage.check(self.ledger, self.run_id)  # トークンの上限（報告の無い段があれば、量が分からないので止まる）
        if over:
            raise Halt("BUDGET_EXCEEDED", over, "usage")
        # 2 搭乗証
        seat = seats.get(spec["seat"])
        status, held, why = seats.card(seat)
        if spec.get("seat_sha256") != audit.digest(seat):
            raise Halt("CARD_INVALID", "計画から席の定義が変わった", "seat")
        caps = _capabilities(seat, held if status != "none" else None)
        if status != "none" and spec["role"] == "planner" and "plan" not in caps:
            raise Halt("CARD_INVALID", "段取りの能力が無い。seat probe の --plan が必要", "seat")
        # 3 方針（起動の直前に、いまの承認と期限で判定し直す）
        context = {"principal": self.principal, "profile": self.plan["profile"], "card": status, "capabilities": caps, "role": spec["role"], "domain": self.domain,
                   "target_kind": self.plan["target_kind"], "protected_ready": protected.ready(), "path_zone": "worktree"}
        rules = load("governance/policy.yaml")
        at = datetime.now().astimezone()
        actions = ["run.execute"] + (["workspace.write"] if spec["write"] else [])
        for action in actions:
            d = policy.decide(rules, {"action": action, **context}, self.ledger.approvals(), at)
            if d["decision"] != "allow":
                self.deny(stage_id, d, action)
                name = "CARD_INVALID" if status == "none" else "POLICY_DENIED"
                raise Halt(name, f"{action}: {d['why']}（{d['rule']}）" + (f"・{why}" if status == "none" else ""), "policy")
        share = decide_share(seat, self.domain, self.principal, self.plan["profile"], self.task, self.ledger)
        if share["decision"] == "ask":
            with self.ledger.tx():
                self.ledger.event("approval.requested", ref=("share", spec["seat"]), outcome="waiting", run_id=self.run_id, stage_id=stage_id, authority=_auth(share))
            halt = Halt("POLICY_DENIED", f"外部の席へ初めて送るので、本人の許可が要る: {spec['seat']}（{share['rule']}）", "policy", "waiting")
            halt.exit = 11
            raise halt
        if share["decision"] == "deny":
            self.deny(stage_id, share, "provider.share")
            raise Halt("POLICY_DENIED", f"provider.share: {share['why']}（{share['rule']}）", "policy")
        # 4 資源
        verdict = self.e.resource("light")
        if verdict.verdict.value != "allow":
            name = "RESOURCE_WAIT" if verdict.verdict.value == "wait" else "RESOURCE_DENIED"
            raise Halt(name, "; ".join(verdict.reasons), "resource", "waiting" if name == "RESOURCE_WAIT" else "failed")
        # 5 パケット
        try:
            request, data = packet.build(self.parts(spec, feedback, subject), run_id=self.run_id, stage_id=stage_id, role_name=spec["role"], seat=spec["seat"],
                                         level=held["level"], domain=self.domain, writable=self.plan["writable"] if spec["write"] else [],
                                         wall_s=self.wall(spec), form=spec["form"], secrets=self.secrets)
        except packet.Refused as e:
            raise Halt("POLICY_DENIED", str(e), "packet") from None
        # 6 起動: 実行ファイル・モデル・作業場所・標準入力・環境変数・旗
        work = self.workdir(spec)
        try:
            argv = seats.launch_argv(seat, write=spec["write"], workdir=work, model=spec["model"])
            seats.check_flags(seat, argv)
        except seats.SeatError as e:
            raise Halt(e.name, e.why, "seat") from None
        via = seat["launch"]["packet_via"]
        stage_dir = self.where / "stages" / stage_id / str(attempt)
        stage_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (stage_dir / "packet.md").write_bytes(data)
        if via == "arg":
            if len(data) > 120_000:
                raise Halt("CONTRACT_VIOLATION", f"この席には {len(data)} バイトのパケットを渡せない（上限 120000）", "packet")
            argv = argv + [data.decode("utf-8")]
        elif via == "file":
            argv = [a.replace("{packet}", str(stage_dir / "packet.md")) for a in argv]
        env = seats.seat_env(seat)
        self.ledger.stage_start(self.run_id, stage_id, attempt, self.generation, spec["seat"], request)
        with self.ledger.tx():
            self.ledger.event("stage.authorized", ref=("stage", f"{stage_id}/{attempt}"), outcome="allow", run_id=self.run_id, stage_id=stage_id, role=spec["role"],
                              authority=_auth(share))
        # 7 監視 / 8 結果の固定
        result = run_stage(argv, stage_dir=stage_dir, cwd=work, env=env, packet=data if via == "stdin" else b"", wall_s=self.wall(spec),
                           grace_s=limits()["stop_grace_seconds"], cap=limits()["stream_cap_mib"] * 1024 * 1024,
                           stop_files=(now_flag, stop.global_flag()), rules=(seat["failure_rules"] or []) + codes()["rules"], secrets=secret_values(env) + self.secrets,
                           next_actions=codes()["next"], host_records=seat.get("host_records"),
                           ids={"run_id": self.run_id, "stage_id": stage_id, "role": spec["role"], "attempt": attempt},
                           actor={"seat": spec["seat"], "host_version": seat["host"]["version"], "model": spec["model"], "family": spec["family"]})
        text = ""
        if not result["failure"]:
            try:
                got = seats.reply(seat, (stage_dir / "stdout.log").read_text(encoding="utf-8"))
                text = got["text"]
                if got["model"] and got["model"].split("/")[-1].split("[")[0] not in spec["model"] and spec["model"].split("/")[-1] not in got["model"]:
                    raise seats.SeatError("CONTRACT_VIOLATION", f"指定と違うモデルが答えた: {got['model']}")
                if got["usage"]:
                    result["usage"] = {"reported": True, **got["usage"]}
                if spec["form"] in ("plan", "claims", "turn") and packet.last_json(text) is None:
                    raise seats.SeatError("CONTRACT_VIOLATION", "頼んだ形の JSON が、返答に無い")
            except seats.SeatError as e:
                result["failure"], result["status"] = failure(e.name, e.why, "stdout.log", codes()["next"]), "failed"
        if self.repo:
            moved = isolate.compare(self.before, isolate.state(self.repo))
            if moved:
                result["failure"], result["status"] = failure("SCOPE_VIOLATION", "元のリポジトリが、始める前から変わった: " + "、".join(moved[:3]), "before.json", codes()["next"]), "failed"
            if spec["write"] and not result["failure"]:
                result["changes"] = isolate.changes(work, self.plan["base"])
        write_json(stage_dir / "result.json", result)
        if not self.ledger.stage_end(self.run_id, stage_id, attempt, self.generation, result, reply=text):
            raise Conflict("この段は、止めたか席を替えたあとの古い世代")
        self.ledger.export(self.run_id, self.where)
        return result, text

    def deny(self, stage_id, d, action):
        with self.ledger.tx():
            self.ledger.event("stage.denied", ref=("action", action), outcome="deny", run_id=self.run_id, stage_id=stage_id, principal=self.principal, authority=_auth(d))

    def wall(self, spec) -> float:
        base = limits()["stage_wall_seconds_write" if spec["write"] else "stage_wall_seconds_read"]
        return max(1.0, min(base, self.deadline - time.monotonic()))

    def parts(self, spec, feedback, subject) -> list[dict]:
        data_class = "writing" if self.domain == "writing" else "internal"
        goal = self.task["goal"] + ("\n\n合格の条件:\n" + "\n".join(f"- {a}" for a in self.task["accept"]) if self.task.get("accept") else "")
        rows = [packet.discipline(), packet.role(spec["role"]), packet.standards(self.domain), packet.part("task", "task.json", goal, data_class, "owner")]
        sources = fixed_sources(self.where, self.plan)
        for s in self.task.get("sources") or []:
            name = s.get("name") or Path(s["path"]).name
            rows.append(packet.part("source", name, sources[name], s.get("data_class", data_class), "untrusted"))
        if self.task.get("facts"):
            table = "\n".join(f"- {f['fact']}（出どころ: {f['source']}）" for f in self.task["facts"])
            rows.append(packet.part("state", "設定表", table, data_class, "owner"))
        if spec["role"] in MAKERS:
            for role, text in sorted(self.replies.items()):
                if role not in MAKERS:
                    rows.append(packet.part("source", f"前の段/{role}", text, data_class, "untrusted"))
            if feedback:
                rows.append(packet.part("source", "差し戻しの理由", feedback, data_class, "untrusted"))
        if subject is not None:
            rows.append(packet.part("source", "検査する候補", subject, data_class, "untrusted"))
        return rows + self.extra

    # --- 候補とゲート（工程 9・10） --------------------------------------------------
    def fix_candidate(self, spec, loop):
        maker_reply = self.replies[spec["role"]]
        if self.domain == "coding":
            data = isolate.patch(self.where / "work", self.plan["base"])
            changed = isolate.changes(self.where / "work", self.plan["base"])
            name = "patch.diff"
        else:
            data, changed, name = maker_reply.encode("utf-8"), [], "draft.md"
        subject = self.review_text(data.decode("utf-8", "replace"))
        body = {"plan_sha256": audit.digest(self.plan), "kind": self.domain, "base": self.plan["base"], "file": name, "content_sha256": gates.digest(data), "changes": changed, "loop": loop,
                "subject_sha256": gates.digest(subject.encode("utf-8")),
                "task_sha256": self.plan["task_sha256"], "standards": gates.standards_version()}
        cid = self.ledger.add_candidate(self.run_id, self.generation, body)
        keep = self.where / "candidates" / cid
        keep.mkdir(parents=True)
        (keep / name).write_bytes(data)
        (keep / "subject.txt").write_bytes(subject.encode("utf-8"))
        (self.where / "latest.patch").write_bytes(data if self.domain == "coding" else b"")
        if gates.digest((keep / name).read_bytes()) != body["content_sha256"]:
            raise Halt("INTERNAL", "候補を書いて読み直したら、中身が違う")
        ctx = {"run_id": self.run_id, "stage_id": f"10-{spec['role']}-{loop}", "maker_family": spec["family"], "sha256": body["content_sha256"]}
        return cid, data.decode("utf-8", "replace"), ctx

    def review_text(self, subject) -> str:
        """指摘の引用を照合する相手。コードは、差分と、変えたファイルの全文。候補といっしょに保存する。"""
        extra = ""
        if self.domain == "coding":
            for row in isolate.changes(self.where / "work", self.plan["base"]):
                path = self.where / "work" / row["path"]
                if path.is_file() and not path.is_symlink():
                    extra += "\n" + path.read_text(encoding="utf-8", errors="replace")
        return "\n".join(l[1:] if l[:1] in "+- " else l for l in subject.splitlines()) + extra

    def record(self, cid, v) -> dict:
        clean = {k: x for k, x in v.items() if not k.startswith("_")}
        self.ledger.add_verdict(cid, clean)
        return v

    def machine_gates(self, cid, ctx, loop) -> dict:
        body = self.ledger.candidate(cid)["body"]
        data = (self.where / "candidates" / cid / body["file"]).read_bytes()
        v = {}
        for v in evaluate(ctx, self.task, self.plan, body, data, self.where, self.where / "gates" / cid, (stop.flags(self.run_id)[0], stop.global_flag())):
            self.record(cid, v)
            if v["result"] != "pass":
                break
        return v


def evaluate(ctx, task, planned, body, data: bytes, where: Path, out: Path, stop_files=()):
    """機械のゲート。保存した候補だけから、何度でも計算し直せる（モデルを呼ばない）。"""
    text = data.decode("utf-8", "replace")
    if planned["domain"] == "coding":
        yield gates.g0_code(ctx, body["changes"], data, planned["writable"], task.get("checks") or [])
        copy = where / ("verify-" + uuid.uuid4().hex[:6]) / "repo"
        copy.parent.mkdir(parents=True)
        try:
            isolate.copy(Path(planned["repo"]), copy, planned["base"], bool(task.get("carry_dirty")))
            patch = copy.parent / "patch.diff"
            patch.write_bytes(data)
            yield gates.g1_tests(ctx, copy, planned["base"], patch, planned["tests"], out, stop_files)
        finally:
            shutil.rmtree(copy.parent, ignore_errors=True)
    elif planned["domain"] == "writing":
        yield gates.g0_text(ctx, text)
        yield gates.g1_prose(ctx, text, task)
    else:
        yield gates.g0_text(ctx, text)
        sources = fixed_sources(where, planned)
        yield gates.g1_claims(ctx, packet.last_json(text), sources)


def verify(ledger: Ledger, run_id: str) -> dict:
    """保存した証拠だけで、合否を計算し直す。証拠が欠けていたら検証不能（2）。"""
    where = folder(run_id)
    run = ledger.run(run_id)
    row = ledger.one("SELECT id FROM candidates WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run_id,))
    if not row:
        return {"result": "unverifiable", "exit": 2, "why": "候補が無い", "gates": []}
    cand = ledger.candidate(row["id"])
    try:
        task, planned = (json.loads((where / n).read_text(encoding="utf-8")) for n in ("task.json", "plan.json"))
        data = (where / "candidates" / cand["id"] / cand["body"]["file"]).read_bytes()
        subject = (where / "candidates" / cand["id"] / "subject.txt").read_bytes()
    except OSError as e:
        return {"result": "unverifiable", "exit": 2, "why": f"証拠が無い: {Path(e.filename).name}", "gates": []}
    if audit.digest(cand["body"]) != cand["sha256"] or gates.digest(data) != cand["body"]["content_sha256"] or gates.digest(subject) != cand["body"]["subject_sha256"] or audit.digest(task) != planned["task_sha256"]:
        return {"result": "unverifiable", "exit": 2, "why": "証拠が、固定した時から変わっている", "gates": []}
    body = cand["body"]
    if (body.get("plan_sha256") != audit.digest(planned)
            or body["task_sha256"] != run["body"]["task_sha256"]
            or body["task_sha256"] != planned["task_sha256"]):
        return {"result": "unverifiable", "exit": 2, "why": "固定した計画の証拠が無いか、計画が変わった", "gates": []}
    try:
        ledger.check_plan(run_id, planned, task)
        fixed_sources(where, planned)
    except (Halt, Conflict):
        return {"result": "unverifiable", "exit": 2, "why": "計画か資料の固定記録と合わない", "gates": []}
    recorded = {}
    for v in ledger.verdicts(cand["id"]):
        if v["subject_sha256"] != body["content_sha256"] or v["run_id"] != run_id:
            return {"result": "unverifiable", "exit": 2, "why": "判定の対象が違う", "gates": []}
        if v["gate"] in ("G3", "G4"):
            continue
        if v["gate"] in recorded:
            return {"result": "unverifiable", "exit": 2, "why": "自動判定が重複している", "gates": []}
        recorded[v["gate"]] = v
    first = next(iter(recorded.values()), {"stage_id": "none", "maker_family": None})
    ctx = {"run_id": run_id, "stage_id": first["stage_id"], "maker_family": first["maker_family"], "sha256": cand["body"]["content_sha256"]}
    maker = next(s for s in planned["stages"] if s["role"] in MAKERS)
    reviewer = next(s for s in planned["stages"] if s["role"] in REVIEWERS)
    if ctx["maker_family"] != maker["family"]:
        return {"result": "unverifiable", "exit": 2, "why": "作り手が計画と違う", "gates": []}
    rows, final = [], "pass"
    for v in evaluate(ctx, task, planned, cand["body"], data, where, where / "verify" / uuid.uuid4().hex, (*stop.flags(run_id), stop.global_flag())):
        rows.append({"gate": v["gate"], "result": v["result"], "recorded": recorded.get(v["gate"], {}).get("result")})
        if v["result"] != "pass":
            final = v["result"]
            break
    if final == "pass":
        old = recorded.get("G2")
        stage = f"20-{next(s['role'] for s in planned['stages'] if s['role'] in REVIEWERS)}-{cand['body']['loop']}"
        reply = where / "stages" / stage / "reply.md"
        text = reply.read_text(encoding="utf-8") if reply.is_file() else None
        if (not old or text is None or not ledger.reply_matches(run_id, stage, text)
                or old["judge"]["name"] != reviewer["seat"] or old["judge"]["family"] != reviewer["family"]):
            rows.append({"gate": "G2", "result": "unverifiable", "recorded": old["result"] if old else None})
            final = "unverifiable"
        else:
            again = gates.g2_review(ctx, text, subject.decode("utf-8"), old["judge"])
            rows.append({"gate": "G2", "result": again["result"], "recorded": old["result"]})
            final = again["result"]
    same = all(r["recorded"] == r["result"] for r in rows)
    if not same:
        final = "unverifiable"
    return {"result": final, "exit": gates.RESULT_EXIT[final], "why": "記録と一致" if same else "記録と違う判定になった", "gates": rows, "candidate": cand["id"], "state": cand["state"],
            "execution": run["state"]}


def _auth(d) -> dict:
    return {"decision": d["decision"], "rule": d["rule"], "approval": d["approval"]}


# --- 反映（手元のリポジトリに、採用した変更の枝を作る） ------------------------------------
def commit_for(where: Path, planned: dict, cand: dict) -> tuple[Path, str]:
    """採用した候補から、毎回同じ番号になるコミットを作る。番号が先に分かるので、結果不明でも照合できる。"""
    copy = where / "adopt"
    shutil.rmtree(copy, ignore_errors=True)
    isolate.copy(Path(planned["repo"]), copy, planned["base"], bool(planned.get("carry_dirty")))
    patch = where / "candidates" / cand["id"] / "patch.diff"
    data = patch.read_bytes()
    if gates.digest(data) != cand["body"]["content_sha256"]:
        raise Conflict("採用後に差分が変わった")
    fixed = where / "adopt.patch"
    fixed.write_bytes(data)
    isolate.git(copy, "apply", "--index", "--binary", str(fixed))
    stamp = "2026-01-01T00:00:00+00:00"
    who = {"GIT_AUTHOR_NAME": "ZEYIN", "GIT_AUTHOR_EMAIL": "zeyin@local", "GIT_COMMITTER_NAME": "ZEYIN", "GIT_COMMITTER_EMAIL": "zeyin@local",
           "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    isolate.git(copy, "commit", "-q", "-m", f"zeyin: {cand['id']}", env=who)
    return copy, isolate.git(copy, "rev-parse", "HEAD")


def apply_effect(ledger: Ledger, eid: str, *, principal, break_after=False) -> str:
    """利用者の作業ツリーと今の枝には触らず、zeyin/<候補> という枝だけを作る。"""
    if principal != "owner":
        raise PermissionError("反映できるのは本人だけ")
    effect = ledger.effect(eid)
    cand = ledger.candidate(effect["candidate"])
    if cand["state"] != "adopted":
        raise Conflict("採用されていない候補は反映できない")
    where = folder(cand["run_id"])
    planned = json.loads((where / "plan.json").read_text(encoding="utf-8"))
    if effect["state"] not in ("not_requested", "not_applied") or effect["target"] != "git.branch":
        raise Conflict("反映を開始できない。結果不明なら照合する")
    if (audit.digest(planned) != cand["body"]["plan_sha256"] or audit.digest(cand["body"]) != cand["sha256"]
            or cand["body"]["kind"] != "coding"):
        raise Conflict("採用時の計画か候補と違う")
    if stop.closed() or any(f.exists() for f in stop.flags(cand["run_id"])):
        raise Conflict("停止中は反映できない")
    copy, commit = commit_for(where, planned, cand)
    ledger.move_effect(eid, "intent", {"expect": commit}, principal)
    ledger.move_effect(eid, "running", principal=principal)
    isolate.git(copy, "push", "-q", planned["repo"], f"HEAD:refs/heads/zeyin/{cand['id']}")
    if break_after:  # 試験用: 反映した直後に落ちた状態を作る
        return "running"
    return reconcile(ledger, eid)


def reconcile(ledger: Ledger, eid: str) -> str:
    """送り直さず、宛先を見て決める。見られなければ、結果不明のまま止める。"""
    effect = ledger.effect(eid)
    if effect["state"] in ("applied", "not_applied", "rolled_back", "not_requested"):
        return effect["state"]
    cand = ledger.candidate(effect["candidate"])
    planned = json.loads((folder(cand["run_id"]) / "plan.json").read_text(encoding="utf-8"))
    if effect["state"] == "intent":
        ledger.move_effect(eid, "running")
    try:
        found = isolate.git(Path(planned["repo"]), "rev-parse", "--verify", "-q", f"refs/heads/zeyin/{cand['id']}", ok=(0, 1))
    except (isolate.GitError, OSError):
        if ledger.effect(eid)["state"] != "unknown":
            ledger.move_effect(eid, "unknown")
        return "unknown"
    state = "applied" if found == effect["body"].get("receipt", {}).get("expect") else "not_applied"
    ledger.move_effect(eid, state, {"expect": effect["body"].get("receipt", {}).get("expect"), "found": found or None})
    return state


def swap(ledger: Ledger, run_id: str, role: str, name: str, *, principal, execute=False) -> dict:
    """残りの段の席を替える。世代を上げるので、前の席の遅れた返答は採らない。"""
    path = folder(run_id) / "plan.json"
    planned = json.loads(path.read_text(encoding="utf-8"))
    task = json.loads((path.parent / "task.json").read_text(encoding="utf-8"))
    ledger.check_plan(run_id, planned, task)
    row = next((s for s in planned["stages"] if s["role"] == role), None)
    if row is None:
        raise Halt("CONTRACT_VIOLATION", f"この run に無い役: {role}", "plan")
    seat = seats.get(name)
    status, held, why = seats.card(seat)
    new = {**row, "seat": name, "seat_sha256": audit.digest(seat), "family": seat["pilot"]["family"], "model": seat["pilot"]["model"], "card": status, "why": why,
           "capabilities": _capabilities(seat, held), "level": held["level"] if held else "L0", "external": seat.get("external", True)}
    stages = [new if s["role"] == role else s for s in planned["stages"]]
    maker = next((s["family"] for s in stages if s["role"] in MAKERS), None)
    problems = [f"{s['role']}: 作り手と同じ系統か、系統が分からない" for s in stages if s["role"] in REVIEWERS and not gates.independent(maker, s["family"])]
    if status == "none":
        problems.append(f"{name}: {why}")
    if ledger.run(run_id)["state"] not in ("planned", "stopped", "failed", "waiting"):
        problems.append("実行中か完了済み。交代は停止中か待機中に行う")
    if any(s["state"] == "ok" and s["request"].get("role") == role for s in ledger.stages(run_id)):
        problems.append("既に返答を採った役は交代できない")
    if row["write"] and "patch" not in new["capabilities"]:
        problems.append("編集の搭乗証が無い")
    out = {"role": role, "from": row["seat"], "to": name, "card": status, "problems": problems, "done": False}
    if not execute or problems:
        return out
    if principal != "owner":
        raise PermissionError("席を替えられるのは本人だけ")
    updated = {**planned, "stages": stages, "swaps": planned.get("swaps", []) + [{"role": role, "from": row["seat"], "to": name}]}
    with ledger.tx():
        ledger.check_plan(run_id, planned, task)
        if ledger.run(run_id)["state"] not in ("planned", "stopped", "failed", "waiting"):
            raise Conflict("交代中に状態が変わった")
        ledger.bump(run_id)
        ledger.event("run.state", ref=("plan", run_id, audit.digest(updated)), outcome="fixed", run_id=run_id)
        ledger.event("run.state", ref=("swap", f"{role}:{row['seat']}→{name}"), outcome="swap", run_id=run_id, principal=principal)
        write_json(path, updated)
    return {**out, "done": True}


def rollback(ledger: Ledger, run_id: str, principal: str) -> dict:
    """コピーを閉じ、差分を残す。利用者のファイルには触らない。"""
    where = folder(run_id)
    kept = where / "rollback"
    kept.mkdir(exist_ok=True)
    work, planned = where / "work", json.loads((where / "plan.json").read_text(encoding="utf-8"))
    if work.exists() and planned["base"]:
        (kept / "patch.diff").write_bytes(isolate.patch(work, planned["base"]))
    for name in ("work", "read", "review", "adopt"):
        shutil.rmtree(where / name, ignore_errors=True)
    with ledger.tx():
        ledger.bump(run_id)
        ledger.event("run.rolled_back", ref=("run", run_id), outcome="rolled_back", run_id=run_id, principal=principal)
    moved = isolate.compare(json.loads((where / "before.json").read_text()), isolate.state(Path(planned["repo"]))) if (where / "before.json").exists() else []
    ledger.unlock(run_id)
    return {"kept": str(kept / "patch.diff") if (kept / "patch.diff").exists() else None, "original_changed": moved,
            "sha256": hashlib.sha256((kept / "patch.diff").read_bytes()).hexdigest() if (kept / "patch.diff").exists() else None}
