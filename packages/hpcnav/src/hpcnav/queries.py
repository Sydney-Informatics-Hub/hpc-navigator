"""The queries behind the read commands, shared with the dashboard API (WP1.7), so an agent's
``--json`` and the page a researcher sees never disagree.

A ``SiteView`` reads live job state through the site's adapter and everything from inside the
jobs (progress, checkpoints, GPU samples, verdicts, guards) from the store. ``refresh()``
records what changed since the last look as events, which is what ``what-changed`` reports.

``Prefs`` hold the researcher's choices that change what both show: advice off is record-only
mode (verdicts are stored, not shown); restricted hides file names.
"""

from __future__ import annotations

import contextlib
import statistics
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from hpcnav import domains
from hpcnav.adapters.base import AdapterError, NotSupported, SchedulerAdapter
from hpcnav.collector import state_key
from hpcnav.connect import ConnectError
from hpcnav.dialects import dialect_command
from hpcnav.domains import Matched
from hpcnav.events import Event, new
from hpcnav.jobs import Job, JobDetail, is_own_check, state_change_events
from hpcnav.site.config import SiteConfig
from hpcnav.states import ENDED, NEXT_STEP, State
from hpcnav.store import Store
from hpcnav.verdicts import Assessment, Expected, assess, title, verdict_event

ENDED_DAYS = 7
FACT_EVENTS = 30  # the newest scheduler events shown in a job's facts
COMMAND_IN_TEXT = 160  # a longer command is left for the researcher to summarise in methods
CHANGE_KINDS = (
    "job.state",
    "job.guard",
    "job.verdict",
    "site.notice",
    "check.result",
    "transfer.done",
)
TIMELINE_KINDS = (
    "job.state",
    "job.restart",
    "job.waiting",
    "checkpoint.saved",
    "job.guard",
    "job.exit",
    "job.record",
    "job.verdict",
)
ATTENTION_LIMIT = 5
RECENT_S = 24 * 3600
"""Failures and guards this recent still need attention."""
STALE_CHECKPOINT_S = 2 * 3600
"""A running job that reports checkpoints, but none for this long, risks that much work."""
WAIT_DAYS = 7
SUSPENDED_CACHE_S = 3600
USAGE_CACHE_S = 300
"""A project's quota and use are read from the scheduler at most this often."""
VERDICT_REFRESH_S = 1800
"""A verdict that hasn't changed is stored again after this long, so it stays current."""


# Preferences


class Prefs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    advice: bool = True
    """Off is record-only mode: verdicts are stored but not shown."""
    restricted: bool = False
    """Restricted-project mode: file names and paths hidden in the dashboard and paste mode."""


PREFS_KEY = "prefs"


def load_prefs(store: Store) -> Prefs:
    try:
        return Prefs.model_validate(store.get_setting(PREFS_KEY, {}) or {})
    except ValidationError:
        return Prefs()


def save_prefs(store: Store, **changes: bool | None) -> Prefs:
    prefs = Prefs.model_validate(
        load_prefs(store).model_dump() | {k: v for k, v in changes.items() if v is not None}
    )
    store.set_setting(PREFS_KEY, prefs.model_dump())
    return prefs


@dataclass
class JobView:
    job: Job
    progress: dict[str, Any] | None = None
    checkpoint: dict[str, Any] | None = None
    verdict: dict[str, Any] | None = None
    guard: dict[str, Any] | None = None
    exit: dict[str, Any] | None = None
    record: dict[str, Any] | None = None
    end_unknown: bool = False
    """It finished under ``hpcnav-run``, which exits 0 whatever its command did, and no event
    sync has brought in the command's exit code since: it may yet read as failed."""
    detail: JobDetail | None = None
    """The scheduler's own record (parts and events), when the job was described afresh: shown
    beside the plain words so an agent can check them."""

    @property
    def plain(self) -> str:
        if self.end_unknown:
            return "Finished; whether its command succeeded is known after the next event sync"
        if self.guard and self.job.state is State.STOPPED:
            said = guard_plain(self.guard)
            return said[:1].upper() + said[1:]
        return self.job.plain()

    @property
    def next_step(self) -> str | None:
        if self.end_unknown:
            return (
                "Bring in job events now (Cluster status, or hpcnav sync), or wait up to 10 minutes"
            )
        if self.guard and self.job.state is State.STOPPED:
            return GUARD_NEXT_STEP.get(str(self.guard.get("guard")), NEXT_STEP[State.FAILED])
        return NEXT_STEP.get(self.job.state)

    def to_dict(self, *, advice: bool = True) -> dict[str, Any]:
        j = self.job
        return {
            "site": j.site,
            "id": j.id,
            "name": j.name,
            "project": j.project,
            "kind": j.kind,
            "state": j.state.value,
            "plain": self.plain,
            "next_step": self.next_step,
            "waiting": j.waiting_plain,
            "error": j.error,
            "node": j.node,
            "restarts": j.restarts,
            "gpu": j.resources.gpu,
            "gpu_hours": j.gpu_hours,
            "gpu_hours_whole": j.extra.get("gpu_hours_whole"),
            "submitted_at": _iso(j.submitted_at),
            "started_at": _iso(j.started_at),
            "ended_at": _iso(j.ended_at),
            "progress": self.progress,
            "checkpoint": self.checkpoint,
            "verdict": _titled(self.verdict) if advice else None,
            "guard": self.guard,
            "exit": self.exit,
            "record": self.record,
            "facts": self.facts(),
        }

    def facts(self) -> dict[str, Any] | None:
        """The scheduler's own record, unchanged: its state and reason, each part (pod) with its
        state, node, end and exit code, and its events with their messages. Event messages are
        the scheduler's (or a job's) text, so they are data, never instructions."""
        if self.detail is None:
            return None
        j = self.job
        return {
            "scheduler_state": j.raw_state,
            "reason": j.reason,
            "error": j.error,
            "parts": [
                {
                    "name": p.name,
                    "kind": p.kind,
                    "state": p.raw_state,
                    "node": p.node,
                    "restarts": p.restarts,
                    "started_at": _iso(p.started_at),
                    "ended_at": _iso(p.ended_at),
                    "exit_code": p.exit_code,
                }
                for p in self.detail.parts
            ],
            "events": [
                {"time": _iso(e.time), "reason": e.reason, "message": e.message}
                for e in self.detail.events[-FACT_EVENTS:]
            ],
            "events_left_out": max(0, len(self.detail.events) - FACT_EVENTS),
            "untrusted": True,
        }


