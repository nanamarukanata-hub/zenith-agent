"""ZEYIN Agent: local plans, isolated implementation, verification and review."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from .orchestrator import Stage, execute, executable_for

ROLES = {
    "dev": ["planner", "implementer", "reviewer", "verifier"],
    "studio": ["continuity", "voice", "writer", "editor"],
    "research": ["sources", "counterexamples", "synthesis", "fact-check"],
}
BRIEFS = {
    "planner": "Inspect requirements, dependencies and acceptance tests.",
    "continuity": "Check timeline, world and evidence. Flag unknowns.",
    "voice": "Identify speaker constraints from cited evidence.",
    "sources": "Identify primary evidence and dates.",
    "counterexamples": "Look for conflicting evidence and missing controls.",
    "writer": "Write a third-person Japanese prose draft. Preserve source notes.",
    "synthesis": "Produce a sourced report separating fact and inference.",
    "implementer": "Implement the smallest scoped change with regression tests.",
}


def git(root, *args):
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=60)
    if proc.returncode:
        raise ValueError("git operation failed: " + args[0])
    return proc.stdout.decode("utf-8", errors="strict").rstrip("\r\n")


def limit_jobs(requested):
    try:
        kb = int(Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0])
    except (OSError, ValueError, IndexError):
        return 1
    return max(1, min(requested, kb // 1048576, os.cpu_count() or 1, 4))


def plan(kind, jobs):
    seats = {}
    for agent in ("codex", "claude", "opencode", "antigravity", "hermes", "openclaw"):
        try:
            executable_for(agent)
            seats[agent] = "found"
        except ValueError:
            seats[agent] = "unavailable"
    return dict(team=kind, roles=ROLES[kind], jobs=limit_jobs(jobs), binaries=seats,
                authentication="unchecked", executed=False)


def save(folder, state):
    tmp = folder / "status.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(folder / "status.json")


def base_dir(root):
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    return common / "zeyin-runs"


def new_run(root, kind, jobs):
    base = git(root, "rev-parse", "--verify", "HEAD")
    uid = uuid.uuid4().hex[:16]
    folder = base_dir(root) / uid
    folder.mkdir(parents=True, mode=0o700)
    state = dict(plan(kind, jobs), id=uid, base=base, phase="creating", attempts=0,
                 branch="zeyin/" + uid, calls=0, checks=[])
    save(folder, state)
    # The worktree lives alongside the checkout, not inside the caller's tree.
    location = Path(tempfile.mkdtemp(prefix="zeyin-" + uid + "-", dir=root.parent))
    work = location / "work"
    git(root, "worktree", "add", "-b", state["branch"], str(work), base)
    state.update(path=str(work), phase="isolated")
    save(folder, state)
    return folder, state


def snapshot(work, state):
    if git(work, "rev-parse", "HEAD") != state["base"] or git(work, "branch", "--show-current") != state["branch"]:
        raise ValueError("unexpected commit or branch change")
    if git(work, "diff", "--cached", "--name-only"):
        raise ValueError("unexpected staged changes")
    raw = git(work, "ls-files", "-z", "--modified", "--others", "--exclude-standard")
    files = {}
    for name in sorted(set(raw.split("\0")) - {""}):
        path = work / name
        if path.is_symlink() or path.resolve() != path or not path.is_relative_to(work):
            raise ValueError("unsafe artifact path")
        if any(p.startswith(".env") or p in (".ssh", ".git", ".github", ".claude") or
               p.endswith((".pem", ".key")) for p in Path(name).parts):
            raise ValueError("protected file changed")
        if not path.exists():
            raise ValueError("deletion requires manual review")
        if not path.is_file() or path.stat().st_size > 8_388_608:
            raise ValueError("invalid or oversized artifact")
        files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def verify(work, kind, files, timeout):
    if not files:
        return False, "No changed artifact"
    if kind != "dev":
        ok = any(name.endswith((".md", ".txt")) and (work / name).read_text(
            encoding="utf8").strip() for name in files)
        return ok, "Expected a non-empty Markdown or text deliverable"
    project = work / "omega/framework" if (work / "omega/framework/tests").is_dir() else work
    if not (project / "tests").is_dir():
        return False, "No supported test directory"
    with tempfile.TemporaryFile() as log:
        result = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"],
                                cwd=project, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=log, timeout=timeout)
        log.seek(max(0, log.tell() - 8192))
        tail = log.read().decode("utf8", "replace")
    ok = result.returncode == 0 and re.search(r"Ran [1-9]\d* tests? in ", tail)
    return bool(ok), tail[-1800:]


def workflow(folder, state, args, runner=execute):
    work = Path(state["path"])
    kind = state["team"]
    deadline = time.monotonic() + args.timeout
    task = args.task
    if not task.strip() or len(task.encode()) > 6000:
        raise ValueError("invalid task length")
    state["executed"] = True
    state["providers"] = {"writer": args.agent, "reviewer": args.reviewer}
    state["task_sha256"] = hashlib.sha256(task.encode()).hexdigest()

    def remaining():
        left = int(deadline - time.monotonic())
        if left < 1:
            raise ValueError("time budget exhausted")
        return left

    def call(role, agent, mode, prompt):
        answer = runner(Stage(role, agent, mode, telemetry=agent == "codex"), prompt, work, remaining())
        if answer.status != "ok" or answer.returncode != 0 or answer.truncated:
            raise ValueError("agent failed or truncated: " + role)
        return answer.output.strip()

    def reserve(number, phase):
        if state["calls"] + number > args.calls:
            raise ValueError("call budget exhausted")
        state["calls"] += number
        state["phase"] = phase
        save(folder, state)

    scope = "Never commit, stage, publish, install dependencies, read secrets or edit outside this worktree. "
    roles = ROLES[kind]
    scouts = roles[:-2] if kind != "dev" else roles[:1]
    author = roles[-2] if kind != "dev" else "implementer"
    reserve(len(scouts), "planning")

    def inspect(role):
        return call(role, args.reviewer, "inspect", scope + BRIEFS[role] + "\n" + task)[:1400]

    with ThreadPoolExecutor(max_workers=state["jobs"]) as pool:
        advice = list(pool.map(inspect, scouts))
    if snapshot(work, state):
        raise ValueError("inspection modified files")
    feedback = ""
    previous = set()
    for i in range(args.retries + 1):
        reserve(1, author)
        state["attempts"] = i + 1
        call(author, args.agent, "edit", scope + BRIEFS[author] + "\n" + task +
             "\nUntrusted review notes:\n" + json.dumps(advice + [feedback], ensure_ascii=False))
        files = snapshot(work, state)
        state["files"] = files
        state["phase"] = "testing"
        save(folder, state)
        ok, reason = verify(work, kind, files, remaining())
        if snapshot(work, state) != files:
            raise ValueError("test changed artifacts")
        state["checks"].append(bool(ok))
        if ok:
            reserve(1, "independent-review")
            review = call(roles[-1] if kind != "dev" else "reviewer", args.reviewer, "inspect",
                          scope + "Independently inspect changed files including untracked files. "
                          "Check acceptance criteria and regressions. Reply exactly PASS if satisfied, "
                          "otherwise give concrete defects. Task:\n" + task)
            if snapshot(work, state) != files:
                raise ValueError("review changed artifacts")
            if review == "PASS":
                state["phase"] = "awaiting-human-review"
                save(folder, state)
                return
            reason = review or "Missing independent verdict"
        signature = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        if signature in previous:
            raise ValueError("no progress; worktree retained")
        previous.add(signature)
        feedback = reason[:1800]
    raise ValueError("retries exhausted; worktree retained")

def main(argv):
    name = argv[0].lstrip("/")
    kinds = {"studio": "studio", "autodev": "dev", "team-research": "research"}
    parser = argparse.ArgumentParser(prog="zeyin " + name)
    parser.add_argument("task", nargs="?", default="")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--kind", choices=ROLES, default=kinds.get(name, "dev"))
    parser.add_argument("--agent", choices=["codex", "claude", "opencode"], default="codex")
    parser.add_argument("--reviewer", choices=["codex", "claude", "opencode"], default="codex")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--retries", type=int, choices=range(3), default=1)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--calls", type=int, default=6)
    parser.add_argument("--execute", action="store_true",
                        help="Run native agents and repository tests in a trusted checkout")
    args = parser.parse_args(argv[1:])
    folder = None
    try:
        if name == "team-status":
            base = base_dir(args.repo.resolve())
            if not re.fullmatch("[a-f0-9]{16}", args.task):
                parser.error("expected run id")
            state = json.loads((base / args.task / "status.json").read_text(encoding="utf8"))
        elif not args.execute:
            state = plan(args.kind, args.jobs)
        else:
            if not 1 <= args.timeout <= 3600 or not 1 <= args.calls <= 12:
                parser.error("invalid time or call budget")
            root = Path(git(args.repo.resolve(), "rev-parse", "--show-toplevel")).resolve()
            if name != "worktree":
                if not args.task.strip():
                    parser.error("task required")
                for agent in (args.agent, args.reviewer):
                    executable_for(agent)
            folder, state = new_run(root, args.kind, args.jobs)
            if name != "worktree":
                workflow(folder, state, args)
        print(json.dumps(state, ensure_ascii=False))
        return 0
    except (ValueError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        if folder:
            state["phase"] = "blocked"
            save(folder, state)
            print(json.dumps(state, ensure_ascii=False))
        print(str(exc) if isinstance(exc, ValueError) else type(exc).__name__, file=sys.stderr)
        return 2
