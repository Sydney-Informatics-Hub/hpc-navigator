"""Acting on the cluster (WP2.1, §5A.7). Every rule lives here: the ``hpcnav`` commands, the
dashboard and any later wrapper only call these functions, so they all get the same rules.

The rules, in the order they apply:

- **Every action says why** (``reason``) and is recorded as an ``agent.action`` event: the
  command, its arguments with anything that looks secret removed, the reason, the agent app
  (none when a person typed it), the GPU-hour estimate and the result, refusals included.
- **Submitting** checks the neutral spec and the adapter's block of it, gives the job a unique
  name (``<name>-<MMDD>-<HHMM>-<4 hex>``) and runs its command under ``hpcnav-run``: the time
  cap at 1.5 x ``expected_hours``, the idle guard when the spec sets ``idle_minutes`` and the
  job has a GPU, output to a log on shared storage, events to the site's events folder.
  Thread limits follow the CPU cores asked for. The adapter then checks the
  result without submitting (a dry run), so a request never waits for approval only to be
  refused later.
- **Approval.** An action waits when it asks for more GPUs or GPU-hours than the site allows
  without approval (``approvals``: by default more than 1 GPU or 8 GPU-hours), or when agents
  go over the rate limits (10 submissions an hour, 3 GPU jobs at once). Stopping or suspending
  a job waits unless the same agent app, or the person, submitted it through HPC Navigator.
  Moving a time cap counts the extra GPU-hours. A waiting action is stored as a request with a
  plain summary and expires after 24 hours; approving it does what was stored, never anything
  new, and only after the researcher's answer in a system dialog (``hpcnav.approval``).
- **Nothing here deletes** a job or data, or runs free-form shell for an agent. Stopping uses
  the scheduler's gentlest way (where it can, suspend, which keeps the workload).

What this cannot stop, said plainly: an agent with a shell runs as the researcher, and can go
around HPC Navigator with raw scheduler commands. This makes the safe path the easy one, and
records what happens on it.
"""

from __future__ import annotations

import contextlib
import getpass
import os
import re
import secrets
import shlex
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

from hpcnav.adapters.base import AdapterError, NotSupported, SchedulerAdapter
from hpcnav.agents import AgentInfo
from hpcnav.events import format_time, new
from hpcnav.jobs import Job
from hpcnav.jobspec import (
    CheckedSpec,
    JobSpec,
    SpecRefused,
    check_spec,
    expand,
    load_spec,
    parse_spec,
    unexpanded,
)
from hpcnav.queries import JobView, SiteView
from hpcnav.redact import redact
from hpcnav.resources import templates_dir
from hpcnav.site.config import Approvals, SiteConfig
from hpcnav.states import ENDED, State
from hpcnav.store import Store
from hpcnav.verdicts import watch
from hpcnav.yamlio import YAMLError, load_yaml

REQUEST_TTL = timedelta(hours=24)
CAP_FACTOR = 1.5
"""``hpcnav-run``'s time cap is this times ``expected_hours`` (``hpcnav_job.guards``)."""
STARTUP_S = 360
"""A GPU is held before the command starts: an image pull on a cold node took about 6 minutes
(onboarding guide §5); 18 s with a cached image (2026-10-26)."""
CHECK_S = 60
"""How often ``hpcnav-run`` looks at the time cap (``HPCNAV_RUN_CHECK_S`` in the job's env)."""
STOP_GRACE_S = 120
"""After TERM, ``hpcnav-run`` waits this long for the program to save before KILL."""
NAME_MAX = 63
"""Scheduler names that are also Kubernetes names stay within 63 characters."""
MAX_EXTEND_HOURS = 168.0
THREAD_VARS = ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS")
RECENT_SUBMIT = timedelta(hours=1)
"""A submitted job not listed yet counts as running for this long."""


class ActionRefused(Exception):
    """The action was not done. The message says why in one sentence; ``fix`` says what to do."""

    def __init__(self, message: str, *, fix: str | None = None) -> None:
        super().__init__(message)
        self.fix = fix


@dataclass
class Outcome:
    """What an action did, or why it waits."""

    action: str
    status: Literal["done", "waiting"]
    summary: str
    site: str
    job: str | None = None
    job_id: str | None = None
    gpus: float = 0
    gpu_hours: float = 0
    request_id: int | None = None
    why: list[str] = field(default_factory=list)
    """Why it waits for approval."""
    approve: str | None = None
    """The exact ``hpcnav approve`` command, to run only after the researcher says yes."""
    decline: str | None = None
    expires_at: str | None = None
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def waiting(self) -> bool:
        return self.status == "waiting"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Context:
    """One site, the store, and who is acting."""

    site: SiteConfig
    store: Store
    open_adapter: Callable[[SiteConfig], SchedulerAdapter]
    actor: AgentInfo
    source: str = "cli"
    """The event ``source``: ``cli`` for commands, ``ui`` for the dashboard."""
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    @cached_property
    def view(self) -> SiteView:
        return SiteView(self.site, self.store, self.open_adapter, self.now)

    @property
    def adapter(self) -> SchedulerAdapter:
        return self.view.adapter

    @property
    def limits(self) -> Approvals:
        return self.site.approvals

    def who(self) -> str:
        return self.actor.app or "you (typed in a terminal)"


# Numbers, as the summaries say them and as `hpcnav approve` must repeat them


def gpu_words(gpus: float) -> str:
    if gpus <= 0:
        return "no GPU"
    if gpus < 1:
        return f"{gpus:g} of a GPU"
    return f"{gpus:g} GPU" + ("" if gpus == 1 else "s")


def duration_text(h: float) -> str:
    """Hours as people read them: "4.5 min" under an hour, "6 h" from one hour."""
    if h < 1:
        return f"{round(h * 60, 1):g} min"
    return f"{round(h, 2):g} h"


def held_at_most(launch: JobSpec) -> float:
    """The longest a job can hold its GPUs, in hours: the time cap, plus start-up before the
    command runs, the time cap's check interval and the grace after TERM."""
    try:
        check = float(launch.env.get("HPCNAV_RUN_CHECK_S", CHECK_S))
    except ValueError:
        check = CHECK_S
    return launch.expected_hours * CAP_FACTOR + (STARTUP_S + max(check, 0) + STOP_GRACE_S) / 3600


def round_hours(h: float) -> float:
    return round(h, 1) if h >= 1 else round(h, 2)


def hours_text(h: float) -> str:
    r = round_hours(h)
    return f"{r:g}"


def same_numbers(request: dict[str, Any], gpus: float, gpu_hours: float) -> bool:
    return abs(float(request["gpus"]) - gpus) < 1e-9 and round_hours(
        float(request["gpu_hours"])
    ) == round_hours(gpu_hours)


# The rules, as plain functions


def needs_approval(gpus: float, gpu_hours: float, limits: Approvals) -> list[str]:
    """Why this many GPUs and GPU-hours need the researcher's approval (empty: they don't)."""
    why = []
    if gpus > limits.max_gpus:
        why.append(
            f"it asks for {gpu_words(gpus)}; more than {gpu_words(limits.max_gpus)} needs approval"
        )
    if gpu_hours > limits.max_gpu_hours:
        why.append(
            f"it is about {hours_text(gpu_hours)} GPU-hours; more than "
            f"{limits.max_gpu_hours:g} needs approval"
        )
    return why