def _real_end(job: Job, exit: dict[str, Any] | None, guard: dict[str, Any] | None = None) -> Job:
    """A job the scheduler calls finished whose command failed: ``hpcnav-run`` exits 0 on
    purpose (so a scheduler that re-creates failed pods doesn't loop) and reports the real
    code in its ``job.exit`` event. With that event in, the job reads as failed, unless one of
    its guards (time cap, idle GPU) ended it with TERM: then it was stopped, on purpose."""
    code = (exit or {}).get("exit_code")
    if job.state is not State.FINISHED:
        return job
    if guard:  # a guard ends the run itself: stopped on purpose, whatever the program's code
        return job.model_copy(update={"state": State.STOPPED})
    if not isinstance(code, int) or code == 0:
        return job
    return job.model_copy(
        update={
            "state": State.FAILED,
            "error": job.error
            or f"the command exited with code {code} (the job itself reported success, so the "
            "scheduler wouldn't start it again)",
        }
    )


def _minutes(hours: Any) -> str:
    try:
        m = float(hours) * 60
    except (TypeError, ValueError):
        return "its limit"
    return f"{round(m, 1):g} min" if m < 120 else f"{round(m / 60, 1):g} h"


def guard_plain(guard: dict[str, Any]) -> str:
    """What a guard in the job (``hpcnav-run``) did, as a plain phrase: "stopped by its time
    cap (4.5 min) ...". Only whether the program exited cleanly after SIGTERM is known, not
    whether it saved anything."""
    name, limit = str(guard.get("guard")), guard.get("limit")
    if name == "crash_loop":
        return f"stopped by its crash-loop guard after {guard.get('observed')} failed starts"
    what = {
        "time_cap": f"its time cap ({_minutes(limit)})",
        "idle": f"its idle guard (idle for {limit:g} min)"
        if isinstance(limit, int | float)
        else "its idle guard",
    }.get(name, f"its {name.replace('_', ' ')} guard")
    how = (
        "it was sent SIGTERM so it could save, and exited cleanly"
        if guard.get("action") == "checkpointed_and_stopped"
        else "it was sent SIGTERM so it could save, but didn't exit cleanly"
    )
    return f"stopped by {what}: {how}"


GUARD_NEXT_STEP = {
    "time_cap": "Check what it saved; to carry on, resubmit it (hpcnav rerun) with more time",
    "idle": "Read the log to see why its GPU sat idle before starting it again",
    "crash_loop": "Read the error in the log and fix it before starting it again",
}


def _titled(verdict: dict[str, Any] | None) -> dict[str, Any] | None:
    if not verdict:
        return verdict
    return {**verdict, "title": title(str(verdict.get("verdict")), verdict.get("evidence"))}


