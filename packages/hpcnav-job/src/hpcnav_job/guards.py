"""The guards inside the job, as plain logic (``run.py`` and ``wrappers/hpcnav-run`` use them).

- **Crash-loop guard.** Each start and end is appended to ``<job dir>/guard/attempts``. A start
  that follows N failed starts in a row (default 3) refuses to run the command and exits 0, so a
  scheduler that re-creates failed pods (P1) stops. A start counts as failed if it ended with a
  non-zero code, or never recorded an end (killed outright, e.g. out of memory). An end by
  signal (preemption) breaks the run, as does a gap of more than ``window_s`` between starts, so
  a job resubmitted later under the same name starts afresh.
- **Time cap.** With ``--expected-hours H``, the command gets about 1.5 x H. ``hpcnav extend``
  adds hours by writing ``<job dir>/guard/extend_hours``, read every minute.
"""

import os
import time
from typing import List, Optional, Tuple

ATTEMPTS = "attempts"
EXTEND = "extend_hours"
CAP_FACTOR = 1.5


def attempts_path(guard_dir: str) -> str:
    return os.path.join(guard_dir, ATTEMPTS)


def read_attempts(guard_dir: str) -> List[Tuple[float, str, str]]:
    """``(time, "start"|"end", detail)`` lines, oldest first; unreadable lines are skipped."""
    out = []
    try:
        with open(attempts_path(guard_dir), encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[1] in ("start", "end"):
                    try:
                        out.append((float(parts[0]), parts[1], parts[2] if len(parts) > 2 else ""))
                    except ValueError:
                        continue
    except OSError:
        pass
    return out


def append_attempt(
    guard_dir: str, what: str, detail: str = "", when: Optional[float] = None
) -> None:
    os.makedirs(guard_dir, exist_ok=True)
    with open(attempts_path(guard_dir), "a", encoding="utf-8") as fh:
        fh.write(
            "{:.3f} {} {}\n".format(time.time() if when is None else when, what, detail).rstrip()
            + "\n"
        )
        fh.flush()


def failed_in_a_row(lines: List[Tuple[float, str, str]], window_s: float) -> int:
    """How many of the most recent starts failed, in an unbroken run."""
    starts: List[Tuple[float, Optional[str]]] = []
    for t, what, detail in lines:
        if what == "start":
            starts.append((t, None))
        elif starts and starts[-1][1] is None:
            starts[-1] = (starts[-1][0], detail)
    count = 0
    later: Optional[float] = None
    for t, outcome in reversed(starts):
        if later is not None and later - t > window_s:
            break
        if outcome is None or (outcome.lstrip("-").isdigit() and outcome != "0"):
            count += 1
            later = t
            continue
        break  # a success or a signal ends the run
    return count


def time_cap_s(expected_hours: Optional[float], guard_dir: Optional[str]) -> Optional[float]:
    if not expected_hours:
        return None
    return (expected_hours * CAP_FACTOR + extension_hours(guard_dir)) * 3600


def extension_hours(guard_dir: Optional[str]) -> float:
    if not guard_dir:
        return 0.0
    try:
        with open(os.path.join(guard_dir, EXTEND), encoding="utf-8") as fh:
            return max(0.0, float(fh.read().strip() or 0))
    except (OSError, ValueError):
        return 0.0