def agent_limits(ctx: Context, gpus: float) -> list[str]:
    """Rate limits for agents (a person typing is not limited): submissions in the last hour,
    and GPU jobs started by agents that are still running or waiting."""
    if ctx.actor.app is None:
        return []
    lim, now = ctx.limits, ctx.now()
    site = ctx.site.site
    recent = [
        s
        for s in ctx.store.submissions(site=site, since=format_time(now - timedelta(hours=1)))
        if s["agent"]
    ]
    why = []
    if len(recent) >= lim.max_agent_submissions_per_hour:
        why.append(
            f"agents have submitted {len(recent)} jobs here in the last hour; more than "
            f"{lim.max_agent_submissions_per_hour} an hour needs approval"
        )
    if gpus > 0:
        since = format_time(now - timedelta(days=30))
        candidates = [
            s for s in ctx.store.submissions(site=site, since=since) if s["agent"] and s["gpus"] > 0
        ]
        if candidates:
            listed = {}
            ctx.view.forget()
            for j in ctx.view.refresh():
                listed[j.id] = j
                listed.setdefault(j.name, j)
            active = 0
            for s in candidates:
                job = listed.get(s["job_id"]) or listed.get(s["name"])
                if job is not None:
                    active += job.state not in ENDED
                else:
                    active += _time(s["created_at"]) > now - RECENT_SUBMIT
            if active >= lim.max_agent_gpu_jobs:
                why.append(
                    f"agents already have {active} GPU jobs running or waiting here; more than "
                    f"{lim.max_agent_gpu_jobs} at once needs approval"
                )
    return why


def unique_name(prefix: str, now: datetime) -> str:
    """``<prefix>-<MMDD>-<HHMM>-<4 hex>`` in UTC: unique, and still readable as the prefix."""
    name = f"{prefix}-{now.astimezone(UTC):%m%d-%H%M}-{secrets.token_hex(2)}"
    if len(name) > NAME_MAX:
        raise ActionRefused(f"the name {prefix!r} is too long", fix="use at most 40 characters")
    return name


def thread_env(cpu: float | None) -> dict[str, str]:
    """Thread limits set to the cores asked for, so libraries don't start one thread per core
    of the whole node."""
    if not cpu:
        return {}
    n = str(max(1, int(cpu)))
    return dict.fromkeys(THREAD_VARS, n)


def launch_spec(ctx: Context, checked: CheckedSpec) -> tuple[JobSpec, list[str]]:
    """The spec as it will be submitted: named, wrapped in ``hpcnav-run``, with its
    environment. Returns it with warnings about what won't be recorded."""
    spec = checked.spec
    site, st = ctx.site, ctx.site.storage
    name = unique_name(spec.name, ctx.now())
    known = st.env()
    warnings = []
    ours = {"HPCNAV_SITE": site.site, "HPCNAV_WORKLOAD": name}
    events_dir = expand(st.events_dir, known)
    missing = unexpanded(events_dir)
    if missing:
        warnings.append(
            "its progress, checkpoints and guards won't reach HPC Navigator, and the crash-loop "
            f"guard is off: the site config's storage.events_dir uses ${missing[0]}, which isn't "
            "filled in (set storage.workdir and storage.mount)"
        )
    else:
        ours["HPCNAV_EVENTS_DIR"] = events_dir
    command = list(spec.command)
    if command[0] != "hpcnav-run":
        run = ["hpcnav-run", "--expected-hours", f"{spec.expected_hours:g}"]
        if spec.idle_minutes and checked.gpu:
            run += ["--idle-minutes", f"{spec.idle_minutes:g}"]
            if checked.gpu != int(checked.gpu):
                run += ["--shared-gpu"]  # a fraction's busy figure is the whole GPU's
        workdir = expand(st.workdir, known) if st.workdir else None
        if workdir and not unexpanded(workdir):
            run += ["--log", f"{workdir}/logs/hpcnav/{name}.log"]
        else:
            warnings.append(
                "its output stays only with the scheduler: set storage.workdir in the site "
                "config to keep a log on shared storage"
            )
        command = [*run, "--", *command]
    elif spec.idle_minutes and "--idle-minutes" not in command:
        warnings.append(
            "idle_minutes is ignored: the command already runs hpcnav-run, so give it "
            "--idle-minutes there"
        )
    if spec.idle_minutes and not checked.gpu:
        warnings.append("idle_minutes is ignored: the job has no GPU to watch")
    env = {}
    for key, value in spec.env.items():
        env[key] = expand(value, known)
        if unexpanded(env[key]):
            warnings.append(
                f"env {key} uses ${unexpanded(env[key])[0]}, which the scheduler won't fill in "
                "(only the site's storage folders are filled in here)"
            )
    env = {**thread_env(spec.cpu), **env, **ours}
    launch = spec.model_copy(update={"name": name, "command": command, "env": env})
    return launch, warnings


# Recording


@dataclass
class _Record:
    estimate: float | None = None
    result: dict[str, Any] = field(default_factory=dict)
    subject: dict[str, Any] | None = None


@contextmanager
def _recorded(
    ctx: Context, command: str, reason: str | None, args: Sequence[str]
) -> Iterator[_Record]:
    rec = _Record()
    try:
        yield rec
    except ActionRefused as exc:
        _write(ctx, command, reason, args, rec, {"status": "refused", "error": str(exc)})
        raise
    except Exception as exc:
        _write(ctx, command, reason, args, rec, {"status": "failed", "error": str(exc)})
        raise
    _write(ctx, command, reason, args, rec, rec.result)


def _write(
    ctx: Context,
    command: str,
    reason: str | None,
    args: Sequence[str],
    rec: _Record,
    result: dict[str, Any],
) -> None:
    ctx.store.add(
        new(
            "agent.action",
            site=ctx.site.site,
            source=ctx.source,
            subject=rec.subject,
            severity="warning" if result.get("status") in ("refused", "failed") else "info",
            payload={
                "command": f"hpcnav {command}",
                "args": [redact(a) for a in args],
                "reason": reason,
                "agent": ctx.actor.app,
                "session": ctx.actor.session,
                "estimate_gpu_h": rec.estimate,
                "result": {k: redact(v) if isinstance(v, str) else v for k, v in result.items()},
            },
        )
    )


def _need_reason(reason: str | None) -> str:
    if not reason or not reason.strip():
        raise ActionRefused(
            "every action needs a reason", fix='add --reason "why this is being done"'
        )
    return reason.strip()


def _subject(job: str | None, job_id: str | None = None) -> dict[str, Any] | None:
    if not job and not job_id:
        return None
    return {"type": "workload", "name": job, "id": job_id}


# Approval requests