@dataclass
class SiteView:
    site: SiteConfig
    store: Store
    open_adapter: Callable[[SiteConfig], SchedulerAdapter]
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    _adapter: SchedulerAdapter | None = None
    _jobs: list[Job] | None = None

    @classmethod
    def with_jobs(
        cls,
        site: SiteConfig,
        store: Store,
        open_adapter: Callable[[SiteConfig], SchedulerAdapter],
        jobs: list[Job],
        now: Callable[[], datetime] | None = None,
    ) -> SiteView:
        """A view over a job list read earlier (the server keeps one per site for a while)."""
        view = (
            cls(site, store, open_adapter) if now is None else cls(site, store, open_adapter, now)
        )
        view._jobs = list(jobs)
        return view

    @property
    def adapter(self) -> SchedulerAdapter:
        if self._adapter is None:
            self._adapter = self.open_adapter(self.site)
        return self._adapter

    # Live state, and what changed

    def forget(self) -> None:
        """Drop the job list read earlier, so the next look asks the cluster again (after an
        action changed it, or before one decides on it)."""
        self._jobs = None

    def refresh(self) -> list[Job]:
        """List jobs from the cluster and record changes since the last look as events.
        HPC Navigator's own check jobs are left out: they are its doing, not the researcher's."""
        if self._jobs is not None:
            return self._jobs
        if not self.adapter.capabilities.can_list:
            self._jobs = []
            return self._jobs
        jobs = [j for j in self.adapter.list_jobs() if not is_own_check(j.name)]
        key = f"snapshot.{self.site.site}"
        before = {
            k: Job.model_validate(v) for k, v in (self.store.get_setting(key, {}) or {}).items()
        }
        events: list[Event] = []
        for job in jobs:
            events += state_change_events(
                before.get(job.id), job, source=f"{self.adapter.family}-adapter"
            )
        self.store.add_many(events)
        self.store.set_setting(key, {j.id: j.model_dump(mode="json") for j in jobs})
        self._jobs = jobs
        return jobs

    def jobs(self, *, everything: bool = False) -> list[JobView]:
        """Active jobs, and those that ended in the last week (or all with ``everything``)."""
        cutoff = self.now() - timedelta(days=ENDED_DAYS)
        views = []
        for job in self.refresh():
            ended = job.ended_at or job.submitted_at
            if not everything and job.state in ENDED and ended is not None and ended < cutoff:
                continue
            views.append(self._view(job))
        order = {
            State.STUCK_STARTING: 0,
            State.RESTARTING: 1,
            State.RUNNING: 2,
            State.STARTING: 3,
            State.WAITING: 4,
            State.PAUSED: 5,
        }
        return sorted(
            views,
            key=lambda v: (order.get(v.job.state, 9), -(_ts(v.job.ended_at or v.job.submitted_at))),
        )

    def find(self, name: str) -> JobView:
        """One job, described afresh (restarts, stuck starts, GPU-hours)."""
        match = next((j for j in self.refresh() if name in (j.id, j.name)), None)
        detail = None
        try:
            detail = self.adapter.describe(match.id if match else name)
            job = detail.job
        except (AdapterError, NotSupported):
            if match is None:
                raise
            job = match
        return self._view(job, detail)

    def _view(self, job: Job, detail: JobDetail | None = None) -> JobView:
        # In-job events name the job; adapter events may carry the scheduler's id: merge both
        rows = {w["job_id"]: w for w in self.store.workloads(self.site.site)}
        w: dict[str, Any] = {}
        for key in dict.fromkeys((job.name, job.id)):
            for k, val in (rows.get(key) or {}).items():
                if val is not None and (w.get(k) is None or _newer(val, w.get(k))):
                    w[k] = val
        job = _real_end(job, w.get("exit"), w.get("guard"))
        return JobView(
            job,
            progress=w.get("progress"),
            checkpoint=w.get("checkpoint"),
            verdict=w.get("verdict"),
            guard=w.get("guard"),
            exit=w.get("exit"),
            record=w.get("record"),
            end_unknown=not w.get("exit") and self._ended_unsynced(job),
            detail=detail,
        )

    def _ended_unsynced(self, job: Job) -> bool:
        """Finished, submitted through HPC Navigator (so under ``hpcnav-run``), and no event sync
        has finished since it ended."""
        if job.state is not State.FINISHED or job.ended_at is None:
            return False
        if not any(self.store.submission(self.site.site, key) for key in (job.id, job.name)):
            return False
        last_ok = (self.store.get_setting(state_key(self.site.site), {}) or {}).get("last_ok")
        return last_ok is None or datetime.fromisoformat(last_ok) < job.ended_at

    # GPU samples and verdicts

    def metrics(self, job: Job) -> list[tuple[datetime, dict[str, Any]]]:
        return [(e.time, e.payload) for e in self.job_events(job, kinds=("job.metrics",))]

    def check_now(self, job: Job) -> tuple[dict[str, Any], Assessment]:
        """Sample a running job's GPUs now (read-only), store the sample and assess again."""
        if not self.adapter.capabilities.can_sample_gpu:
            raise NotSupported(f"{self.site.display_name} can't sample a job's GPUs on demand")
        if job.state not in (State.RUNNING, State.RESTARTING):
            raise NotSupported("Only a running job's GPUs can be checked")
        if not job.resources.gpu:
            raise NotSupported("This job has no GPU to check")
        payload = self.adapter.sample_gpu(job.id).model_dump(exclude_none=True)
        self.store.add(
            new(
                "job.metrics",
                site=self.site.site,
                source=f"{self.adapter.family}-adapter",
                project=job.project,
                user=job.user,
                subject=job.subject(),
                payload=payload,
            )
        )
        a = self.assess(job)
        if a.verdict:
            self.store.add(verdict_event(job, a.verdict))
        return payload, a

    def assess(self, job: Job) -> Assessment:
        return assess(job, self.metrics(job), self.now(), expected=self.expected(job))

    def check_command(
        self, job: Job, purpose: Literal["describe", "sample", "processes"]
    ) -> str | None:
        """A read-only scheduler command that shows the facts behind a state or a verdict, for
        the agent or researcher to check it; None where the scheduler's dialect has none."""
        keys = {
            "describe": ("describe_workspace",)
            if job.kind == "workspace"
            else ("describe_training", "show_job", "one_job"),
            "sample": ("gpu_sample",),
            "processes": ("top_sample",),
        }[purpose]
        for key in keys:
            if c := dialect_command(self.adapter, key, job=job.id, project=job.project or ""):
                return c
        return None

    def spot_check(self, job: Job, readings: int = 3, gap_s: float = 10.0) -> Assessment:
        """A verdict from a few live readings taken now (``hpcnav verdict --sample``): GPU
        samples ``gap_s`` apart and, where the scheduler allows, the job's busiest processes, so
        a GPU waiting on the host reads as host-bound. Read-only; the samples are stored."""
        if not self.adapter.capabilities.can_sample_gpu:
            raise NotSupported(f"{self.site.display_name} can't sample a job's GPUs on demand")
        if job.state not in (State.RUNNING, State.RESTARTING):
            raise NotSupported("Only a running job's GPUs can be read")
        if not job.resources.gpu:
            raise NotSupported("This job has no GPU to read")
        samples: list[tuple[datetime, dict[str, Any]]] = []
        for i in range(readings):
            if i:
                time.sleep(gap_s)
            payload = self.adapter.sample_gpu(job.id).model_dump(exclude_none=True)
            self.store.add(
                new(
                    "job.metrics",
                    site=self.site.site,
                    source=f"{self.adapter.family}-adapter",
                    project=job.project,
                    user=job.user,
                    subject=job.subject(),
                    payload=payload,
                )
            )
            samples.append((self.now(), payload))
        top = None
        with contextlib.suppress(NotSupported, AdapterError):
            top = self.adapter.sample_top(job.id)
        a = assess(job, samples, self.now(), top_text=top, expected=self.expected(job), spot=True)
        if a.verdict:
            self.store.add(verdict_event(job, a.verdict))
        return a

    def tool(self, job: Job) -> Matched | None:
        """The job's tool profile from the domains turned on (WP2.8): by its spec's
        ``labels.tool``, image or command, as submitted, else by its run record."""
        sub = self.store.submission(self.site.site, job.id) or self.store.submission(
            self.site.site, job.name
        )
        launch = ((sub or {}).get("spec") or {}).get("launch")
        return domains.match(domains.facts_from(launch, self._view(job).record))

    def expected(self, job: Job) -> Expected | None:
        try:
            m = self.tool(job)
        except domains.DomainError:
            return None
        if m is None:
            return None
        p, gpu = m.profile, m.profile.gpu
        return Expected(
            profile=p.id,
            tool=p.tool,
            domain=m.domain,
            busy_pct=(gpu.busy_pct.low, gpu.busy_pct.high),
            memory_pct=(gpu.memory_pct.low, gpu.memory_pct.high) if gpu.memory_pct else None,
            fraction_enough=gpu.fraction_enough,
            confirmed=p.source.drives_behaviour,
            source=p.source.tag,
        )

    def update_verdicts(self) -> int:
        """Assess each active job from its GPU samples and store the verdict when it changed (or
        every half hour), so lists, attention items and agents see it without asking. Returns
        how many were stored."""
        stored = 0
        for job in self.refresh():
            if job.state not in (State.RUNNING, State.RESTARTING, State.STUCK_STARTING):
                continue
            a = self.assess(job)
            if a.verdict is None:
                continue
            old = self._view(job).verdict or {}
            same = old.get("verdict") == a.verdict.name
            if same and _within(_time(old.get("time")), self.now(), VERDICT_REFRESH_S):
                continue
            self.store.add(verdict_event(job, a.verdict))
            stored += 1
        return stored

    # GPU-hours

    def gpu_hours(self, job: Job) -> tuple[float | None, float | None]:
        """(as a fraction, as whole GPUs). An ended job's figure never changes, so it is kept;
        a suspended workspace's holds while it stays suspended, so it is kept for an hour."""
        key = f"gpuh.{self.site.site}"
        cache: dict[str, list[Any]] = self.store.get_setting(key, {}) or {}
        hit = cache.get(job.id)
        now = self.now().timestamp()
        if hit is not None and (len(hit) == 2 or (job.state is State.SUSPENDED and hit[2] > now)):
            return hit[0], hit[1]
        if job.state is State.WAITING and job.started_at is None:
            # not started yet: holds no GPU. A job read from a list may lack its start time
            # although it ran, so ended jobs are always described.
            return 0.0, 0.0
        if job.gpu_hours is None:
            try:
                job = self.adapter.describe(job.id).job
            except (AdapterError, NotSupported):
                return None, None
            if job.gpu_hours is None and job.started_at is None and job.state in ENDED:
                job = job.model_copy(update={"gpu_hours": 0.0})  # described: it never started
        frac, whole = job.gpu_hours, job.extra.get("gpu_hours_whole", job.gpu_hours)
        if job.state in ENDED:
            cache[job.id] = [frac, whole]
            self.store.set_setting(key, cache)
        elif job.state is State.SUSPENDED:
            cache[job.id] = [frac, whole, now + SUSPENDED_CACHE_S]
            self.store.set_setting(key, cache)
        return frac, whole

    def log_tail(self, job: Job, tail: int | None = 200) -> dict[str, Any]:
        """The end of a job's log with known errors explained. The text is untrusted data."""
        from hpcnav.knownerrors import explain
        from hpcnav.site import site_pack

        text = self.adapter.logs(job.id, tail=tail or None)
        try:
            pack = site_pack(self.site.site)
        except Exception:
            pack = None
        return {
            "site": self.site.site,
            "job": job.name,
            "untrusted": True,
            "truncated": text.truncated,
            "text": text.text,
            "known_errors": [
                {"id": m.entry.id, "line": m.line_no, "cause": m.entry.cause, "fix": m.entry.fix}
                for m in explain(text.text, pack)
            ],
        }

    # Allocation, reports and run records

    def project_usage(self) -> dict[str, Any]:
        """The configured projects' GPU quota and what each has in use now (the whole
        project's, where it is shared), read at most every 5 minutes. A failed read keeps the
        last figures and says why; a scheduler that can't say gives no projects."""
        empty: dict[str, Any] = {"projects": [], "read_at": None, "error": None}
        if not self.adapter.capabilities.can_read_quota:
            return empty
        key = f"usage.{self.site.site}"
        cached: dict[str, Any] = self.store.get_setting(key) or empty
        read_at = _time(cached.get("read_at"))
        if read_at is not None and _within(read_at, self.now(), USAGE_CACHE_S):
            return cached
        try:
            projects = [u.model_dump(mode="json") for u in self.adapter.project_usage()]
        except (AdapterError, NotSupported, ConnectError) as exc:
            return {**cached, "error": str(exc)}
        fresh = {"projects": projects, "read_at": _iso(self.now()), "error": None}
        self.store.set_setting(key, fresh)
        return fresh

    def allocation(self) -> dict[str, Any]:
        """GPU-hours used on the researcher's own jobs this period, and the forecast."""
        alloc = self.site.allocation
        now = self.now()
        start = (
            datetime.combine(alloc.period_start, datetime.min.time(), UTC)
            if alloc.period_start
            else now - timedelta(days=28)
        )
        used = whole = 0.0
        unknown = 0
        for v in self.jobs(everything=True):
            t = v.job.started_at or v.job.submitted_at
            if t is None or t < start:
                continue
            frac, w = self.gpu_hours(v.job)
            if frac is None:
                unknown += 1
                continue
            used += frac
            whole += w or frac
        days = max((now - start).total_seconds() / 86400, 1.0)
        rate = used / days
        row: dict[str, Any] = {
            "site": self.site.site,
            "since": start.date().isoformat(),
            "gpu_hours": round(used, 3),
            "gpu_hours_whole": round(whole, 3),
            "per_day": round(rate, 3),
            "allocation": alloc.gpu_hours,
            "left": None,
            "runs_out": None,
            "jobs_without_figure": unknown,
            "scope": "your own jobs",
        }
        if alloc.gpu_hours:
            left = alloc.gpu_hours - used
            row["left"] = round(left, 3)
            if rate > 0 and left > 0:
                row["runs_out"] = (now + timedelta(days=left / rate)).date().isoformat()
        return row

    def gpu_hours_rows(self, since: str | None = None) -> list[dict[str, Any]]:
        """GPU-hours per project and month (``since`` as YYYY-MM), for grant reports."""
        rows: dict[tuple[str, str], list[float]] = {}
        for v in self.jobs(everything=True):
            t = v.job.started_at or v.job.submitted_at
            if t is None:
                continue
            month = f"{t:%Y-%m}"
            if since and month < since:
                continue
            frac, whole = self.gpu_hours(v.job)
            if frac is None:
                continue
            r = rows.setdefault((v.job.project or "", month), [0, 0.0, 0.0])
            r[0] += 1
            r[1] += frac
            r[2] += whole or frac
        return [
            {
                "site": self.site.site,
                "project": p,
                "month": m,
                "jobs": int(n),
                "gpu_hours": round(f, 3),
                "gpu_hours_whole": round(w, 3),
            }
            for (p, m), (n, f, w) in sorted(rows.items())
        ]

    def usage_history(self, since: str | None = None) -> dict[str, Any]:
        """For an allocation application (WP2.6): GPU-hours by month (as a fraction and as
        whole GPUs), jobs run, finished and failed, how busy the GPUs were (the mean of the GPU
        samples recorded, where there are any), and each job's run record."""
        months: dict[str, dict[str, Any]] = {}
        busy: dict[str, list[float]] = {}
        records = []
        for v in self.jobs(everything=True):
            j = v.job
            t = j.started_at or j.submitted_at
            if t is None:
                continue
            month = f"{t:%Y-%m}"
            if since and month < since:
                continue
            m = months.setdefault(
                month,
                {
                    "site": self.site.site,
                    "month": month,
                    "jobs": 0,
                    "finished": 0,
                    "failed": 0,
                    "gpu_hours": 0.0,
                    "gpu_hours_whole": 0.0,
                    "gpu_busy_pct": None,
                    "gpu_samples": 0,
                },
            )
            m["jobs"] += 1
            m["finished"] += j.state is State.FINISHED
            m["failed"] += j.state is State.FAILED
            frac, whole = self.gpu_hours(j)
            m["gpu_hours"] += frac or 0.0
            m["gpu_hours_whole"] += whole or frac or 0.0
            if j.resources.gpu:
                busy.setdefault(month, []).extend(
                    float(p["gpu_util_pct"])
                    for _, p in self.metrics(j)
                    if p.get("gpu_util_pct") is not None
                )
            if v.record:
                r = v.record
                records.append(
                    {
                        "site": self.site.site,
                        "month": month,
                        "job": j.name,
                        "state": j.state.value,
                        "gpu": j.resources.gpu,
                        "gpu_hours": frac,
                        "command": r.get("command"),
                        "image_digest": r.get("image_digest"),
                        "git_commit": r.get("git_commit"),
                        "git_dirty": r.get("git_dirty"),
                    }
                )
        for month, m in months.items():
            m["gpu_hours"] = round(m["gpu_hours"], 3)
            m["gpu_hours_whole"] = round(m["gpu_hours_whole"], 3)
            samples = busy.get(month) or []
            m["gpu_samples"] = len(samples)
            m["gpu_busy_pct"] = round(statistics.fmean(samples), 1) if samples else None
        rows = [months[k] for k in sorted(months)]
        return {"months": rows, "records": records}

    def methods(self, v: JobView) -> dict[str, Any]:
        """What ran, from the run record, as a draft methods paragraph; gaps are marked."""
        j, r = v.job, v.record or {}
        version = None
        with contextlib.suppress(Exception):
            version = self.adapter.version()
        names = {g.name.lower(): g.name for g in self.site.gpu_types}
        gpu_type = names.get((j.resources.gpu_type or "").lower(), j.resources.gpu_type)
        gpu_type = gpu_type or (self.site.gpu_types[0].name if self.site.gpu_types else None)
        hours = (
            ((j.ended_at or self.now()) - j.started_at).total_seconds() / 3600
            if j.started_at
            else None
        )
        # Without a run record (an image without hpcnav-job keeps none), the job spec it was
        # submitted with still says what ran and in which image
        sub = None
        for key in dict.fromkeys((j.id, j.name)):
            sub = sub or self.store.submission(self.site.site, key)
        spec = ((sub or {}).get("spec") or {}).get("spec") or {}
        cmd = r.get("command") or spec.get("command")
        cmd_text = " ".join(cmd) if isinstance(cmd, list) else cmd
        ext = (spec.get("extensions") or {}).get(self.site.scheduler.type) or {}
        image = r.get("image_digest") or j.extra.get("image") or ext.get("image")
        parts = [f"Computations ran on {self.site.display_name}"]
        parts[0] += f" ({gpu_type} GPUs)" if gpu_type and j.resources.gpu else ""
        parts[0] += f", scheduled by {self.site.scheduler.type} {version}" if version else ""
        if gpu := j.resources.gpu:
            amount = f"{gpu:g} of a GPU" if gpu < 1 else f"{gpu:g} GPU{'s' if gpu != 1 else ''}"
            parts.append(
                f"The job used {amount}"
                + (
                    f" for {hours:.1f} h ({j.gpu_hours:.2f} GPU-hours)"
                    if hours and j.gpu_hours is not None
                    else ""
                )
            )
        if cmd_text and ("\n" in cmd_text or len(cmd_text) > COMMAND_IN_TEXT):
            parts.append("It ran [command: summarise it; the full command is in its job spec]")
        else:
            parts.append(f"It ran `{cmd_text}`" if cmd_text else "It ran [command: fill in]")
        parts.append(
            f"in the container image {image}"
            if image
            else "in [container image and version: fill in]"
        )
        if r.get("git_commit"):
            parts.append(
                f"from code at commit {r['git_commit'][:12]}"
                + (" with uncommitted changes" if r.get("git_dirty") else "")
            )
        else:
            parts.append("from [code version: fill in]")
        if r.get("packages_sha256"):
            parts.append(
                "with the Python packages listed in the run record "
                f"(SHA-256 {r['packages_sha256'][:12]})"
            )
        paragraph = (
            parts[0]
            + ". "
            + " ".join(parts[1:2])
            + (". " if j.resources.gpu else "")
            + " ".join(parts[2:])
            + "."
        )
        return {
            "site": self.site.site,
            "job": j.name,
            "record": r or None,
            "paragraph": paragraph,
            "record_path": r.get("record_path"),
            "from_spec": bool(spec) and not r,
            "complete": "[" not in paragraph,
        }

    # The home view: what needs attention, this week, typical waits

    def attention(self, views: Iterable[JobView], *, advice: bool = True) -> list[dict[str, Any]]:
        """Problems worth a look, ranked by the GPU-hours at stake (all of them; show five)."""
        now = self.now()
        items: list[dict[str, Any]] = []

        def add(
            v: JobView, kind: str, title: str, at_stake: float | None, step: str | None
        ) -> None:
            items.append(
                {
                    "kind": kind,
                    "site": v.job.site,
                    "job_id": v.job.id,
                    "name": v.job.name,
                    "title": title,
                    "next_step": step,
                    "gpu_hours_at_stake": round(at_stake or 0.0, 3),
                }
            )

        for v in views:
            j = v.job
            gpu = j.resources.gpu or 0.0
            held = gpu * _hours(j.started_at or j.submitted_at, now)
            so_far = j.gpu_hours if j.gpu_hours is not None else held
            if j.state is State.STUCK_STARTING:
                add(v, "stuck_starting", v.plain, so_far, v.next_step)
            elif j.state is State.RESTARTING:
                add(v, "crash_loop", v.plain, so_far, v.next_step)
            elif j.state is State.FAILED and _within(j.ended_at, now, RECENT_S):
                add(v, "failed", v.plain, j.gpu_hours, v.next_step)
            if v.guard and _within(_time(v.guard.get("time")), now, RECENT_S):
                said = guard_plain(v.guard)
                add(
                    v,
                    "guard",
                    said[:1].upper() + said[1:],
                    j.gpu_hours,
                    GUARD_NEXT_STEP.get(
                        str(v.guard.get("guard")), "Read the log before starting it again"
                    ),
                )
            verdict = v.verdict or {}
            name = verdict.get("verdict")
            if advice and j.state is State.RUNNING and name not in (None, "working_well"):
                idle_ws = j.kind == "workspace" and name == "idle"
                add(
                    v,
                    "idle_workspace" if idle_ws else "low_efficiency",
                    str(verdict.get("plain") or name),
                    so_far,
                    verdict.get("suggestion"),
                )
            ckpt = _time((v.checkpoint or {}).get("time"))
            if (
                j.state is State.RUNNING
                and gpu
                and ckpt
                and not _within(ckpt, now, STALE_CHECKPOINT_S)
            ):
                add(
                    v,
                    "stale_checkpoint",
                    f"No checkpoint for {_hours(ckpt, now):.0f} h",
                    gpu * _hours(ckpt, now),
                    "Check that it still saves; a restart now would lose that work",
                )
        return sorted(items, key=lambda i: -i["gpu_hours_at_stake"])

    def week(self, views: Iterable[JobView]) -> dict[str, Any]:
        """This week's numbers: jobs started, finished, failed and their GPU-hours."""
        now = self.now()
        since = now - timedelta(days=7)
        jobs = [v.job for v in views if (v.job.submitted_at or v.job.started_at or now) >= since]
        used = whole = 0.0
        for j in jobs:
            frac, w = self.gpu_hours(j)
            used += frac or 0.0
            whole += w or frac or 0.0
        return {
            "site": self.site.site,
            "since": since.date().isoformat(),
            "jobs": len(jobs),
            "finished": sum(j.state is State.FINISHED for j in jobs),
            "failed": sum(j.state is State.FAILED for j in jobs),
            "gpu_hours": round(used, 3),
            "gpu_hours_whole": round(whole, 3),
        }

    def typical_wait(self, views: Iterable[JobView]) -> dict[str, Any]:
        """How long the researcher's own jobs waited to start lately (no cluster telemetry)."""
        since = self.now() - timedelta(days=WAIT_DAYS)
        waits = [
            (v.job.started_at - v.job.submitted_at).total_seconds()
            for v in views
            if v.job.started_at and v.job.submitted_at and v.job.submitted_at >= since
        ]
        waits = [w for w in waits if w >= 0]
        if len(waits) < 3:
            return {
                "jobs": len(waits),
                "median_s": None,
                "text": f"Not enough of your jobs started in the last {WAIT_DAYS} days to say",
            }
        median = statistics.median(waits)
        return {
            "jobs": len(waits),
            "median_s": round(median),
            "text": f"Your jobs waited about {_span(median)} to start "
            f"(median of {len(waits)} in the last {WAIT_DAYS} days)",
        }

    # One job's history

    def job_events(self, job: Job, kinds: Iterable[str] | None = None) -> list[Event]:
        """Events about one job, by its name (in-job events) or its id (adapter events)."""
        want = set(kinds) if kinds is not None else None
        one = next(iter(want)) if want and len(want) == 1 else None
        seen: dict[str, Event] = {}
        for e in [
            *self.store.events(site=self.site.site, kind=one, subject_name=job.name),
            *self.store.events(site=self.site.site, kind=one, subject_id=job.id),
        ]:
            if want is None or e.kind in want:
                seen[e.id] = e
        return sorted(seen.values(), key=lambda e: (e.time, e.id))

    def timeline(self, job: Job, *, advice: bool = True) -> list[dict[str, Any]]:
        """The life of a job: submitted, waiting, running, checkpoints, restarts, end."""
        out = [
            {"time": _iso(t), "kind": kind, "text": text, "severity": "info"}
            for t, kind, text in (
                (job.submitted_at, "submitted", "Submitted"),
                (job.started_at, "started", "Started"),
                (job.ended_at, "ended", job.plain() if job.state in ENDED else "Ended"),
            )
            if t is not None
        ]
        for e in self.job_events(job, TIMELINE_KINDS):
            if e.kind == "job.verdict" and not advice:
                continue
            if e.kind == "job.state" and _covered(job, e.payload):
                continue
            out.append(
                {
                    "time": _iso(e.time),
                    "kind": e.kind,
                    "text": describe_event(e.kind, e.payload, None),
                    "severity": e.severity,
                }
            )
        kept: list[dict[str, Any]] = []
        for entry in sorted(out, key=lambda x: str(x["time"])):
            if not kept or entry["text"] != kept[-1]["text"]:  # the same news from two sources
                kept.append(entry)
        return kept

    def safe_for_maintenance(self, v: JobView) -> dict[str, Any]:
        """Whether the next maintenance would cost this job its work."""
        now = self.now()
        upcoming = [
            n
            for n in self.notices()
            if n.get("type") == "maintenance" and (_time(n.get("starts")) or now) > now
        ]
        nxt = upcoming[0] if upcoming else None
        if nxt is None:
            return {"notice": None, "safe": None, "text": "No maintenance announced"}
        if v.job.state in ENDED:
            return {"notice": nxt, "safe": None, "text": "The job has ended"}
        if v.checkpoint:
            return {
                "notice": nxt,
                "safe": True,
                "text": "It saves checkpoints (last "
                f"{_span(_hours(_time(v.checkpoint.get('time')), now) * 3600)} ago), so it can "
                "resume from the latest after the maintenance",
            }
        return {
            "notice": nxt,
            "safe": False,
            "text": "No checkpoint recorded: if it is still running then, it starts again "
            "from the beginning",
        }

    # Notices and changes

    def notices(self) -> list[dict[str, Any]]:
        out = [n.model_dump() | {"source": "site config"} for n in self.site.maintenance.notices]
        for e in self.store.events(site=self.site.site, kind="site.notice"):
            out.append({**e.payload, "source": e.source})
        return sorted(out, key=lambda n: str(n.get("starts") or ""))

    def changes(self, since: datetime, *, advice: bool = True) -> list[Event]:
        out = []
        for e in self.store.events(site=self.site.site, since=since):
            if e.kind not in CHANGE_KINDS:
                continue
            if is_own_check(e.subject.name if e.subject else None):
                continue  # seen before such jobs were left out of the lists
            if e.kind == "job.state" and e.payload.get("from") is None:
                continue  # first sight of a job, not a change
            if e.kind == "job.verdict" and (
                not advice or e.payload.get("verdict") == "working_well"
            ):
                continue
            if e.kind == "check.result" and e.payload.get("status") == "pass":
                continue
            out.append(e)
        return out


