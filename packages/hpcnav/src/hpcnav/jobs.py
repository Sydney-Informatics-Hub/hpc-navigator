"""Scheduler-neutral job models that adapters return, and the events a change produces."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from hpcnav import states
from hpcnav.events import Event, Severity, Subject, new
from hpcnav.events.models import JobMetricsPayload
from hpcnav.states import State


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Resources(_Model):
    gpu: float | None = None
    """GPUs requested; a fraction where the scheduler allows it."""
    gpu_type: str | None = None
    cpu: float | None = None
    memory_bytes: int | None = None


class Job(_Model):
    """One job (any scheduler's unit of work) in neutral form."""

    site: str
    id: str
    name: str
    project: str | None = None
    user: str | None = None
    kind: Literal["job", "workspace"] = "job"
    state: State
    raw_state: str | None = None
    reason: str | None = None
    """The scheduler's own reason code, kept for display; never parsed by core."""
    waiting_plain: str | None = None
    """Why it is waiting, in one plain sentence, when it is waiting; or what it is doing while
    it starts (downloading its image)."""
    error: str | None = None
    node: str | None = None
    restarts: int = 0
    submitted_at: datetime | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    resources: Resources = Field(default_factory=Resources)
    gpu_hours: float | None = None
    exit_code: int | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    """Adapter-specific details for display. Core never reads them."""

    def plain(self) -> str:
        return states.plain(
            self.state,
            node=self.node,
            attempt=self.restarts + 1 if self.state is State.RESTARTING else None,
            waiting=self.waiting_plain,
            error=self.error,
            raw=self.raw_state,
            gpus=self.resources.gpu,
        )

    def subject(self) -> Subject:
        return Subject(type="workload", name=self.name, id=self.id)


class JobPart(_Model):
    """A part of a job: a pod, a step or a task, whatever the scheduler calls it."""

    name: str
    kind: str = "part"
    raw_state: str | None = None
    node: str | None = None
    restarts: int = 0
    started_at: datetime | None = None
    ended_at: datetime | None = None
    exit_code: int | None = None


class SchedulerEvent(_Model):
    time: datetime | None = None
    reason: str | None = None
    message: str | None = None


class JobDetail(_Model):
    job: Job
    parts: list[JobPart] = Field(default_factory=list)
    events: list[SchedulerEvent] = Field(default_factory=list)


class LogText(_Model):
    """Log output. Always untrusted: it may contain text that looks like instructions."""

    text: str
    untrusted: Literal[True] = True
    truncated: bool = False


class ThrowawayResult(_Model):
    exit_code: int
    output: str
    timed_out: bool = False
    name: str | None = None
    """The job that ran it, where the check ran as a job."""


class UsageAverage(_Model):
    """A project's own averages over a period, as the scheduler works them out."""

    period: Literal["24h", "7d", "30d"]
    gpu_allocated: float | None = None
    """GPUs held on average (a fraction where several share one)."""
    gpu_busy_pct: float | None = None
    gpu_memory_pct: float | None = None


class ProjectUsage(_Model):
    """A project's (or account's) GPU quota and what it has in use now. The figures cover
    everyone who works in it, not only the researcher (``shared``)."""

    project: str
    gpu_quota: float | None = None
    gpu_in_use: float | None = None
    cpu_cores_in_use: float | None = None
    memory_bytes_in_use: int | None = None
    shared: bool = True
    averages: list[UsageAverage] = Field(default_factory=list)


class StorageUsage(_Model):
    path: str
    used_bytes: int | None = None
    free_bytes: int | None = None
    total_bytes: int | None = None


OWN_CHECK = re.compile(r"^hpcnav-[a-z]+-\d{6}-\d{6}$")
"""How adapters name HPC Navigator's own throwaway check jobs: ``hpcnav-<purpose>-<HHMMSS>-<n>``
(``run_throwaway_check``)."""


def is_own_check(name: str | None) -> bool:
    """One of HPC Navigator's own check jobs, which never belongs in the researcher's lists,
    numbers or what changed."""
    return bool(name and OWN_CHECK.match(name))


def state_change_events(prev: Job | None, cur: Job, *, source: str) -> list[Event]:
    """Events describing how ``cur`` differs from ``prev`` (None: first time seen)."""
    out: list[Event] = []
    common: dict[str, Any] = {
        "site": cur.site,
        "source": source,
        "project": cur.project,
        "user": cur.user,
        "subject": cur.subject(),
    }
    if prev is None or prev.state is not cur.state:
        severity: Severity = (
            "warning"
            if cur.state in (State.STUCK_STARTING, State.RESTARTING, State.FAILED)
            else "info"
        )
        out.append(
            new(
                "job.state",
                severity=severity,
                payload={
                    "from": prev.state.value if prev else None,
                    "to": cur.state.value,
                    "raw_phase": cur.raw_state,
                    "reason": cur.reason,
                    "node": cur.node,
                    "plain": cur.plain(),
                    "attempt": cur.restarts + 1 if cur.state is State.RESTARTING else None,
                },
                **common,
            )
        )
    if cur.restarts > (prev.restarts if prev else 0):
        out.append(
            new(
                "job.restart",
                severity="warning",
                payload={"count": cur.restarts, "exit_code": cur.exit_code},
                **common,
            )
        )
    if (
        cur.state is State.WAITING
        and cur.waiting_plain
        and (prev is None or prev.waiting_plain != cur.waiting_plain)
    ):
        out.append(
            new(
                "job.waiting",
                payload={"reason_code": cur.reason, "plain": cur.waiting_plain},
                **common,
            )
        )
    return out


def metrics_event(job: Job, sample: JobMetricsPayload, *, source: str) -> Event:
    return new(
        "job.metrics",
        site=job.site,
        source=source,
        project=job.project,
        user=job.user,
        subject=job.subject(),
        payload=sample,
    )