def _request(
    ctx: Context,
    rec: _Record,
    *,
    action: str,
    stored: dict[str, Any],
    gpus: float,
    gpu_hours: float,
    summary: str,
    why: list[str],
    reason: str | None,
    job: str | None = None,
    warnings: list[str] | None = None,
) -> Outcome:
    now = ctx.now()
    expires = now + REQUEST_TTL
    stored = {**stored, "why": why}
    rid = ctx.store.add_approval(
        {
            "site": ctx.site.site,
            "created_at": format_time(now),
            "expires_at": format_time(expires),
            "state": "requested",
            "command": action,
            "agent": ctx.actor.app,
            "session": ctx.actor.session,
            "reason": reason,
            "spec": stored,
            "gpus": gpus,
            "gpu_hours": gpu_hours,
            "summary": summary,
        }
    )
    ctx.store.add(
        new(
            "agent.approval",
            site=ctx.site.site,
            source=ctx.source,
            subject=_subject(job),
            payload={"request_id": rid, "state": "requested", "summary": summary},
        )
    )
    approve = f"hpcnav approve {rid} --gpus {gpus:g} --gpu-hours {hours_text(gpu_hours)}"
    rec.result = {"status": "waiting", "request_id": rid}
    return Outcome(
        action=action,
        status="waiting",
        summary=summary,
        site=ctx.site.site,
        job=job,
        gpus=gpus,
        gpu_hours=round_hours(gpu_hours),
        request_id=rid,
        why=why,
        approve=approve,
        decline=f"hpcnav decline {rid}",
        expires_at=format_time(expires),
        warnings=warnings or [],
    )


def expire(store: Store, *, now: datetime | None = None) -> int:
    """Mark requests older than a day as expired (and record it); returns how many."""
    now = now or datetime.now(UTC)
    n = 0
    for r in store.approvals(state="requested"):
        if _time(r["expires_at"]) <= now and store.decide_approval(r["id"], state="expired"):
            store.add(
                new(
                    "agent.approval",
                    site=r["site"],
                    source="cli",
                    payload={"request_id": r["id"], "state": "expired", "summary": r["summary"]},
                )
            )
            n += 1
    return n


def requests(
    store: Store, *, site: str | None = None, everything: bool = False
) -> list[dict[str, Any]]:
    """Waiting requests (or all with ``everything``), newest first."""
    expire(store)
    rows = store.approvals(site=site, state=None if everything else "requested")
    return [_public(r) for r in rows]


def _public(r: dict[str, Any]) -> dict[str, Any]:
    """A request as commands and the dashboard show it: the stored spec stays out."""
    keep = (
        "id",
        "site",
        "state",
        "command",
        "summary",
        "gpus",
        "gpu_hours",
        "agent",
        "reason",
        "created_at",
        "expires_at",
        "decided_at",
        "decided_by",
        "via",
        "result",
    )
    out = {k: r.get(k) for k in keep}
    out["gpu_hours"] = round_hours(float(r["gpu_hours"]))
    stored = r["spec"]
    out["why"] = list(stored.get("why") or [])
    out["job"] = stored.get("name") or (stored.get("launch") or {}).get("name")
    out["error"] = (r.get("result") or {}).get("error")
    if r["state"] == "requested":
        out["approve"] = (
            f"hpcnav approve {r['id']} --gpus {float(r['gpus']):g} "
            f"--gpu-hours {hours_text(float(r['gpu_hours']))}"
        )
        out["decline"] = f"hpcnav decline {r['id']}"
    return out


# Submit and rerun


def submit(
    ctx: Context,
    spec: JobSpec,
    reason: str | None,
    *,
    args: Sequence[str] = (),
    action: str = "submit",
    notes: Sequence[str] = (),
) -> Outcome:
    """Submit a job, or store it as a request when it needs approval."""
    with _recorded(ctx, action, reason, args) as rec:
        reason = _need_reason(reason)
        adapter = _require(ctx, "can_submit", "submitting jobs")
        if spec.name.startswith("hpcnav-"):
            raise ActionRefused(
                "names starting with hpcnav- are kept for HPC Navigator's own check jobs",
                fix="choose another name in the spec",
            )
        checked, launch, warnings = _checked(ctx, adapter, spec)
        warnings = [*warnings, *notes]
        gpus, gpu_h = checked.gpu, checked.gpu_hours
        rec.estimate = round(gpu_h, 3)
        rec.subject = _subject(launch.name)
        summary = _submit_summary(ctx, launch, gpus, gpu_h, verb=action)
        why = needs_approval(gpus, gpu_h, ctx.limits) + agent_limits(ctx, gpus)
        stored = {"launch": launch.to_dict(), "spec": spec.to_dict()}
        if why:
            return _request(
                ctx,
                rec,
                action=action,
                stored=stored,
                gpus=gpus,
                gpu_hours=gpu_h,
                summary=summary,
                why=why,
                reason=reason,
                job=launch.name,
                warnings=warnings,
            )
        job_id = _do_submit(ctx, stored, gpus=gpus, reason=reason, request_id=None)
        rec.subject = _subject(launch.name, job_id)
        rec.result = {"status": "submitted", "job_id": job_id, "name": launch.name}
        return Outcome(
            action=action,
            status="done",
            summary=f"Submitted {launch.name}. " + summary.split(": ", 1)[1],
            site=ctx.site.site,
            job=launch.name,
            job_id=job_id,
            gpus=gpus,
            gpu_hours=round_hours(gpu_h),
            warnings=warnings,
            details={"check": f"hpcnav status {launch.name} --site {ctx.site.site}"},
        )


def _checked(
    ctx: Context, adapter: SchedulerAdapter, spec: JobSpec
) -> tuple[CheckedSpec, JobSpec, list[str]]:
    """The spec checked as ``submit`` checks it, and as it would be launched. Sends nothing."""
    try:
        checked = check_spec(spec, ctx.site, adapter)
    except SpecRefused as exc:
        raise ActionRefused(str(exc), fix="change the job spec") from exc
    launch, warnings = launch_spec(ctx, checked)
    try:
        adapter.submit(launch, dry_run=True)
    except (SpecRefused, NotSupported) as exc:
        raise ActionRefused(str(exc), fix="change the job spec") from exc
    return checked, launch, [*checked.warnings, *warnings]


def preview(ctx: Context, spec: JobSpec) -> dict[str, Any]:
    """What submitting this spec would mean, checked as ``submit`` checks it: the GPUs, the
    GPU-hours estimate and most, and whether it would wait for approval. Sends nothing and
    records nothing (the dashboard calls it as the researcher fills in a template)."""
    if spec.name.startswith("hpcnav-"):
        raise ActionRefused(
            "names starting with hpcnav- are kept for HPC Navigator's own check jobs",
            fix="choose another name",
        )
    adapter = _require(ctx, "can_submit", "submitting jobs")
    checked, launch, warnings = _checked(ctx, adapter, spec)
    gpus, gpu_h = checked.gpu, checked.gpu_hours
    return {
        "summary": _submit_summary(ctx, launch, gpus, gpu_h, verb="submit"),
        "gpus": gpus,
        "gpu_hours": round_hours(gpu_h),
        "gpu_hours_at_most": round_hours(gpus * held_at_most(launch)),
        "needs_approval": needs_approval(gpus, gpu_h, ctx.limits) + agent_limits(ctx, gpus),
        "warnings": warnings,
    }