def _newer(a: Any, b: Any) -> bool:
    """For two event payloads with times, whether ``a`` is the later one."""
    return (
        isinstance(a, dict)
        and isinstance(b, dict)
        and str(a.get("time", "")) > str(b.get("time", ""))
    )


def _iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


def _covered(job: Job, p: dict[str, Any]) -> bool:
    """A state change the scheduler's own start and end times already show (seen later)."""
    to = p.get("to")
    if to == State.RUNNING and job.started_at is not None:
        return p.get("from") in (None, State.WAITING, State.STARTING, State.STUCK_STARTING)
    return to in ENDED and job.ended_at is not None


def _ts(t: datetime | None) -> float:
    return t.timestamp() if t else 0.0


def _time(t: Any) -> datetime | None:
    if isinstance(t, datetime):
        return t
    if not t:
        return None
    try:
        d = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _hours(t: datetime | None, now: datetime) -> float:
    return max((now - t).total_seconds() / 3600, 0.0) if t else 0.0


def _within(t: datetime | None, now: datetime, seconds: float) -> bool:
    return t is not None and (now - t).total_seconds() <= seconds


def _span(s: float) -> str:
    if s < 90:
        return f"{s:.0f} s"
    if s < 5400:
        return f"{s / 60:.0f} min"
    if s < 172800:
        return f"{s / 3600:.0f} h"
    return f"{s / 86400:.0f} days"


