"""Staged allow / wait / deny decision.

Not a single fixed threshold: the verdict combines
  * absolute MemAvailable floors per weight (deny / wait bands),
  * memory PSI some/full avg10 bands per weight,
  * PSI trend (rising short-window pressure downgrades allow -> wait),
  * CPU PSI some band,
  * writing-mode policy (heavy background work is suppressed while writing).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .policy import DEFAULT_POLICY
from .pressure import Snapshot


class Verdict(str, Enum):
    ALLOW = "allow"   # 実行可
    WAIT = "wait"     # 待機
    DENY = "deny"     # 不可


@dataclass
class Decision:
    verdict: Verdict
    weight: str
    writing_mode: bool
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict.value,
            "weight": self.weight,
            "writing_mode": self.writing_mode,
            "reasons": self.reasons,
        }


def decide(
    snapshot: Snapshot,
    weight: str = "light",
    policy: dict | None = None,
    writing_mode: bool = False,
) -> Decision:
    policy = policy or DEFAULT_POLICY
    weights = policy.get("weights", {})
    if weight not in weights:
        raise ValueError(f"unknown weight: {weight!r} (known: {sorted(weights)})")
    cfg = weights[weight]
    reasons: list[str] = []
    avail_mb = snapshot.mem_available_mb
    mem_some = snapshot.memory.some
    mem_full = snapshot.memory.full
    cpu_some = snapshot.cpu.some

    # --- DENY band (hard floors) ---
    if avail_mb < cfg["deny_below_mb"]:
        reasons.append(
            f"MemAvailable {avail_mb:.0f}MiB < deny floor {cfg['deny_below_mb']}MiB for {weight}"
        )
        return Decision(Verdict.DENY, weight, writing_mode, reasons)
    if mem_some.avg10 >= cfg["mem_psi_some_deny_avg10"]:
        reasons.append(
            f"memory PSI some avg10 {mem_some.avg10:.2f} >= deny {cfg['mem_psi_some_deny_avg10']}"
        )
        return Decision(Verdict.DENY, weight, writing_mode, reasons)
    if mem_full.avg10 >= cfg["mem_psi_full_deny_avg10"]:
        reasons.append(
            f"memory PSI full avg10 {mem_full.avg10:.2f} >= deny {cfg['mem_psi_full_deny_avg10']}"
        )
        return Decision(Verdict.DENY, weight, writing_mode, reasons)

    verdict = Verdict.ALLOW

    # --- WAIT band (soft floors / pressure / trend) ---
    if avail_mb < cfg["wait_below_mb"]:
        verdict = Verdict.WAIT
        reasons.append(
            f"MemAvailable {avail_mb:.0f}MiB < wait floor {cfg['wait_below_mb']}MiB for {weight}"
        )
    if mem_some.avg10 >= cfg["mem_psi_some_wait_avg10"]:
        verdict = Verdict.WAIT
        reasons.append(
            f"memory PSI some avg10 {mem_some.avg10:.2f} >= wait {cfg['mem_psi_some_wait_avg10']}"
        )
    if cpu_some.avg10 >= cfg["cpu_psi_some_wait_avg10"]:
        verdict = Verdict.WAIT
        reasons.append(
            f"cpu PSI some avg10 {cpu_some.avg10:.2f} >= wait {cfg['cpu_psi_some_wait_avg10']}"
        )
    # Rising trend: short window worse than both longer windows -> not yet
    # in a wait band by level, but heading there; downgrade one stage.
    if (
        verdict is Verdict.ALLOW
        and mem_some.trend == "rising"
        and mem_some.avg10 >= cfg["mem_psi_some_wait_avg10"] / 2
    ):
        verdict = Verdict.WAIT
        reasons.append(
            f"memory PSI some trend=rising (avg10 {mem_some.avg10:.2f} > avg60 {mem_some.avg60:.2f} > avg300 {mem_some.avg300:.2f})"
        )

    # --- Writing-mode policy: suppress heavy background work ---
    wm = policy.get("writing_mode", {})
    if writing_mode and weight == "heavy" and wm.get("suppress_heavy", True):
        abundant = (
            wm.get("allow_heavy_when_abundant", False)
            and avail_mb >= wm.get("abundant_available_mb", float("inf"))
            and mem_some.avg10 <= wm.get("abundant_mem_psi_some_max_avg10", 0.0)
        )
        if abundant:
            reasons.append("writing mode: heavy allowed by abundant-resource override")
        elif verdict is Verdict.ALLOW:
            verdict = Verdict.WAIT
            reasons.append("writing mode: heavy background work suppressed")
        else:
            reasons.append("writing mode: heavy suppression also applies")

    if not reasons:
        reasons.append(
            f"MemAvailable {avail_mb:.0f}MiB, memory PSI some avg10 {mem_some.avg10:.2f} (trend {mem_some.trend}), cpu PSI some avg10 {cpu_some.avg10:.2f}"
        )
    return Decision(verdict, weight, writing_mode, reasons)