def _submit_summary(ctx: Context, launch: JobSpec, gpus: float, gpu_h: float, verb: str) -> str:
    h = launch.expected_hours
    cap = h * CAP_FACTOR
    held = held_at_most(launch)
    what = "Re-run as" if verb == "rerun" else "Submit"
    if gpus:
        whole = f" ({hours_text(held * max(1, int(gpus + 0.999)))} if charged as whole GPUs)"
        cost = (
            f"{gpu_words(gpus)} for about {duration_text(h)}, about {hours_text(gpu_h)} "
            f"GPU-hours; at most {hours_text(gpus * held)}"
            + (whole if gpus != int(gpus) else "")
            + f", counting start-up and stopping after the time cap at {duration_text(cap)}"
        )
        if launch.idle_minutes:
            idle = duration_text(launch.idle_minutes / 60)
            cost += (
                f"; stops early if its processes sit idle for {idle} (its GPU is shared, so "
                "they, not the GPU's busy figure, are watched)"
                if gpus != int(gpus)
                else f"; stops early if its GPU is idle for {idle}"
            )
    else:
        free = " (CPU-only jobs are free here)" if ctx.site.scheduler.free_cpu_jobs else ""
        cost = f"CPU only, for about {duration_text(h)}{free}"
    return f"{what} {launch.name} on {ctx.site.display_name}: {cost}"


def _do_submit(
    ctx: Context,
    stored: dict[str, Any],
    *,
    gpus: float,
    reason: str | None,
    request_id: int | None,
    agent: AgentInfo | None = None,
) -> str:
    launch = JobSpec.model_validate(stored["launch"])
    try:
        job_id = ctx.adapter.submit(launch)
    except (SpecRefused, NotSupported) as exc:
        raise ActionRefused(str(exc), fix="change the job spec") from exc
    finally:
        ctx.view.forget()
    who = agent or ctx.actor
    ctx.store.add_submission(
        {
            "site": ctx.site.site,
            "job_id": job_id,
            "name": launch.name,
            "created_at": format_time(ctx.now()),
            "agent": who.app,
            "session": who.session,
            "reason": reason,
            "request_id": request_id,
            "spec": stored,
            "gpus": gpus,
            "expected_hours": launch.expected_hours,
        }
    )
    return job_id


def submit_file(
    ctx: Context, path: Path | str, reason: str | None, *, args: Sequence[str] = ()
) -> Outcome:
    try:
        spec = load_spec(path)
    except SpecRefused as exc:
        with _recorded(ctx, "submit", reason, args):
            raise ActionRefused(str(exc), fix="fix the job spec file") from exc
    return submit(ctx, spec, reason, args=args)


def rerun(
    ctx: Context,
    job: str,
    reason: str | None,
    *,
    hours: float | None = None,
    args: Sequence[str] = (),
) -> Outcome:
    """Submit a job again from what ran: the spec it was submitted with, or its run record.
    Says what may differ from last time; then the submit rules apply."""
    try:
        spec, notes = rerun_spec(ctx, job, hours=hours)
    except ActionRefused:
        with _recorded(ctx, "rerun", reason, args):
            raise
    return submit(ctx, spec, reason, args=args, action="rerun", notes=notes)


def rerun_spec(ctx: Context, job: str, *, hours: float | None = None) -> tuple[JobSpec, list[str]]:
    sub = ctx.store.submission(ctx.site.site, job)
    view: JobView | None = None
    try:
        view = ctx.view.find(job)
    except (AdapterError, NotSupported):
        if sub is None:
            raise ActionRefused(f"no job {job} at {ctx.site.site}") from None
    record = (view.record if view else None) or {}
    notes: list[str] = []
    if sub is not None:
        data = dict(sub["spec"]["spec"])
    elif record.get("command"):
        if hours is None:
            raise ActionRefused(
                f"{job} wasn't submitted through HPC Navigator, so how long it should take "
                "isn't known",
                fix="say it with --hours N",
            )
        assert view is not None
        data = _spec_from_record(ctx, view, record)
        notes.append(
            "built from the job's run record and what the scheduler says it asked for; "
            "check the GPUs, CPU and memory"
        )
    else:
        raise ActionRefused(
            f"{job} has no run record and wasn't submitted through HPC Navigator, so what ran "
            "isn't known",
            fix="write a job spec (hpcnav new-job) and submit it",
        )
    if hours is not None:
        data["expected_hours"] = hours
    family = ctx.adapter.family
    ext = dict(data.get("extensions", {}).get(family, {}))
    for key, value in ctx.adapter.extension_from_record(record).items():
        if key in ext and ext[key] != value:
            notes.append(f"{key}: pinned to the one that ran ({value}), not {ext[key]}")
        ext[key] = value
    if ext:
        data.setdefault("extensions", {})[family] = ext
    if record.get("git_commit"):
        dirty = " with uncommitted changes" if record.get("git_dirty") else ""
        notes.append(
            f"code: it ran at commit {str(record['git_commit'])[:12]}{dirty}; the re-run runs "
            "whatever is in the folder now"
        )
    if record.get("packages_sha256"):
        notes.append(
            "packages: if you installed or upgraded packages since, results may differ "
            "(the run record keeps a hash of the list that ran)"
        )
    try:
        return parse_spec(data), notes
    except SpecRefused as exc:
        raise ActionRefused(f"cannot re-run {job}: {exc}") from exc


def _spec_from_record(ctx: Context, view: JobView, record: dict[str, Any]) -> dict[str, Any]:
    j = view.job
    command = record["command"]
    if isinstance(command, str):
        command = ["bash", "-c", command]
    base = j.name.rsplit("-", 3)[0] if j.name.count("-") >= 3 else j.name
    data: dict[str, Any] = {
        "schema": "hpcnav.jobspec/1",
        "name": base[:40].strip("-") or "rerun",
        "command": list(command),
        "gpu": j.resources.gpu or 0,
        "expected_hours": 1,
    }
    if j.resources.cpu:
        data["cpu"] = j.resources.cpu
    if j.resources.memory_bytes:
        data["memory"] = f"{max(1, j.resources.memory_bytes // 1_000_000_000)}G"
    return data


# Stop, suspend, extend


SaveMode = Literal["ask", "let_it_save", "now"]
SHELLS = frozenset({"bash", "sh", "dash", "zsh", "ash", "ksh"})
HELPERS = SHELLS | {"top", "tee", "sleep", "ps", "cat", "tail", "timeout"}
STOP_SAVE_WAIT_S = 120.0
"""How long ``--let-it-save`` waits for the program to exit after SIGTERM (a scheduler's own
grace before it kills a stopped job is often 30 s; a checkpoint may take longer)."""
STOP_POLL_S = 5.0


def stop(
    ctx: Context,
    job: str,
    reason: str | None,
    *,
    args: Sequence[str] = (),
    save: SaveMode = "ask",
) -> Outcome:
    """Stop a job. Without approval for jobs this agent app (or the person) submitted through
    HPC Navigator, and for the researcher's own jobs where stopping keeps them (a suspend).

    A job not started through HPC Navigator (so not under ``hpcnav-run``, which passes SIGTERM
    on) is looked at first: if its first process is a shell running a program, a stop's SIGTERM
    reaches only the shell and the program can't save (Apollo quirk ``sigterm-to-bash``, E4
    2026-11-06). Then nothing is stopped until the caller chooses: ``let_it_save`` sends SIGTERM
    to the program itself, waits for it to exit, then stops; ``now`` stops as it is."""
    return _halt(ctx, job, reason, args=args, action="stop", save=save)


def suspend(ctx: Context, job: str, reason: str | None, *, args: Sequence[str] = ()) -> Outcome:
    """Suspend a workspace (where the scheduler has them); the same rule as ``stop``."""
    return _halt(ctx, job, reason, args=args, action="suspend")