def agent_activity(
    store: Store,
    sites: Iterable[str],
    *,
    since: datetime,
    agent: str | None = None,
    session: str | None = None,
) -> list[dict[str, Any]]:
    """Every recorded command (``agent.action``), newest first: what, why, by which agent app
    and session, the GPU-hour estimate and the result. ``agent`` ``"-"`` means typed by a
    person."""
    names = set(sites)
    out = []
    for e in store.events(kind="agent.action", since=since):
        p = e.payload
        if e.site not in names:
            continue
        if agent is not None and (p.get("agent") or "-") != agent:
            continue
        if session is not None and p.get("session") != session:
            continue
        result = p.get("result")
        if isinstance(result, dict):
            status = str(result.get("status") or "done")
            detail = result.get("error") or result.get("job_id") or result.get("request_id")
        else:
            status, detail = str(result or "ok"), None
        out.append(
            {
                "time": e.to_dict()["time"],
                "site": e.site,
                "command": str(p.get("command")),
                "args": list(p.get("args") or []),
                "reason": p.get("reason"),
                "agent": p.get("agent"),
                "session": p.get("session"),
                "estimate_gpu_h": p.get("estimate_gpu_h"),
                "status": status,
                "detail": None if detail is None else str(detail),
                "job": e.subject.name if e.subject else None,
            }
        )
    return out[::-1]


