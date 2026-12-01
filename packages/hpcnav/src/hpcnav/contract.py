"""The adapter contract suite (§5A.8, §9): checks any adapter against the interface.

It runs the same checks against every adapter and every recorded version, and is what
``hpcnav adapter test`` will run for a site (§5B.4). An adapter supplies a ``Harness``: an adapter
instance pointed at known data (a stub, or recorded fixtures) plus what the suite should expect.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from hpcnav.adapters.base import PLUGIN_API, Capabilities, NotSupported, SchedulerAdapter
from hpcnav.events import validate_event
from hpcnav.jobs import Job, LogText, ProjectUsage, metrics_event, state_change_events
from hpcnav.jobspec import JobSpec, SpecRefused
from hpcnav.states import State


@dataclass
class Harness:
    name: str
    adapter: SchedulerAdapter
    expected_states: dict[str, State] = field(default_factory=dict)
    """Job id -> the neutral state the adapter must report for it."""
    expected_gpu_hours: dict[str, float] = field(default_factory=dict)
    running_job: str | None = None
    """A running job, for logs and GPU samples."""
    submit_spec: JobSpec | None = None
    """A spec the adapter accepts (only used if it can submit)."""
    bad_extension: dict[str, Any] | None = None
    """An extension block with an unknown key, which the adapter must refuse."""
    acting: bool = True
    """Check submitting too. Off for recordings (``hpcnav adapt test``), which can't act."""


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