def _halt(
    ctx: Context,
    job: str,
    reason: str | None,
    *,
    args: Sequence[str],
    action: str,
    save: SaveMode = "ask",
) -> Outcome:
    with _recorded(ctx, action, reason, args) as rec:
        reason = _need_reason(reason)
        if action == "suspend":
            _require(ctx, "has_workspaces", "suspending workspaces")
        else:
            _require(ctx, "can_stop", "stopping jobs")
        view = _find(ctx, job)
        j = view.job
        rec.subject = _subject(j.name, j.id)
        if action == "suspend" and j.kind != "workspace":
            raise ActionRefused(f"{j.name} is a job, not a workspace", fix="stop it instead")
        if j.state in ENDED or j.state is State.SUSPENDED:
            raise ActionRefused(f"{j.name} isn't running: {j.plain()}")
        gpus = j.resources.gpu or 0.0
        verb = "Suspend" if action == "suspend" else "Stop"
        plain = j.plain()
        summary = f"{verb} {j.name} on {ctx.site.display_name} ({plain[:1].lower()}{plain[1:]}"
        summary += f", holding {gpu_words(gpus)})" if gpus else ")"
        sub = ctx.store.submission(ctx.site.site, j.id) or ctx.store.submission(
            ctx.site.site, j.name
        )
        if (sub is None or sub["agent"] != ctx.actor.app) and not _researchers_own(ctx, j):
            started = (
                "it wasn't started through HPC Navigator"
                if sub is None
                else f"it was started by {sub['agent'] or 'you, typed in a terminal'}, "
                f"not by {ctx.who()}"
            )
            return _request(
                ctx,
                rec,
                action=action,
                stored={"job_id": j.id, "name": j.name},
                gpus=gpus,
                gpu_hours=0.0,
                summary=summary,
                why=[f"{started}; stopping someone else's job needs approval"],
                reason=reason,
                job=j.name,
            )
        details: dict[str, Any] = {}
        before = after = ""
        if action == "stop" and sub is None and j.kind != "workspace" and save != "now":
            first = _shell_first(ctx, j)
            if first and save == "ask":
                shell, program = first["shell"], first["program"]
                raise ActionRefused(
                    f"Nothing stopped: {j.name}'s first process is {shell}, so a stop's SIGTERM "
                    f"reaches {shell}, not {program} (PID {first['pid']}), and the program won't "
                    "get the chance to save (the scheduler signals only the job's first process)",
                    fix=f"hpcnav stop {j.name} --let-it-save (SIGTERM to the program first, then "
                    "the stop), or --now (stop without letting it save)",
                )
            if first:
                details["let_it_save"] = _let_it_save(ctx, j, first)
                took = details["let_it_save"]["exited_after_s"]
                before = (
                    f"{first['program']} got SIGTERM and exited after {took:g} s, so it could "
                    "save (its last log lines are in the details). "
                )
        elif save == "now":
            after = " (with --now: if a shell runs its program, the program got no chance to save)"
        ctx.view.forget()
        current = _find(ctx, job).job
        if current.state in ENDED:
            rec.result = {"status": "done", "state": current.state.value}
            return Outcome(
                action=action,
                status="done",
                summary=before + f"{j.name} then ended on its own; nothing more to stop",
                site=ctx.site.site,
                job=j.name,
                job_id=j.id,
                gpus=gpus,
                details=details,
            )
        state = _do_halt(ctx, action, j.id)
        rec.result = {"status": "done", "state": state.value}
        return Outcome(
            action=action,
            status="done",
            summary=before + _halted_words(ctx, j.name, state, gpus) + after,
            site=ctx.site.site,
            job=j.name,
            job_id=j.id,
            gpus=gpus,
            details=details,
        )


def _processes(top_text: str) -> list[dict[str, Any]]:
    """A job's processes from ``top -bn1`` (watch.py is the onboarding guide's, untyped)."""
    procs: list[dict[str, Any]] = watch.parse_top(top_text)  # type: ignore[no-untyped-call]
    return procs


def _shell_first(ctx: Context, j: Job) -> dict[str, str] | None:
    """When a running job's first process (PID 1) is a shell with a program under it: the shell,
    the program and the program's PID (the lowest-numbered non-helper process, its parent
    rather than its workers). None when that isn't so, or the processes can't be read."""
    if j.state is not State.RUNNING:
        return None
    try:
        procs = _processes(ctx.adapter.sample_top(j.id))
    except (NotSupported, AdapterError):
        return None

    def name(p: dict[str, Any]) -> str:
        return str(p["command"]).split()[0].rsplit("/", 1)[-1]

    first = next((p for p in procs if p["pid"] == "1"), None)
    if not first or name(first) not in SHELLS:
        return None
    programs = [
        p for p in procs if p["pid"] != "1" and str(p["pid"]).isdigit() and name(p) not in HELPERS
    ]
    if not programs:
        return None
    prog = min(programs, key=lambda p: int(p["pid"]))
    return {"shell": name(first), "program": str(prog["command"]), "pid": str(prog["pid"])}


def _let_it_save(ctx: Context, j: Job, first: dict[str, str]) -> dict[str, Any]:
    """SIGTERM to the program itself, then wait until it has exited (or the job's processes
    can't be read any more: the container ended). Refuses, stopping nothing, if it's still
    running after the wait."""
    try:
        ctx.adapter.signal_process(j.id, first["pid"], "TERM")
    except (NotSupported, AdapterError) as exc:
        raise ActionRefused(
            f"Nothing stopped: couldn't send SIGTERM to {first['program']} in {j.name} ({exc})",
            fix=f"hpcnav stop {j.name} --now, or save it from inside the job first",
        ) from exc
    wait = float(os.environ.get("HPCNAV_STOP_SAVE_WAIT_S") or STOP_SAVE_WAIT_S)
    poll = float(os.environ.get("HPCNAV_STOP_POLL_S") or STOP_POLL_S)
    t0 = time.monotonic()
    while True:
        time.sleep(poll)
        try:
            procs = _processes(ctx.adapter.sample_top(j.id))
        except (NotSupported, AdapterError):
            break  # the container ended with its program
        if not any(p["pid"] == first["pid"] for p in procs):
            break
        if time.monotonic() - t0 >= wait:
            raise ActionRefused(
                f"Nothing stopped: {first['program']} in {j.name} is still running {wait:g} s "
                "after SIGTERM; it may still be saving",
                fix=f"read its log (hpcnav logs {j.name}), then hpcnav stop {j.name} --now",
            )
    tail = ""
    with contextlib.suppress(NotSupported, AdapterError):
        tail = ctx.adapter.logs(j.id, tail=5).text
    return {
        "signalled": {"pid": first["pid"], "program": first["program"], "signal": "TERM"},
        "exited_after_s": round(time.monotonic() - t0),
        "log_tail": redact(tail)[-800:],
        "untrusted": True,
    }


def _researchers_own(ctx: Context, j: Job) -> bool:
    """The scheduler says the signed-in researcher submitted it, and stopping keeps it: they
    asked their agent to stop their own job, which they can resume (E1, 2026-11-05)."""
    if not ctx.adapter.capabilities.stop_keeps_job or not j.user:
        return False
    user = getattr(ctx.adapter, "user", None)
    me = user() if callable(user) else None
    return bool(me) and str(me).lower() == j.user.lower()