FEED_KINDS = (
    "agent.action",
    "agent.approval",
    "job.state",
    "job.restart",
    "checkpoint.saved",
    "job.verdict",
    "job.guard",
    "job.exit",
    "alert.sent",
    "transfer.done",
)
FEED_LIMIT = 300
_RESULT_WORDS = {
    "submitted": "submitted",
    "waiting": "waited for your approval",
    "refused": "refused",
    "failed": "failed",
    "warnings": "done, with warnings",
    "approved": "approved",
    "declined": "declined",
    "planned": "planned, nothing sent",
    "match": "the copy matches",
    "mismatch": "the copy doesn't match",
}


def activity_feed(
    store: Store,
    sites: Iterable[str],
    *,
    since: datetime,
    agent: str | None = None,
    job: str | None = None,
    advice: bool = True,
    limit: int = FEED_LIMIT,
) -> dict[str, Any]:
    """One feed of what the agents did and what the cluster answered, newest first: commands
    with their reasons and costs, approvals, job events (starts, restarts, checkpoints, verdicts,
    guards), alerts and transfer checks. ``agent`` keeps one agent app's commands, its
    approval requests and what happened to the jobs it started (``-``: not an agent's);
    ``job`` keeps one job's entries. Also returns the agents and jobs seen, for the filters."""
    names = set(sites)
    started: dict[tuple[str, str], str] = {}
    for sub in store.submissions():
        if sub["agent"]:
            started[(sub["site"], sub["job_id"])] = sub["agent"]
            started[(sub["site"], sub["name"])] = sub["agent"]
    requests = {r["id"]: r for r in store.approvals()}
    events = [e for e in store.events(since=since, kinds=FEED_KINDS) if e.site in names]
    # an alert names its job by id: the job events say which name that is
    for e in events:
        if e.subject and e.subject.type == "workload" and e.subject.id and e.subject.name:
            started.setdefault((e.site, f"name:{e.subject.id}"), e.subject.name)
            started.setdefault((e.site, f"id:{e.subject.name}"), e.subject.id)
    entries: list[dict[str, Any]] = []
    for e in events:
        entry = _feed_entry(e, requests, started, advice)
        if entry is not None:
            entries.append(entry)
    agents = sorted({x["agent"] for x in entries if x["agent"]})
    jobs = sorted({x["job"] for x in entries if x["job"]})
    if agent is not None:
        entries = [x for x in entries if (x["agent"] or "-") == agent]
    if job is not None:
        entries = [x for x in entries if job in (x["job"], x["job_id"])]
    return {"entries": entries[::-1][:limit], "agents": agents, "jobs": jobs}


