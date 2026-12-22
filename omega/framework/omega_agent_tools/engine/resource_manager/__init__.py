"""ZEYIN Resource Manager: PSI + MemAvailable based staged admission control.

Internal to ZEYIN only; does not touch systemd / boot-recovery / system config.
"""
from .decision import Decision, Verdict, decide
from .policy import load_policy, set_writing_mode, writing_mode_enabled
from .pressure import Psi, PsiLine, Snapshot, parse_meminfo, parse_psi, read_snapshot

__all__ = [
    "Decision",
    "Verdict",
    "decide",
    "load_policy",
    "set_writing_mode",
    "writing_mode_enabled",
    "Psi",
    "PsiLine",
    "Snapshot",
    "parse_meminfo",
    "parse_psi",
    "read_snapshot",
]
__version__ = "0.1.0"