def _do_halt(ctx: Context, action: str, job_id: str) -> State:
    try:
        return ctx.adapter.suspend(job_id) if action == "suspend" else ctx.adapter.stop(job_id)
    except NotSupported as exc:
        raise ActionRefused(str(exc)) from exc
    finally:
        ctx.view.forget()


def _halted_words(ctx: Context, name: str, state: State, gpus: float) -> str:
    freed = f"; its {gpu_words(gpus)} {'is' if gpus <= 1 else 'are'} free" if gpus else ""
    if state is State.SUSPENDED:
        return (
            f"Stopped {name}{freed}. The scheduler keeps it, suspended; deleting it is yours to do"
        )
    return f"Stopped {name}{freed}"


def extend(
    ctx: Context, job: str, hours: float, reason: str | None, *, args: Sequence[str] = ()
) -> Outcome:
    """Move a job's time cap (``hpcnav-run``) on by ``hours``. The extra GPU-hours count
    towards the approval limits, with what the job was expected to use."""
    with _recorded(ctx, "extend", reason, args) as rec:
        reason = _need_reason(reason)
        if not 0 < hours <= MAX_EXTEND_HOURS:
            raise ActionRefused(f"extend by more than 0 and at most {MAX_EXTEND_HOURS:g} hours")
        sub = ctx.store.submission(ctx.site.site, job)
        if sub is None:
            raise ActionRefused(
                f"{job} wasn't submitted through HPC Navigator, so it has no time cap to move "
                "(the cap is hpcnav-run's)"
            )
        view = _find(ctx, sub["job_id"])
        j = view.job
        rec.subject = _subject(j.name, j.id)
        if j.state in ENDED:
            raise ActionRefused(f"{j.name} has already ended: {j.plain()}")
        _guard_dir(ctx, sub["name"])  # refuse now if it can't be written
        gpus, expected = float(sub["gpus"]), float(sub["expected_hours"])
        total_ext = float(sub["extended_hours"]) + hours
        extra, total = gpus * hours, gpus * (expected + total_ext)
        rec.estimate = round(extra, 3)
        cap = expected * CAP_FACTOR + total_ext
        cost = f", about {hours_text(extra)} GPU-hours more" if gpus else ""
        summary = (
            f"Give {j.name} on {ctx.site.display_name} {duration_text(hours)} more: its time cap "
            f"moves to {duration_text(cap)}{cost}"
            + (f" (about {hours_text(total)} GPU-hours in all)" if gpus else "")
        )
        why = needs_approval(gpus, total, ctx.limits)
        stored = {"job_id": j.id, "name": sub["name"], "hours": hours, "total": total_ext}
        if why:
            return _request(
                ctx,
                rec,
                action="extend",
                stored=stored,
                gpus=gpus,
                gpu_hours=extra,
                summary=summary,
                why=why,
                reason=reason,
                job=j.name,
            )
        _do_extend(ctx, stored)
        rec.result = {"status": "done", "extended_hours": total_ext}
        return Outcome(
            action="extend",
            status="done",
            summary=f"{j.name}'s time cap is now {duration_text(cap)} ({CAP_FACTOR:g} x "
            f"{duration_text(expected)} expected, plus {duration_text(total_ext)}); hpcnav-run "
            "reads it within a minute",
            site=ctx.site.site,
            job=j.name,
            job_id=j.id,
            gpus=gpus,
            gpu_hours=round_hours(extra),
        )


def _guard_dir(ctx: Context, name: str) -> str:
    events_dir = expand(ctx.site.storage.events_dir, ctx.site.storage.env())
    if unexpanded(events_dir):
        raise ActionRefused(
            "the job's guard folder isn't known: the site config's storage.events_dir uses "
            f"${unexpanded(events_dir)[0]}",
            fix="fill in storage.workdir and storage.mount in the site config",
        )
    _require(ctx, "can_run_checks", "moving a time cap (it writes a file on shared storage)")
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
    return f"{events_dir}/{safe}/guard"


def _do_extend(ctx: Context, stored: dict[str, Any]) -> None:
    """Write the extra hours where ``hpcnav-run`` reads them: HPC Navigator's own file under
    the events folder, through a throwaway check (a free CPU job where the site has them)."""
    d = shlex.quote(_guard_dir(ctx, stored["name"]))
    total = f"{float(stored['total']):g}"
    script = (
        f"set -e\nmkdir -p {d}\nprintf '%s\\n' {total} > {d}/extend_hours.tmp\n"
        f"mv -f {d}/extend_hours.tmp {d}/extend_hours\ncat {d}/extend_hours\n"
    )
    result = ctx.adapter.run_throwaway_check(script, 300, purpose="extend")
    if result.exit_code != 0 or result.output.strip() != total:
        raise ActionRefused(
            f"the time cap of {stored['name']} could not be moved: "
            f"{result.output.strip()[:300] or f'exit code {result.exit_code}'}"
        )
    ctx.store.set_extended_hours(ctx.site.site, stored["job_id"], float(stored["total"]))


# Approve and decline


Confirm = Callable[[str], Literal["system-dialog", "dashboard"]]
"""Shows the researcher what is being approved and returns how they said yes; raises
``ActionRefused`` when they cancel. Only ``hpcnav.approval`` and the dashboard provide one."""


def approve(
    ctx: Context,
    request_id: int,
    *,
    gpus: float,
    gpu_hours: float,
    confirm: Confirm,
    args: Sequence[str] = (),
) -> Outcome:
    """Approve a waiting request and do what it stored. The numbers must match the request,
    and the researcher must answer the dialog ``confirm`` shows."""
    with _recorded(ctx, "approve", None, args) as rec:
        expire(ctx.store, now=ctx.now())
        r = ctx.store.approval(request_id)
        if r is None or r["site"] != ctx.site.site:
            raise ActionRefused(f"there is no request {request_id} at {ctx.site.site}")
        rec.subject = _subject(r["spec"].get("name") or r["spec"].get("launch", {}).get("name"))
        if r["state"] != "requested":
            raise ActionRefused(f"request {request_id} is already {r['state']}")
        if not same_numbers(r, gpus, gpu_hours):
            raise ActionRefused(
                f"the numbers don't match request {request_id}: it is for "
                f"{float(r['gpus']):g} GPUs and about {hours_text(float(r['gpu_hours']))} "
                "GPU-hours",
                fix="read the request's summary to the researcher again (hpcnav approvals)",
            )
        rec.estimate = round(float(r["gpu_hours"]), 3)
        via = confirm(_dialog_text(r))
        by = getpass.getuser()
        if not ctx.store.decide_approval(request_id, state="approved", by=by, via=via):
            raise ActionRefused(f"request {request_id} was decided meanwhile")
        ctx.store.add(
            new(
                "agent.approval",
                site=ctx.site.site,
                source=ctx.source,
                subject=rec.subject,
                payload={
                    "request_id": request_id,
                    "state": "approved",
                    "by": by,
                    "via": via,
                    "summary": r["summary"],
                },
            )
        )
        try:
            outcome = _carry_out(ctx, r)
        except (ActionRefused, AdapterError) as exc:
            ctx.store.set_approval_result(request_id, {"error": str(exc)})
            raise ActionRefused(
                f"request {request_id} was approved, but doing it failed: {exc}",
                fix="ask for it again once the problem is fixed",
            ) from exc
        ctx.store.set_approval_result(request_id, {"job_id": outcome.job_id})
        rec.result = {"status": "approved", "request_id": request_id, "via": via}
        outcome.request_id = request_id
        return outcome