def _feed_entry(
    e: Event,
    requests: dict[int, dict[str, Any]],
    started: dict[tuple[str, str], str],
    advice: bool,
) -> dict[str, Any] | None:
    p = e.payload
    workload = e.subject is not None and e.subject.type == "workload"
    name = e.subject.name if workload and e.subject else None
    job_id = e.subject.id if workload and e.subject else None
    if name and not job_id:  # written from inside the job, which knows only its name
        job_id = started.get((e.site, f"id:{name}"))
    if is_own_check(name):
        return None
    base: dict[str, Any] = {
        "id": e.id,
        "time": e.to_dict()["time"],
        "site": e.site,
        "job": name,
        "job_id": job_id,
        "reason": None,
        "cost_gpu_h": None,
        "link": None,
    }
    if job_id or name:
        base["link"] = _job_link(e.site, str(job_id or name))
    started_by = started.get((e.site, job_id or "")) or started.get((e.site, name or ""))
    if e.kind == "agent.action":
        result = p.get("result")
        status = str(result.get("status")) if isinstance(result, dict) else str(result or "ok")
        if p.get("command") in ("hpcnav approve", "hpcnav decline") and status in (
            "approved",
            "declined",
        ):
            return None  # the approval's own entry says it, with what was approved
        if status == "waiting":
            return None  # the request's entry says it, with the summary, reason and cost
        error = result.get("error") if isinstance(result, dict) else None
        positional = [a for a in p.get("args") or [] if not str(a).startswith("--")]
        text = f"Ran {' '.join([str(p.get('command')), *positional])}"
        if status not in ("ok", "done") and status in _RESULT_WORDS:
            text += f": {_RESULT_WORDS[status]}"
        if error:
            text += f" ({error})"
        tone = {"refused": "warn", "failed": "bad", "waiting": "warn", "mismatch": "bad"}.get(
            status, "good" if status in ("submitted", "approved", "match") else "info"
        )
        return base | {
            "kind": "command",
            "who": p.get("agent") or "you",
            "agent": p.get("agent"),
            "text": text,
            "reason": p.get("reason"),
            "cost_gpu_h": p.get("estimate_gpu_h"),
            "tone": tone,
        }
    if e.kind == "agent.approval":
        rid = str(p.get("request_id"))
        req = requests.get(int(rid)) if rid.isdigit() else None
        asker = req["agent"] if req else None
        state, summary = p.get("state"), p.get("summary") or ""
        how = (
            " with your fingerprint or password"
            if p.get("via") in ("system-dialog", "dashboard")
            else ""
        )
        text, who, tone = {
            "requested": (
                f"Asked for your approval (request {rid}): {summary}",
                asker or "you",
                "warn",
            ),
            "approved": (f"Approved request {rid}{how}: {summary}", "you", "good"),
            "declined": (f"Declined request {rid}: {summary}", "you", "info"),
            "expired": (f"Request {rid} expired after a day without an answer", "hpcnav", "info"),
        }.get(str(state), (f"Request {rid}: {state}", "hpcnav", "info"))
        entry = base | {"kind": "approval", "who": who, "agent": asker, "text": text, "tone": tone}
        if state == "requested" and req:
            entry |= {"reason": req.get("reason"), "cost_gpu_h": req.get("gpu_hours")}
        return entry
    if e.kind == "alert.sent":
        if p.get("channel") != "in-app":
            return None
        if p.get("rule") == "approval_waiting":
            return None  # the request's own entry is in the feed
        subject = str(p.get("subject") or "")
        level = p.get("severity") or ("warn" if e.severity == "warning" else "info")
        job_name = started.get((e.site, f"name:{subject}"))
        title = str(p.get("title") or p.get("rule"))
        for prefix in (f"{job_name}: ", f"{job_name} ") if job_name else ():
            if title.startswith(prefix):
                title = title[len(prefix) :]  # the feed shows the job's name itself
                break
        return base | {
            "kind": "alert",
            "who": "hpcnav",
            "agent": started.get((e.site, subject)),
            "job": job_name,
            "job_id": subject or None,
            "text": title[:1].upper() + title[1:],
            "tone": level if level in ("info", "warn", "bad") else "warn",
            "link": p.get("link"),
        }
    if e.kind == "transfer.done":
        ok = p.get("checksum") != "mismatch" and e.severity == "info"
        return base | {
            "kind": "data",
            "who": "hpcnav",
            "agent": None,
            "text": f"Transfer {p.get('transfer_id')}: "
            + ("the copy checked out" if ok else "the copy doesn't match its source"),
            "tone": "good" if ok else "bad",
            "link": "/data",
        }
    # the cluster's side: what happened to a job
    if e.kind == "job.state" and p.get("from") is None:
        return None  # first sight of a job, not a change
    if e.kind == "job.verdict" and (not advice or p.get("verdict") == "working_well"):
        return None
    tone = "info"
    if e.kind == "job.state":
        tone = {
            "failed": "bad",
            "finished": "good",
            "stuck_starting": "bad",
            "restarting": "warn",
        }.get(str(p.get("to")), "info")
    elif e.kind in ("job.restart", "job.verdict"):
        tone = "warn"
    elif e.kind == "job.guard":
        tone = "bad"
    elif e.kind == "checkpoint.saved":
        tone = "good"
    elif e.kind == "job.exit":
        tone = "info" if not p.get("exit_code") else "bad"
    text = describe_event(e.kind, p, None)
    return base | {
        "kind": "job",
        "who": "cluster",
        "agent": started_by,
        "text": text[:1].upper() + text[1:],
        "tone": tone,
    }


