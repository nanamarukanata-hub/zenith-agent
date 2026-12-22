"""Read Linux PSI (/proc/pressure/*) and /proc/meminfo.

Pure parsers are separated from file IO so tests can feed fixture text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

PROC_PRESSURE_MEMORY = Path("/proc/pressure/memory")
PROC_PRESSURE_CPU = Path("/proc/pressure/cpu")
PROC_MEMINFO = Path("/proc/meminfo")


@dataclass
class PsiLine:
    avg10: float = 0.0
    avg60: float = 0.0
    avg300: float = 0.0
    total: int = 0

    @property
    def trend(self) -> str:
        """Rising / falling / flat from short vs long window (epsilon 0.05)."""
        eps = 0.05
        if self.avg10 > self.avg300 + eps and self.avg10 >= self.avg60:
            return "rising"
        if self.avg10 + eps < self.avg300 and self.avg10 <= self.avg60:
            return "falling"
        return "flat"


@dataclass
class Psi:
    some: PsiLine = field(default_factory=PsiLine)
    full: PsiLine = field(default_factory=PsiLine)


@dataclass
class Snapshot:
    mem_available_kb: int
    mem_total_kb: int
    memory: Psi
    cpu: Psi

    @property
    def mem_available_mb(self) -> float:
        return self.mem_available_kb / 1024.0

    @property
    def mem_available_ratio(self) -> float:
        return self.mem_available_kb / self.mem_total_kb if self.mem_total_kb else 0.0


_PSI_RE = re.compile(
    r"^(some|full)\s+avg10=([\d.]+)\s+avg60=([\d.]+)\s+avg300=([\d.]+)\s+total=(\d+)"
)


def parse_psi(text: str) -> Psi:
    psi = Psi()
    for line in text.splitlines():
        m = _PSI_RE.match(line.strip())
        if not m:
            continue
        entry = PsiLine(
            avg10=float(m.group(2)),
            avg60=float(m.group(3)),
            avg300=float(m.group(4)),
            total=int(m.group(5)),
        )
        setattr(psi, m.group(1), entry)
    return psi


def parse_meminfo(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = re.match(r"^(\w+):\s+(\d+)", line)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


def read_snapshot(
    pressure_memory: Path = PROC_PRESSURE_MEMORY,
    pressure_cpu: Path = PROC_PRESSURE_CPU,
    meminfo: Path = PROC_MEMINFO,
) -> Snapshot:
    mem = parse_meminfo(Path(meminfo).read_text())
    return Snapshot(
        mem_available_kb=mem.get("MemAvailable", 0),
        mem_total_kb=mem.get("MemTotal", 0),
        memory=parse_psi(Path(pressure_memory).read_text()),
        cpu=parse_psi(Path(pressure_cpu).read_text()),
    )


def limited_snapshot() -> Snapshot:
    """Light jobs on Linux without PSI. Keep memory floors and any available PSI."""
    import os
    import sys
    mem = parse_meminfo(PROC_MEMINFO.read_text())
    available = mem.get("MemAvailable", 0)
    total = mem.get("MemTotal", 0)
    # Reserve extra headroom when stalls cannot be measured.
    available = max(0, available - max(512 * 1024, total // 10))
    if os.getloadavg()[0] > 2 * len(os.sched_getaffinity(0)):
        available = 0
    print("PSI 未提供。軽量作業のみ、空きメモリの余裕と負荷平均を検査", file=sys.stderr)
    return Snapshot(
        mem_available_kb=available, mem_total_kb=total,
        memory=parse_psi(PROC_PRESSURE_MEMORY.read_text()) if PROC_PRESSURE_MEMORY.exists() else Psi(),
        cpu=parse_psi(PROC_PRESSURE_CPU.read_text()) if PROC_PRESSURE_CPU.exists() else Psi(),
    )
