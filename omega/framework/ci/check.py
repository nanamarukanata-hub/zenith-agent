"""Cross-platform build/install and offline smoke checks for the actual wheel."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tempfile

FRAMEWORK = Path(__file__).resolve().parents[1]
KEYS = (
    "ZEYIN_RUSTXNG_URL", "ZEYIN_SEARCH_BACKEND", "ZEYIN_API_KEY", "ZEYIN_BASE_URL", "ZEYIN_PROVIDER", "ZEYIN_MODEL",
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY",
    "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "CEREBRAS_API_KEY",
    "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "LM_STUDIO_API_KEY",
    "NOUS_API_KEY", "PYTHONPATH", "PYTHONHOME",
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def install_wheel(dist: Path):
    wheels = sorted(dist.glob("omega_agent_tools-*.whl"))
    require(len(wheels) == 1, "Expected exactly one ZEYIN wheel in the build directory")
    wheel = wheels[0].resolve()
    subprocess.run([sys.executable, "-m", "pip", "install", str(wheel) + "[mcp]"],
                   check=True)
    print("Wheel SHA256:", hashlib.sha256(wheel.read_bytes()).hexdigest())


def smoke(expect_arch=None, expect_python=None):
    from omega_agent_tools import __version__
    from omega_agent_tools import upstream_skills
    import mcp  # ensure the optional extra is actually installed

    installed = Path(importlib.metadata.distribution("omega-agent-tools").locate_file(
        "omega_agent_tools/__init__.py")).resolve()
    require(installed.is_file() and FRAMEWORK not in installed.parents,
            "Smoke must use the installed wheel, not the source tree")
    machine = platform.machine().lower()
    architecture = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64",
                    "arm64": "arm64"}.get(machine, machine)
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    if expect_arch:
        require(architecture == expect_arch, f"Expected {expect_arch}, got {architecture}")
    if expect_python:
        require(version == expect_python, f"Expected Python {expect_python}, got {version}")

    scripts = Path(sysconfig.get_path("scripts"))
    suffix = ".exe" if os.name == "nt" else ""
    zeyin = scripts / ("zeyin" + suffix)
    skills = scripts / ("omega-skills" + suffix)
    require(zeyin.is_file() and skills.is_file(), "Installed CLI entry points missing")
    env = {k: v for k, v in os.environ.items() if k.upper() not in KEYS}
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", NO_COLOR="1")

    with tempfile.TemporaryDirectory(prefix="zeyin-ci-") as temp:
        cwd = Path(temp)

        def run(command, *args):
            result = subprocess.run([str(command), *(str(x) for x in args)],
                cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                timeout=60, check=False)
            require(result.returncode == 0, f"{command.name} {' '.join(str(x) for x in args[:2])} failed: {result.stderr[:1000]}")
            return result.stdout

        def data(command, *args):
            return json.loads(run(command, *args))

        require(run(zeyin, "--version").strip() == f"ZEYIN Agent {__version__}", "Version mismatch")
        everything = run(zeyin, "help", "all")
        require(all(word in everything for word in ("team", "stop", "verify", "push-check", "legacy")), "New CLI help is incomplete")
        # 0.17 までの命令は zeyin legacy の下にある
        run(zeyin, "legacy", "harness", "init", "--out", "task.json")
        run(zeyin, "legacy", "z7", "pack", "task.json", "--bytes", "--budget", "6000", "--out", "packet.txt")
        require("澪" in (cwd / "packet.txt").read_text(encoding="utf-8"), "Harness assets missing")
        require(data(zeyin, "legacy", "/search", "offline preview")["executed"] is False,
                "Search preview must remain offline")
        fixture=FRAMEWORK / "evals" / "passages.json"
        require(data(zeyin, "legacy", "recall","index",fixture,"--project","test","--db","demo.db")["indexed"]==8,"Recall index failed")
        hits=data(zeyin, "legacy", "recall","search","封筒","--through","3","--project","test","--db","demo.db")["hits"]
        require([r["ref"] for r in hits]==["C1"],"Recall cutoff or scope failed")
        dashboard = data(zeyin, "legacy", "dashboard", "--json")
        require(dashboard["version"] == __version__ and len(dashboard["agents"]) == 6,
                "Dashboard metadata or adapter coverage mismatch")
        for width, height in ((24, 9), (80, 24), (120, 32)):
            image = run(zeyin, "legacy", "tui", "--snapshot", "--width", width, "--height", height)
            require("\x1b" not in image and len(image.splitlines()) <= height, "Bad TUI snapshot")
        inventory = data(zeyin, "legacy", "compat", "commands", "--summary")
        require(inventory["count"] >= 380 and sum(inventory["statuses"].values()) == inventory["count"],
                "Compatibility inventory mismatch")
        require(data(zeyin, "legacy", "/antigravity:swarm")["executed"] is False, "Native preview executed")
        require(data(zeyin, "legacy", "/ultrarebiw", "CI synthetic review")["executed"] is False,
                "Review preview executed")
        require(data(zeyin, "legacy", "skills", "inventory", "--summary")["count"] > 0, "Missing skill catalog")

        originals = installed.parent / "official"
        records = list(originals.glob("*/*/zeyin-provenance.json"))
        require(len(records) >= 13, "Packaged official skill records missing")
        for record in records:
            provenance = json.loads(record.read_text(encoding="utf-8"))
            source = (record.parent / "UPSTREAM-SKILL.md").read_bytes()
            require(upstream_skills.blob_sha(source) == provenance["sha"], "Original source hash mismatch")
            require(upstream_skills.transform(provenance, source) == (record.parent / "SKILL.md").read_bytes(),
                    "Packaged adaptation mismatch")
            require(any(record.parent.glob("LICENSE*")), "Packaged license missing")

        skillroot = cwd / "skills"
        skillroot.mkdir()
        for folder in sorted((FRAMEWORK.parent / "skills").glob("zeyin-*")):
            if folder.is_dir():
                shutil.copytree(folder, skillroot / folder.name)
        audit = data(skills, "audit", skillroot)
        require(len(audit["order"]) >= 10, "ZEYIN skills are missing")
        lock = cwd / "lock.json"
        lock.write_text(run(skills, "lock", skillroot), encoding="utf-8")
        run(skills, "verify", skillroot, "--lock", lock)
        exported = cwd / "exported"
        run(skills, "export", skillroot, "--output", exported)
        run(skills, "verify", exported, "--lock", exported / "omega.lock.json")
    print(f"PASS: installed wheel, CLI, TUI, 6 agents, {inventory['count']} commands, "
          f"{len(records)} pinned adaptations, {len(audit['order'])} ZEYIN skills "
          f"({platform.system()} {architecture}, Python {version}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("install", "smoke"))
    parser.add_argument("--dist", type=Path, default=FRAMEWORK / "dist")
    parser.add_argument("--arch")
    parser.add_argument("--python")
    args = parser.parse_args()
    if args.mode == "install":
        install_wheel(args.dist)
    else:
        smoke(args.arch, args.python)
