"""The CPU a command and everything it started use, from ``/proc`` (Linux only).

On a shared GPU (a fraction) the GPU's busy figure is the whole GPU's, other jobs' included, so
the idle guard judges the job by this instead: a job whose processes together use almost no
CPU isn't driving its GPU. The bash wrapper (``wrappers/hpcnav-run``) reads the same way.
"""

import os
import time
from typing import Dict, List, NamedTuple, Optional

TOP_PROCESSES = 8


class CpuReading(NamedTuple):
    percent: float
    """Percent of one core used by all the processes together."""
    top: List[float]
    """Each process's percent of one core, busiest first, at most ``TOP_PROCESSES``."""


def tree_ticks(root: int, proc: str = "/proc") -> Optional[int]:
    """CPU clock ticks used so far by ``root`` and its descendants; None without ``/proc``."""
    per = process_ticks(root, proc)
    return None if per is None else sum(per.values())


def process_ticks(root: int, proc: str = "/proc") -> Optional[Dict[int, int]]:
    """CPU clock ticks used so far by ``root`` and each descendant, by PID; None without
    ``/proc`` or once ``root`` has ended."""
    parents: Dict[int, int] = {}
    ticks: Dict[int, int] = {}
    try:
        names = os.listdir(proc)
    except OSError:
        return None
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(proc, name, "stat")) as f:
                stat = f.read()
        except OSError:
            continue  # it ended meanwhile
        # "pid (comm) state ppid ... utime stime ...": comm may hold spaces and parentheses
        rest = stat[stat.rfind(")") + 2 :].split()
        if len(rest) < 13:
            continue
        try:
            parents[int(name)] = int(rest[1])
            ticks[int(name)] = int(rest[11]) + int(rest[12])
        except ValueError:
            continue
    if root not in ticks:
        return None
    out = {}
    for pid, used in ticks.items():
        p, hops = pid, 0
        while p != root and p in parents and hops < 64:
            p, hops = parents[p], hops + 1
        if p == root:
            out[pid] = used
    return out


class TreeCpu:
    """Percent of one core used by a command's processes since the last reading, in all and
    per process (numbers only, no command names)."""

    def __init__(self, root: int, proc: str = "/proc") -> None:
        self.root, self.proc = root, proc
        try:
            self.hz = float(os.sysconf("SC_CLK_TCK"))
        except (AttributeError, ValueError, OSError):
            self.hz = 100.0
        self._last = process_ticks(root, proc)
        self._at = time.monotonic()

    @property
    def available(self) -> bool:
        return self._last is not None

    def read(self) -> Optional[CpuReading]:
        now, per = time.monotonic(), process_ticks(self.root, self.proc)
        last, at = self._last, self._at
        self._last, self._at = per, now
        if per is None or last is None or now <= at:
            return None
        scale = 100.0 / self.hz / (now - at)
        # A process that ended takes its ticks with it, so the total can drop: never below 0
        total = max(0.0, scale * (sum(per.values()) - sum(last.values())))
        shares = sorted(
            (max(0, t - last.get(pid, 0)) * scale for pid, t in per.items()), reverse=True
        )
        return CpuReading(total, shares[:TOP_PROCESSES])

    def percent(self) -> Optional[float]:
        reading = self.read()
        return None if reading is None else reading.percent
