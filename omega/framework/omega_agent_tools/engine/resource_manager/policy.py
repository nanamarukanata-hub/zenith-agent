"""Policy loading (JSON, stdlib only) and writing-mode state file."""
from __future__ import annotations

import json
import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_POLICY_PATH = PACKAGE_DIR / "policy.json"
DEFAULT_STATE_PATH = Path(
    os.environ.get(
        "ZEYIN_RM_STATE",
        str(Path(os.environ.get("ZEYIN_HOME") or Path.home() / ".zeyin-agent") / "state" / "writing_mode.json"),
    )
)

DEFAULT_POLICY: dict = {
    "weights": {
        "light": {
            "deny_below_mb": 96,
            "wait_below_mb": 192,
            "mem_psi_some_deny_avg10": 40.0,
            "mem_psi_some_wait_avg10": 15.0,
            "mem_psi_full_deny_avg10": 20.0,
            "cpu_psi_some_wait_avg10": 60.0,
        },
        "heavy": {
            "deny_below_mb": 256,
            "wait_below_mb": 512,
            "mem_psi_some_deny_avg10": 20.0,
            "mem_psi_some_wait_avg10": 5.0,
            "mem_psi_full_deny_avg10": 10.0,
            "cpu_psi_some_wait_avg10": 40.0,
        },
    },
    "writing_mode": {
        "suppress_heavy": True,
        "allow_heavy_when_abundant": True,
        "abundant_available_mb": 2048,
        "abundant_mem_psi_some_max_avg10": 1.0,
    },
}


def load_policy(path: Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_POLICY_PATH
    if p.is_file():
        loaded = json.loads(p.read_text())
        merged = json.loads(json.dumps(DEFAULT_POLICY))
        for section, values in loaded.items():
            if isinstance(values, dict) and isinstance(merged.get(section), dict):
                for k, v in values.items():
                    if isinstance(v, dict) and isinstance(merged[section].get(k), dict):
                        merged[section][k].update(v)
                    else:
                        merged[section][k] = v
            else:
                merged[section] = values
        return merged
    return json.loads(json.dumps(DEFAULT_POLICY))


def writing_mode_enabled(state_path: Path | None = None) -> bool:
    p = Path(state_path) if state_path else DEFAULT_STATE_PATH
    try:
        return bool(json.loads(p.read_text()).get("writing_mode", False))
    except (OSError, ValueError, AttributeError):
        return False


def set_writing_mode(enabled: bool, state_path: Path | None = None) -> Path:
    p = Path(state_path) if state_path else DEFAULT_STATE_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"writing_mode": bool(enabled)}, indent=2) + "\n")
    return p