def _dialog_text(r: dict[str, Any]) -> str:
    who = r["agent"] or "a command typed in a terminal"
    reason = f' Reason given: "{r["reason"]}".' if r.get("reason") else ""
    return f"HPC Navigator: approve request {r['id']} from {who}? {r['summary']}.{reason}"


def _carry_out(ctx: Context, r: dict[str, Any]) -> Outcome:
    stored, action = r["spec"], r["command"]
    requester = AgentInfo(r["agent"], r.get("session"))
    if action in ("submit", "rerun"):
        launch = JobSpec.model_validate(stored["launch"])
        job_id = _do_submit(
            ctx,
            stored,
            gpus=float(r["gpus"]),
            reason=r["reason"],
            request_id=r["id"],
            agent=requester,
        )
        return Outcome(
            action=action,
            status="done",
            summary=f"Approved and submitted {launch.name}",
            site=ctx.site.site,
            job=launch.name,
            job_id=job_id,
            gpus=float(r["gpus"]),
            gpu_hours=round_hours(float(r["gpu_hours"])),
        )
    if action in ("stop", "suspend"):
        j = _find(ctx, stored["job_id"]).job
        if j.state in ENDED or j.state is State.SUSPENDED:
            raise ActionRefused(f"{j.name} isn't running any more: {j.plain()}")
        state = _do_halt(ctx, action, j.id)
        return Outcome(
            action=action,
            status="done",
            summary="Approved. " + _halted_words(ctx, j.name, state, j.resources.gpu or 0),
            site=ctx.site.site,
            job=j.name,
            job_id=j.id,
        )
    if action == "extend":
        sub = ctx.store.submission(ctx.site.site, stored["job_id"])
        if sub is not None and float(sub["extended_hours"]) + float(stored["hours"]) != float(
            stored["total"]
        ):
            stored = {**stored, "total": float(sub["extended_hours"]) + float(stored["hours"])}
        _do_extend(ctx, stored)
        return Outcome(
            action=action,
            status="done",
            summary=f"Approved. {stored['name']} has {float(stored['hours']):g} h more",
            site=ctx.site.site,
            job=stored["name"],
            job_id=stored["job_id"],
            gpu_hours=round_hours(float(r["gpu_hours"])),
        )
    if action == "move":
        from hpcnav.actions import move

        return move.carry_out(ctx, int(stored["transfer_id"]))
    if action == "adapt":
        from hpcnav.actions import adapt

        return adapt.carry_out(ctx, stored)
    if action == "plugin":
        from hpcnav.actions import plugins

        return plugins.carry_out(ctx, stored)
    raise ActionRefused(f"request {r['id']} is for {action!r}, which this version can't do")


def decline(
    ctx: Context, request_id: int, *, reason: str | None = None, args: Sequence[str] = ()
) -> Outcome:
    """Decline a waiting request. Declining needs no dialog: it never makes anything happen."""
    with _recorded(ctx, "decline", reason, args) as rec:
        expire(ctx.store, now=ctx.now())
        r = ctx.store.approval(request_id)
        if r is None or r["site"] != ctx.site.site:
            raise ActionRefused(f"there is no request {request_id} at {ctx.site.site}")
        if not ctx.store.decide_approval(
            request_id, state="declined", by=getpass.getuser(), via="chat"
        ):
            raise ActionRefused(f"request {request_id} is already {r['state']}")
        if r["command"] == "move":
            ctx.store.update_transfer(int(r["spec"]["transfer_id"]), state="declined")
        stored = r["spec"]
        ctx.store.add(
            new(
                "agent.approval",
                site=ctx.site.site,
                source=ctx.source,
                subject=_subject(stored.get("name") or stored.get("launch", {}).get("name")),
                payload={
                    "request_id": request_id,
                    "state": "declined",
                    "by": getpass.getuser(),
                    "via": "chat",
                    "summary": r["summary"],
                },
            )
        )
        rec.result = {"status": "declined", "request_id": request_id}
        return Outcome(
            action="decline",
            status="done",
            summary=f"Declined request {request_id}: {r['summary']}",
            site=ctx.site.site,
            request_id=request_id,
        )


# "Stop everything my agent started" (the dashboard, WP2.2)


def agent_jobs(ctx: Context) -> list[dict[str, Any]]:
    """Jobs agents submitted through HPC Navigator here (the last 30 days) that still run or
    wait, newest first."""
    since = format_time(ctx.now() - timedelta(days=30))
    subs = [s for s in ctx.store.submissions(site=ctx.site.site, since=since) if s["agent"]]
    if not subs:
        return []
    ctx.view.forget()
    listed = {}
    for j in ctx.view.refresh():
        listed[j.id] = j
        listed.setdefault(j.name, j)
    out = []
    for s in subs:
        job = listed.get(s["job_id"]) or listed.get(s["name"])
        if job is None or job.state in ENDED or job.state is State.SUSPENDED:
            continue
        out.append(
            {
                "site": ctx.site.site,
                "job_id": job.id,
                "name": job.name,
                "agent": s["agent"],
                "session": s["session"],
                "gpus": s["gpus"],
                "state": job.state.value,
                "plain": job.plain(),
                "submitted_at": s["created_at"],
            }
        )
    return out


def stop_agent_jobs(
    ctx: Context, job_ids: Sequence[str], *, args: Sequence[str] = ()
) -> list[Outcome]:
    """Stop jobs agents started, after the person confirmed the list in the dashboard. Only
    jobs on ``agent_jobs``' list are stopped: this never reaches a job a person submitted, or
    one submitted some other way."""
    reason = "stop everything my agent started (confirmed in the dashboard)"
    ours = {j["job_id"]: j for j in agent_jobs(ctx)}
    out = []
    for job_id in job_ids:
        with _recorded(ctx, "stop", reason, [job_id, *args]) as rec:
            j = ours.get(job_id)
            if j is None:
                raise ActionRefused(
                    f"{job_id} is not a running job an agent started through HPC Navigator"
                )
            rec.subject = _subject(j["name"], job_id)
            state = _do_halt(ctx, "stop", job_id)
            rec.result = {"status": "done", "state": state.value}
            out.append(
                Outcome(
                    action="stop",
                    status="done",
                    summary=_halted_words(ctx, j["name"], state, float(j["gpus"])),
                    site=ctx.site.site,
                    job=j["name"],
                    job_id=job_id,
                    gpus=float(j["gpus"]),
                )
            )
    return out


# Starter job specs


def templates(site: str | None = None) -> list[tuple[str, str]]:
    """(name, the first line of its description) for each starter spec, with the ones the
    researcher added for ``site`` (WP2.7; a local one replaces a released one's name) and the
    ones of the domains they turned on, as ``domain/name`` (WP2.8)."""
    from hpcnav.adapt.additions import templates as local

    added = local(site)
    out = [(n, about) for n, (about, _) in added.items()]
    out += [(n, t.about) for n, t in _domain_templates().items()]
    for path in sorted(templates_dir().glob("*.yaml")):
        if path.stem in added:
            continue
        first = next(
            (
                ln.lstrip("# ").strip()
                for ln in path.read_text(encoding="utf-8").splitlines()
                if ln.startswith("#")
            ),
            "",
        )
        out.append((path.stem, first))
    return sorted(out)


