"""模擬席と使い捨てリポジトリ。実席も外部通信も使わない。"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from omega_agent_tools.cockpit import seats  # noqa: E402
from omega_agent_tools.engine import paths, run  # noqa: E402
from omega_agent_tools.engine.ledger import Ledger  # noqa: E402

FAKE = '''#!{py}
import json, os, pathlib, re, subprocess, sys, time
here = pathlib.Path(__file__).resolve().parent
name = pathlib.Path(__file__).name
if "--version" in sys.argv: print("fake 1.0.0"); sys.exit()
if "--help" in sys.argv: print("--mode --dir --model --json"); sys.exit()
packet = sys.stdin.read()
role = re.search(r"seats/roles/([a-z-]+)[.]md", packet).group(1)
with open(here / "calls.log", "a") as f: f.write(name + " " + role + chr(10))
script = json.loads((here / "script.json").read_text())
steps = script.get(name + ":" + role) or script.get(role) or [""]
n = sum(1 for l in (here / "calls.log").read_text().splitlines() if l == name + " " + role) - 1
exec(steps[min(n, len(steps) - 1)])
'''

PLAN = 'print(json.dumps({"summary": "直す", "steps": ["a"], "files": ["app.py"], "tests": [], "unknowns": []}))'
GOOD = 'open("app.py", "w").write("def add(a, b):\\n    return a + b\\n"); print("直した")'
BAD = 'open("app.py", "w").write("def add(a, b):\\n    return a * b\\n"); print("直した")'
PASS = 'print(json.dumps({"verdict": "pass", "findings": []}))'
TEST = "import unittest\nfrom app import add\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"


def git(cwd, *args):
    who = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@local", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@local"}
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env={**os.environ, **who}).stdout.strip()


class Allow:
    class verdict:
        value = "allow"
    reasons = ()


class SuitCase(unittest.TestCase):
    """ZEYIN_HOME・控え・席・リポジトリを、試験ごとに使い捨てで作る。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="zeyin-test-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self._env = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._env)))
        for name in ("ZEYIN_STAGE", "ZEYIN_PRINCIPAL"):
            os.environ.pop(name, None)
        os.environ["ZEYIN_HOME"] = str(self.tmp / "home")
        os.environ["ZEYIN_CHECKPOINTS"] = str(self.tmp / "checkpoints")
        os.environ["ZEYIN_SYSTEMD_DIR"] = str(self.tmp / "systemd")  # 試験は本物の /etc/systemd を見ない・触らない
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a - b\n")
        (self.repo / "test_app.py").write_text(TEST)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "first")
        self.seat("maker", "A系", ["propose", "read", "patch", "plan"])
        self.seat("other", "B系", ["propose", "read", "review", "plan"])
        self.script(planner=[PLAN], implementer=[GOOD], reviewer=[PASS])
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)
        for name in ("maker", "other"):
            self.card(name)
        self.engine = run.Engine(self.ledger, resource=lambda w: Allow, sleep=lambda s: None)

    def seat(self, name, family, caps, **over):
        path = self.bin / name
        path.write_text(FAKE.replace("{py}", sys.executable))
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        body = {"schema": "zeyin/seat@1", "id": name, "kind": "cli", "host": {"binary": str(path), "version": "1.0.0"}, "state": "模擬", "max_level": "L2",
                "pilot": {"model": f"model-{name}", "family": family},
                "launch": {"argv": ["--mode", "read", "--model", "{model}"], "argv_write": ["--mode", "write", "--model", "{model}"], "flags": None, "packet_via": "stdin", "reply": {"format": "text"}},
                "readonly": "none", "persona": {"target": None, "format": None}, "account_pool": None, "auth": {"expires": None}, "failure_rules": [],
                "capabilities": caps, "external": False, "notes": ["模擬席"], "unconfirmed": []}
        for key, value in over.items():
            body[key] = {**body[key], **value} if isinstance(value, dict) else value
        body["unconfirmed"] = [p for p in ("launch.flags", "persona.target", "persona.format", "account_pool", "auth.expires", "pilot.model", "pilot.family")
                               if self._null(body, p)]
        folder = paths.home() / "seats"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.yaml").write_text(yaml.safe_dump(body, allow_unicode=True))

    @staticmethod
    def _null(body, path):
        for key in path.split("."):
            body = body[key]
        return body is None

    def card(self, name, provisional=False, caps=None):
        seat = seats.get(name)
        return seats.issue(self.ledger, seat, [{"id": "B-01", "result": "pass", "evidence": "模擬"}], caps or seat["capabilities"], provisional)

    def script(self, **steps):
        (self.bin / "script.json").write_text(json.dumps({k.replace("__", ":").replace("_", "-"): v for k, v in steps.items()}))
        (self.bin / "calls.log").write_text("")

    def calls(self, role=None):
        return [l for l in (self.bin / "calls.log").read_text().splitlines() if role is None or l.endswith(" " + role)]

    def task(self, **over):
        return {"goal": "add を直す", "project": "demo", "repo": str(self.repo), "tests": [[sys.executable, "-m", "unittest", "-q"]], "disposable": True,
                "seats": {"planner": "other", "implementer": "maker", "reviewer": "other"}, **over}

    def go(self, template="team", principal="owner", **over):
        self.run_id = self.engine.start(template, self.task(**over), principal=principal, allow_edits=True)
        self.code = self.engine.go(self.run_id, principal)
        return self.ledger.status(self.run_id)

    def files(self):
        """run のフォルダにある、全ファイルの中身。"""
        return b"".join(p.read_bytes() for p in paths.home().rglob("*") if p.is_file())


def later(**kw):
    return (datetime.now().astimezone() + timedelta(**kw)).isoformat(timespec="seconds")


dedent = textwrap.dedent
