"""Neutral job states and how they read in plain words (design doc: "Job states in plain words").

Adapters map their scheduler's raw states onto ``State``; everything else in HPC Navigator works
with these. A site's ``map_state`` hook may replace the sentence, never the state.
"""

from __future__ import annotations

from enum import StrEnum


class State(StrEnum):
    WAITING = "waiting"
    STARTING = "starting"
    STUCK_STARTING = "stuck_starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    PAUSED = "paused"
    SUSPENDED = "suspended"
    FAILED = "failed"
    FINISHED = "finished"
    STOPPED = "stopped"
    UNKNOWN = "unknown"


ACTIVE = frozenset(
    {
        State.WAITING,
        State.STARTING,
        State.STUCK_STARTING,
        State.RUNNING,
        State.RESTARTING,
        State.PAUSED,
    }
)
ENDED = frozenset({State.FAILED, State.FINISHED, State.STOPPED})

STUCK_START_S = 180
"""A job still starting after this long is "stuck starting" (P2: a pod sat 11 min holding a GPU)."""
IMAGE_PULL_S = 1800
"""How long a job may download its container image before it reads as stuck instead: a first
pull of the 15 GB AlphaFold3 image took about 4 minutes on a cold node (2026-10-29)."""


def plain(
    state: State,
    *,
    node: str | None = None,
    attempt: int | None = None,
    waiting: str | None = None,
    error: str | None = None,
    raw: str | None = None,
    gpus: float | None = None,
) -> str:
    """The state as one plain sentence. ``gpus`` is how many the job asked for: only a job that
    asked for some holds one while it starts."""
    if state is State.WAITING:
        return waiting or "Waiting for a GPU"
    if state is State.STARTING:
        return waiting or "Starting"
    if state is State.STUCK_STARTING:
        where = f" on node {node}" if node else ""
        held = ", and the GPU is held" if (gpus or 0) > 0 else ""
        return f"Stuck starting{where}{held}"
    if state is State.RUNNING:
        return "Running"
    if state is State.RESTARTING:
        return (
            f"Restarting after a crash (attempt {attempt})"
            if attempt
            else "Restarting after a crash"
        )
    if state is State.PAUSED:
        return "Paused: another job took the GPU"
    if state is State.SUSPENDED:
        return "Suspended; your files are kept"
    if state is State.FAILED:
        return f"Stopped with an error: {error}" if error else "Stopped with an error"
    if state is State.FINISHED:
        return "Finished"
    if state is State.STOPPED:
        return "Stopped"
    return f"State not recognised ({raw})" if raw else "State not known"


NEXT_STEP: dict[State, str | None] = {
    State.WAITING: None,
    State.STARTING: None,
    State.STUCK_STARTING: "Resubmit it, avoiding that node",
    State.RUNNING: None,
    State.RESTARTING: "Stop it and read the error",
    State.PAUSED: "It resumes from the last checkpoint, if there is one",
    State.SUSPENDED: "Resume it when you need it",
    State.FAILED: "Read the error and its suggested fix",
    State.FINISHED: "Download or copy the results",
    State.STOPPED: None,
    State.UNKNOWN: None,
}
