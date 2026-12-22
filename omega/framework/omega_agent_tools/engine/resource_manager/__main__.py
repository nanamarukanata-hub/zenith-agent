"""CLI: python -m resource_manager check --weight heavy [--json]
        python -m resource_manager status [--json]
        python -m resource_manager mode [--writing on|off]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .decision import decide
from .policy import load_policy, set_writing_mode, writing_mode_enabled
from .pressure import read_snapshot


def _snapshot_dict(s) -> dict:
    def psi(p):
        return {
            "some": vars(p.some),
            "full": vars(p.full),
            "some_trend": p.some.trend,
            "full_trend": p.full.trend,
        }

    return {
        "mem_available_mb": round(s.mem_available_mb, 1),
        "mem_total_mb": round(s.mem_total_kb / 1024.0, 1),
        "mem_available_ratio": round(s.mem_available_ratio, 4),
        "memory_psi": psi(s.memory),
        "cpu_psi": psi(s.cpu),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="resource_manager")
    ap.add_argument("--policy", type=Path, default=None, help="policy JSON path")
    ap.add_argument("--state", type=Path, default=None, help="writing-mode state file path")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="show pressure snapshot and verdict")
    p_check.add_argument("--weight", choices=["light", "heavy"], default="light")
    p_check.add_argument("--json", action="store_true")

    p_status = sub.add_parser("status", help="show pressure snapshot only")
    p_status.add_argument("--json", action="store_true")

    p_mode = sub.add_parser("mode", help="show or set writing mode")
    p_mode.add_argument("--writing", choices=["on", "off"], default=None)

    args = ap.parse_args(argv)

    if args.cmd == "mode":
        if args.writing is not None:
            set_writing_mode(args.writing == "on", args.state)
        print(f"writing_mode={'on' if writing_mode_enabled(args.state) else 'off'}")
        return 0

    snapshot = read_snapshot()
    if args.cmd == "status":
        if args.json:
            print(json.dumps(_snapshot_dict(snapshot), indent=2))
        else:
            d = _snapshot_dict(snapshot)
            print(
                f"MemAvailable {d['mem_available_mb']}MiB / {d['mem_total_mb']}MiB "
                f"(ratio {d['mem_available_ratio']})"
            )
            print(
                f"memory PSI some avg10/60/300 = "
                f"{snapshot.memory.some.avg10}/{snapshot.memory.some.avg60}/{snapshot.memory.some.avg300} "
                f"(trend {snapshot.memory.some.trend}), full avg10 {snapshot.memory.full.avg10}"
            )
            print(
                f"cpu PSI some avg10/60/300 = "
                f"{snapshot.cpu.some.avg10}/{snapshot.cpu.some.avg60}/{snapshot.cpu.some.avg300} "
                f"(trend {snapshot.cpu.some.trend})"
            )
        return 0

    # check
    policy = load_policy(args.policy)
    decision = decide(
        snapshot,
        weight=args.weight,
        policy=policy,
        writing_mode=writing_mode_enabled(args.state),
    )
    if args.json:
        print(json.dumps({**_snapshot_dict(snapshot), "decision": decision.to_dict()}, indent=2))
    else:
        d = _snapshot_dict(snapshot)
        print(f"weight={args.weight} writing_mode={'on' if decision.writing_mode else 'off'}")
        print(f"MemAvailable {d['mem_available_mb']}MiB / {d['mem_total_mb']}MiB")
        print(
            f"memory PSI some avg10 {snapshot.memory.some.avg10} (trend {snapshot.memory.some.trend}), "
            f"full avg10 {snapshot.memory.full.avg10}; cpu PSI some avg10 {snapshot.cpu.some.avg10}"
        )
        print(f"verdict: {decision.verdict.value}")
        for r in decision.reasons:
            print(f"  - {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