def run_contract(h: Harness) -> list[Check]:
    a = h.adapter
    results: list[Check] = []
    jobs: list[Job] = []

    def check(name: str, fn: Callable[[], str | None]) -> None:
        try:
            detail = fn() or ""
        except AssertionError as exc:
            results.append(Check(name, False, str(exc)))
        except Exception as exc:
            tb = traceback.format_exception_only(type(exc), exc)[-1].strip()
            results.append(Check(name, False, f"raised {tb}"))
        else:
            results.append(Check(name, True, detail))

    def declares() -> None:
        assert getattr(a, "plugin_api", None) == PLUGIN_API, f"plugin_api must be {PLUGIN_API}"
        assert isinstance(getattr(a, "family", None), str) and a.family, "family must be a name"
        assert isinstance(a.capabilities, Capabilities), "capabilities must be a Capabilities"

    def version() -> str:
        v = a.version()
        assert isinstance(v, str) and v.strip(), "version() must return a non-empty string"
        return v

    def unsupported_refused() -> str:
        caps = a.capabilities
        calls: list[tuple[str, bool, Callable[[], object]]] = [
            ("list_jobs", caps.can_list, lambda: a.list_jobs()),
            ("logs", caps.can_read_logs, lambda: a.logs("0")),
            ("sample_gpu", caps.can_sample_gpu, lambda: a.sample_gpu("0")),
            ("stop", caps.can_stop, lambda: a.stop("0")),
            ("suspend", caps.has_workspaces, lambda: a.suspend("0")),
            ("run_throwaway_check", caps.can_run_checks, lambda: a.run_throwaway_check("true", 10)),
            ("storage_usage", caps.can_read_storage, lambda: a.storage_usage(["/"])),
            ("project_usage", caps.can_read_quota, lambda: a.project_usage()),
        ]
        checked = []
        for name, supported, call in calls:
            if supported:
                continue
            try:
                call()
            except NotSupported:
                checked.append(name)
                continue
            raise AssertionError(f"{name} is off in capabilities but did not raise NotSupported")
        return ", ".join(checked) or "all supported"

    def list_jobs() -> str:
        jobs.extend(a.list_jobs())
        ids = [j.id for j in jobs]
        assert len(ids) == len(set(ids)), "job ids must be unique"
        for j in jobs:
            assert isinstance(j, Job), "list_jobs must return Job models"
            assert j.site == a.site.site, f"job {j.id}: site {j.site!r}, expected {a.site.site!r}"
            assert isinstance(j.state, State), f"job {j.id}: state is not a neutral State"
        by_id = {j.id: j for j in jobs}
        for job_id, want in h.expected_states.items():
            assert job_id in by_id, f"job {job_id} missing from list_jobs"
            got = by_id[job_id].state
            assert got is want, f"job {job_id}: state {got.value}, expected {want.value}"
        return f"{len(jobs)} jobs"

    def plain_words() -> None:
        for j in jobs:
            text = j.plain()
            assert text and text == text.strip(), f"job {j.id}: empty plain sentence"
            if j.state is State.WAITING:
                assert j.waiting_plain, f"job {j.id} is waiting but says nothing about why"

    def events_valid() -> str:
        n = 0
        for j in jobs:
            for ev in state_change_events(None, j, source=f"{a.family}-adapter"):
                errs = validate_event(ev.to_dict())
                assert not errs, f"job {j.id}: {ev.kind} event invalid: {errs}"
                n += 1
        return f"{n} events valid"

    def describe() -> None:
        for job_id in h.expected_states:
            detail = a.describe(job_id)
            assert detail.job.id == job_id, f"describe({job_id}) returned job {detail.job.id}"
            assert detail.job.state is h.expected_states[job_id], (
                f"describe({job_id}): state differs from list_jobs"
            )

    def gpu_hours() -> None:
        by_id = {j.id: j for j in jobs}
        for job_id, want in h.expected_gpu_hours.items():
            got = by_id[job_id].gpu_hours
            assert got is not None and abs(got - want) <= 1e-6 * max(1.0, want), (
                f"job {job_id}: {got} GPU-hours, expected {want}"
            )

    def logs() -> None:
        assert h.running_job, "the harness names no running job"
        text = a.logs(h.running_job, tail=50)
        assert isinstance(text, LogText) and text.untrusted is True, (
            "logs must come back marked untrusted"
        )

    def sample_gpu() -> None:
        assert h.running_job, "the harness names no running job"
        sample = a.sample_gpu(h.running_job)
        job = next(j for j in jobs if j.id == h.running_job) if jobs else None
        assert job is not None, "running job not listed"
        errs = validate_event(metrics_event(job, sample, source=f"{a.family}-adapter").to_dict())
        assert not errs, f"job.metrics event invalid: {errs}"

    def project_usage() -> str:
        usage = a.project_usage()
        for u in usage:
            assert isinstance(u, ProjectUsage), "project_usage must return ProjectUsage models"
            for name in ("gpu_quota", "gpu_in_use", "cpu_cores_in_use", "memory_bytes_in_use"):
                value = getattr(u, name)
                assert value is None or value >= 0, f"{u.project}: {name} is negative"
            for avg in u.averages:
                for pct in (avg.gpu_busy_pct, avg.gpu_memory_pct):
                    assert pct is None or 0 <= pct <= 100, f"{u.project}: a percentage out of range"
        return ", ".join(f"{u.project} {u.gpu_in_use} of {u.gpu_quota}" for u in usage) or "none"

    def refuses_unknown_extension_keys() -> None:
        assert h.bad_extension is not None, "the harness gives no bad extension block"
        try:
            a.validate_extension(h.bad_extension)
        except SpecRefused:
            return
        raise AssertionError("an unknown key in its own extension block was accepted")

    def submit_and_stop() -> str:
        assert h.submit_spec is not None, "the harness gives no spec to submit"
        before = {j.id for j in a.list_jobs()}
        shown = a.submit(h.submit_spec, dry_run=True)
        assert isinstance(shown, str) and shown, "a dry run must return the command it would run"
        assert {j.id for j in a.list_jobs()} == before, "a dry run submitted something"
        job_id = a.submit(h.submit_spec)
        assert isinstance(job_id, str) and job_id, "submit must return the scheduler's job id"
        listed = {j.id: j for j in a.list_jobs()}
        assert job_id in listed, f"submitted job {job_id} does not appear in list_jobs"
        assert listed[job_id].name == h.submit_spec.name, "submitted job has a different name"
        if a.capabilities.can_stop:
            halted = (State.STOPPED, State.SUSPENDED)
            assert a.stop(job_id) in halted, "stop must report the job stopped or suspended"
            assert {j.id: j for j in a.list_jobs()}[job_id].state in halted, (
                "stopped job not stopped"
            )
        return job_id

    def submit_refused() -> None:
        try:
            a.submit(h.submit_spec or JobSpec(name="x", command=["true"], expected_hours=0.1))
        except NotSupported:
            return
        raise AssertionError("can_submit is off but submit did not raise NotSupported")

    caps = a.capabilities
    check("declares plugin_api, family and capabilities", declares)
    check("version", version)
    caps = a.capabilities  # final once the version is known
    check("operations that are off raise NotSupported", unsupported_refused)
    if caps.can_list:
        check("list_jobs gives neutral jobs in the expected states", list_jobs)
        check("every job reads in plain words", plain_words)
        check("job events are valid hpcnav.event/1", events_valid)
        check("describe agrees with list_jobs", describe)
        if h.expected_gpu_hours:
            check("GPU-hours", gpu_hours)
    if caps.can_read_logs and h.running_job:
        check("logs are marked untrusted", logs)
    if caps.can_sample_gpu and h.running_job and caps.can_list:
        check("GPU samples make valid job.metrics events", sample_gpu)
    if caps.can_read_quota:
        check("project quotas and use are well formed", project_usage)
    if h.bad_extension is not None:
        check("unknown extension keys are refused", refuses_unknown_extension_keys)
    if not h.acting:
        pass
    elif caps.can_submit and caps.can_list:
        check("submit, then the job is listed (and stopped)", submit_and_stop)
    elif not caps.can_submit:
        check("submit raises NotSupported", submit_refused)
    return results