def template_text(template: str, site: str | None = None) -> str:
    """A starter spec's text, comments and all: one the researcher added for ``site``, one of
    a domain turned on (``domain/name``), or a released one."""
    from hpcnav.adapt.additions import templates as local

    added = {n: text for n, (_, text) in local(site).items()}
    added |= {n: t.text for n, t in _domain_templates().items()}
    src = templates_dir() / f"{template}.yaml"
    if template not in added and ("/" in template or not src.is_file()):
        known = ", ".join(n for n, _ in templates(site)) or "none"
        hint = "; turn its domain on with: hpcnav domain on NAME" if "/" in template else ""
        raise ActionRefused(f"there is no template {template!r} (there are: {known}){hint}")
    return added[template] if template in added else src.read_text(encoding="utf-8")


def template_rows(site: str | None = None) -> list[dict[str, Any]]:
    """Each starter spec with where it comes from, its notes (the comments at its top), its
    text, and the fields a person usually changes (``template_fields``)."""
    from hpcnav.adapt.additions import templates as local

    added = set(local(site))
    domain = _domain_templates()
    out = []
    for name, about in templates(site):
        text = template_text(name, site)
        origin = "domain" if name in domain else "added" if name in added else "released"
        out.append(
            {
                "name": name,
                "about": about,
                "origin": origin,
                "domain": domain[name].domain if name in domain else None,
                "notes": _notes(text),
                "text": text,
                "fields": template_fields(load_yaml(text)),
            }
        )
    return out


def _notes(text: str) -> list[str]:
    """The comment block at the top of a template, as paragraphs."""
    paras: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        words = line.lstrip("#").strip()
        if not words:
            if current:
                paras.append(" ".join(current))
            current = []
            continue
        if words.startswith("- ") and current:
            paras.append(" ".join(current))
            current = []
        current.append(words.removeprefix("- "))
    if current:
        paras.append(" ".join(current))
    # the first is the description; "edit it, then: hpcnav submit THIS-FILE" is for a terminal
    out = [_TERMINAL.sub("", p).strip() for p in paras[1:]]
    return [p for p in out if p]


_TERMINAL = re.compile(r"Edit [^:]*,? then:\s*hpcnav submit THIS-FILE(?: --reason \"[^\"]*\")?\s*")


def template_fields(data: dict[str, Any]) -> dict[str, Any]:
    """The fields a person changes, as plain values: the command as one shell line, and the
    image from any scheduler's extension block."""
    cmd = data.get("command") or []
    command = cmd[2] if len(cmd) == 3 and cmd[:2] == ["bash", "-c"] else shlex.join(cmd)
    image = next(
        (str(b["image"]) for b in (data.get("extensions") or {}).values() if b.get("image")),
        None,
    )
    return {
        "name": data.get("name"),
        "command": command,
        "image": image,
        "gpu": data.get("gpu", 0),
        "cpu": data.get("cpu"),
        "memory": data.get("memory"),
        "expected_hours": data.get("expected_hours"),
    }


def fill_template(
    template: str, changes: dict[str, Any], *, site: str | None, family: str
) -> tuple[JobSpec, str]:
    """A template with the person's changes, as a checked spec and as YAML text: the
    template's own comment block on top, then the spec. The image goes in ``family``'s
    extension block (the site's scheduler). Sends nothing."""
    from hpcnav.yamlio import dump_yaml

    text = template_text(template, site)
    data = load_yaml(text)
    for key in ("name", "gpu", "cpu", "memory", "expected_hours"):
        if changes.get(key) not in (None, ""):
            data[key] = changes[key]
    # the command and image change only when the person changed them (both come back as shown)
    before = template_fields(data)
    if changes.get("command") and changes["command"] != before["command"]:
        data["command"] = ["bash", "-c", str(changes["command"])]
    if changes.get("image") and changes["image"] != before["image"]:
        data.setdefault("extensions", {}).setdefault(family, {})["image"] = changes["image"]
    try:
        spec = parse_spec(data)
    except SpecRefused as exc:
        raise ActionRefused(f"the spec would not be valid: {exc}", fix="change the fields") from exc
    return spec, _head(text) + dump_yaml(_plain(spec.to_dict()))


def _plain(data: dict[str, Any]) -> dict[str, Any]:
    """A spec as a person writes it: no empty or unset fields, 2 rather than 2.0."""
    out = {}
    for k, v in data.items():
        if v is None or v == {} or v == []:
            continue
        out[k] = int(v) if isinstance(v, float) and v.is_integer() else v
    return out


def _head(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        lines.append(line)
    return "\n".join(lines) + "\n" if lines else ""


def _domain_templates() -> dict[str, Any]:
    from hpcnav import domains

    try:
        return domains.templates()
    except domains.DomainError:
        return {}


def new_job(
    template: str,
    out: Path,
    *,
    name: str | None = None,
    force: bool = False,
    site: str | None = None,
) -> Path:
    """Write a starter job spec for the researcher or agent to edit. Submits nothing."""
    text = template_text(template, site)
    if out.exists() and not force:
        raise ActionRefused(f"{out} already exists", fix="choose another --out, or add --force")
    if name is not None:
        lines = text.splitlines(keepends=True)
        for i, line in enumerate(lines):
            if line.startswith("name:"):
                lines[i] = f"name: {name}\n"
                break
        text = "".join(lines)
    try:
        parse_spec(load_yaml(text))
    except (SpecRefused, YAMLError) as exc:
        raise ActionRefused(f"the spec would not be valid: {exc}") from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


# Helpers


def _require(ctx: Context, flag: str, what: str) -> SchedulerAdapter:
    """The adapter, if it can do this now. Before acting, the scheduler's version is read
    again: for a version without a dialect, acting stays off until one is approved (WP2.7)."""
    from hpcnav.adapt import ASK
    from hpcnav.dialects import ACTING_FLAGS, DialectAdapter

    adapter = ctx.adapter
    if flag in ACTING_FLAGS and isinstance(adapter, DialectAdapter):
        try:
            adapter.ensure_version()
        except AdapterError as exc:
            raise ActionRefused(
                f"{what} is off: the scheduler's version can't be read ({exc}), and HPC "
                "Navigator acts only when it knows the version",
                fix="run hpcnav doctor",
            ) from exc
        if adapter.version_warning:
            raise ActionRefused(
                f"{what} is off at {ctx.site.display_name}: {adapter.version_warning}. HPC "
                "Navigator acts only with a dialect made for the version",
                fix=f"{ASK}; meanwhile, use the scheduler's own web page",
            )
    if not getattr(adapter.capabilities, flag):
        raise ActionRefused(f"{what} is not available at {ctx.site.display_name}")
    return adapter


def _find(ctx: Context, job: str) -> JobView:
    """One job, read afresh: an action decides on what the cluster says now."""
    ctx.view.forget()
    try:
        return ctx.view.find(job)
    except (AdapterError, NotSupported) as exc:
        raise ActionRefused(f"cannot find {job} at {ctx.site.site}: {exc}") from exc


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))