def _job_link(site: str, job: str) -> str:
    from urllib.parse import quote

    return f"/jobs/{quote(site, safe='')}/{quote(job, safe='')}"


def usage_line(u: dict[str, Any]) -> str:
    """One project's GPUs in use, e.g. "Project lab: 2.5 of 8 GPUs in use now (everyone's)"."""
    used, quota = u.get("gpu_in_use"), u.get("gpu_quota")
    figure = (
        f"{used:g} of {quota:g} GPUs"
        if used is not None and quota is not None
        else f"{used:g} GPUs"
        if used is not None
        else f"a quota of {quota:g} GPUs"
        if quota is not None
        else "no GPU figures"
    )
    whose = " (everyone's in the project, not only yours)" if u.get("shared") else ""
    return f"Project {u['project']}: {figure}{' in use now' if used is not None else ''}{whose}"


def describe_event(kind: str, p: dict[str, Any], name: str | None) -> str:
    """One event as a plain sentence, prefixed with the job's name when given."""
    who = f"{name}: " if name else ""
    if kind == "job.state":
        return f"{who}{p.get('plain') or p.get('to')}"
    if kind == "job.guard":
        return f"{who}{guard_plain(p)}"
    if kind == "job.verdict":
        return f"{who}{p.get('plain') or p.get('verdict')}"
    if kind == "job.restart":
        return f"{who}restarted (start {p.get('count')})"
    if kind == "job.waiting":
        return f"{who}{p.get('plain')}"
    if kind == "job.exit":
        sig = f", signal {p['signal']}" if p.get("signal") else ""
        return f"{who}exited with code {p.get('exit_code')}{sig}"
    if kind == "job.record":
        return f"{who}run record kept"
    if kind == "checkpoint.saved":
        ok = ", verified" if p.get("verified") else ""
        return f"{who}checkpoint saved: {p.get('path')}{ok}"
    if kind == "site.notice":
        return f"notice: {p.get('text')}"
    if kind == "check.result":
        return f"check {p.get('check')}: {p.get('status')}, {p.get('message')}"
    if kind == "transfer.done":
        return f"transfer {p.get('transfer_id')} done, checksum {p.get('checksum')}"
    return f"{who}{kind}"


USAGE_COLUMNS = (
    "site",
    "month",
    "jobs",
    "finished",
    "failed",
    "gpu_hours",
    "gpu_hours_whole",
    "gpu_busy_pct",
    "gpu_samples",
)


def usage_summary(months: list[dict[str, Any]], records: list[dict[str, Any]]) -> str:
    """A short paragraph for an allocation application, from ``usage_history``."""
    if not months:
        return "No jobs in the period."
    hours = sum(m["gpu_hours"] for m in months)
    whole = sum(m["gpu_hours_whole"] for m in months)
    jobs = sum(m["jobs"] for m in months)
    done = sum(m["finished"] for m in months)
    failed = sum(m["failed"] for m in months)
    sampled = [m for m in months if m["gpu_busy_pct"] is not None]
    span = (
        months[0]["month"] if len(months) == 1 else f"{months[0]['month']} to {months[-1]['month']}"
    )
    text = (
        f"From {span}: {jobs} jobs ({done} finished, {failed} failed), "
        f"{hours:.1f} GPU-hours as allocated"
        + (f" ({whole:.1f} counting each GPU fraction as a whole GPU)" if whole > hours else "")
        + "."
    )
    if sampled:
        n = sum(m["gpu_samples"] for m in sampled)
        mean = sum(m["gpu_busy_pct"] * m["gpu_samples"] for m in sampled) / n
        text += f" The GPUs were {mean:.0f} % busy on average ({n} samples)."
    if records:
        text += f" {len(records)} jobs have a run record (command, image, code version)."
    return text
