"""Where the suit's definitions live, and where its data lives. Nothing else decides paths."""
from __future__ import annotations

import functools
import os
from pathlib import Path

import yaml

MARK = "contracts/zeyin.schema.json"


@functools.lru_cache(maxsize=None)
def suit_root() -> Path:
    """The folder holding contracts/, governance/, seats/ and catalog/."""
    here = Path(__file__).resolve()
    named = os.environ.get("ZEYIN_SUIT_ROOT")
    for folder in ([Path(named)] if named else []) + [here.parents[1] / "data", *here.parents]:
        if (folder / MARK).is_file():
            return folder
    raise FileNotFoundError(f"suit definitions not found: {MARK}")


def home() -> Path:
    """ZEYIN_HOME. ~/.zeyin is deliberately not the default: the legacy framework owns it (C-39)."""
    path = Path(os.environ.get("ZEYIN_HOME") or Path.home() / ".zeyin-agent").expanduser().absolute()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


@functools.lru_cache(maxsize=None)
def load(relative: str):
    return yaml.safe_load((suit_root() / relative).read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=None)
def limits() -> dict:
    return {x["key"]: x["value"] for x in load("governance/limits.yaml")["limits"]}


@functools.lru_cache(maxsize=None)
def codes() -> dict:
    data = load("contracts/codes.yaml")
    return {"exit": {f["name"]: f["exit"] for f in data["failure_classes"]},
            "next": {f["name"]: f["next_action"] for f in data["failure_classes"]},
            "rules": data["default_failure_rules"], "raw": data}
