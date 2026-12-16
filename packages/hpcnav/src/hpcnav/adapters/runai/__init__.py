"""The Run:ai adapter (WP1.4): reads trainings and workspaces through the ``runai`` CLI.

Reads trainings and workspaces (list, describe, logs, GPU samples) and, from Stage 2 (WP2.1),
submits trainings and stops them. Everything version-specific is in ``dialects/``; the
GPU-hours arithmetic is the onboarding guide's, in ``ledger.py``.

What it does about Apollo's known behaviour:

- **VPN and sign-in (P3).** A failed call whose output says "no such host" means the VPN is
  down; "token has expired" means the researcher must run ``runai login``. Both become a clear
  ``ConnectError`` with the next step, never a crash.
- **Re-created pods (P1).** Earlier pods that ended in Error count as restarts; a running job
  with any reads "Restarting after a crash (attempt N)".
- **Stuck starts (P2).** A pod bound to a node with no ``Started`` event for 3 minutes is
  "Stuck starting on node X".
- **Logs race (P4).** "not ready to stream" is retried 6 times, 5 s apart.
- **Throwaway checks.** A free CPU-only training (never a GPU flag) runs a bash script that
  travels base64-encoded (a backslash in a submitted command was lost on the way, 2026-10-20),
  always exits 0 so Run:ai doesn't re-create it, and prints the script's exit code last. The
  10,000-character command cap is checked first. On 2.25 Run:ai deletes it 10 minutes after it
  completes; HPC Navigator never deletes a workload itself.
- **Submitting (WP2.1).** The same one-line pod side: the command and its arguments travel
  base64-encoded, and so does a copy of ``hpcnav-run`` when the command runs under it (images
  don't have it). ``--backoff-limit 1``, as Run:ai treats 0 as unset; ``hpcnav-run`` exits 0
  after a crash, so a failed command ends the job instead of looping. ``--large-shm`` is on by
  default for GPU jobs (data loaders need it). The 10,000-character cap is checked first.
- **Stopping.** ``stop`` and ``suspend`` use Run:ai's suspend, which frees the GPUs and keeps
  the workload, its logs and its history. Deleting a workload stays the researcher's step.
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import json
import os
import re
import secrets
import shlex
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any, ClassVar

from hpcnav import dialects as _dialect
from hpcnav.adapters.base import AdapterError, Capabilities, NotSupported, Recording
from hpcnav.adapters.runai import ledger
from hpcnav.agents import network_blocked_by
from hpcnav.connect import CommandResult, ConnectError, ConnectFirst, Connection, LocalCli
from hpcnav.dialects import DialectAdapter
from hpcnav.events.models import JobMetricsPayload
from hpcnav.jobs import (
    Job,
    JobDetail,
    JobPart,
    LogText,
    ProjectUsage,
    Resources,
    SchedulerEvent,
    ThrowawayResult,
    UsageAverage,
)
from hpcnav.jobspec import JobSpec, SpecRefused, expand, memory_bytes, resolve_gpu
from hpcnav.resources import wrapper_script
from hpcnav.site.config import SiteConfig
from hpcnav.states import ENDED, IMAGE_PULL_S, STUCK_START_S, State

HERE = Path(__file__).resolve().parent
MESSAGE_CHARS = 160
COMMAND_LIMIT = 9500
"""Run:ai refuses a submitted command over 10,000 characters; stay clear of it."""
CHECK_PREFIX = "hpcnav-"
EXIT_MARK = "[hpcnav] exit "


class RunaiAdapter(DialectAdapter):
    family: ClassVar[str] = "runai"
    dialect_folder: ClassVar[Path] = HERE / "dialects"
    acting_commands: ClassVar[Mapping[str, str]] = {
        "submit": "submit",
        "submit_check": "submit",
        "suspend_training": "suspend",
        "suspend_workspace": "suspend",
    }
    reserved_flags: ClassVar[frozenset[str]] = frozenset(
        {
            "--gpu-devices-request",
            "--gpu-portion-request",
            "--cpu-core-request",
            "--cpu-memory-request",
            "--large-shm",
            "--node-pools",
            "--exclude-node",
            "--preemptibility",
            "--existing-pvc",
            "-e",
            "--label",
            "--command",
        }
    )
    default_capabilities: ClassVar[Capabilities] = Capabilities(
        can_list=True,
        can_read_logs=True,
        can_sample_gpu=True,
        can_run_checks=True,
        stop_keeps_job=True,  # stop is a suspend
    )
    extension_schema: ClassVar[Path | None] = HERE / "extension.schema.json"
    LOG_RETRIES: ClassVar[int] = 6
    LOG_RETRY_S: ClassVar[float] = 5.0
    STOP_RETRIES: ClassVar[int] = 12
    STOP_RETRY_S: ClassVar[float] = 5.0

    def __init__(self, site: SiteConfig, connection: Connection | None, **kwargs: Any) -> None:
        super().__init__(site, connection, **kwargs)
        self._user: str | None = None
        self.only_mine = True
        """Personal mode shows the researcher's own workloads, not the whole project's."""

    # Calling the CLI

    def projects(self) -> list[str]:
        if not self.site.scheduler.projects:
            raise AdapterError(
                f"no Run:ai project is set for {self.site.site}: add yours to scheduler.projects "
                "in the site config (`runai project list` shows them)"
            )
        return list(self.site.scheduler.projects)

    def _run(self, argv: Sequence[str], *, timeout: float = 60) -> CommandResult:
        result = self.conn().run(argv, timeout=timeout)
        if result.timed_out:
            raise AdapterError(f"`{shlex.join(argv)}` did not answer within {timeout:.0f} s")
        if not result.ok:
            self._raise_for_connection(result)
        return result

    def _raise_for_connection(self, result: CommandResult) -> None:
        text = result.stdout + result.stderr
        if self._matches("unreachable", text):
            sandbox = network_blocked_by()
            if sandbox:
                raise ConnectError(
                    f"cannot reach the Run:ai control plane: this command ran inside {sandbox}'s "
                    "sandbox, which has no network (the VPN may well be connected)",
                    fix=f"run the same command again outside {sandbox}'s sandbox; "
                    f"{sandbox} asks the researcher to allow it",
                )
            raise ConnectError(
                "cannot reach the Run:ai control plane (the VPN looks disconnected)",
                fix="connect to the university VPN, then try again; that step is yours",
            )
        if self._matches("login", text):
            raise ConnectFirst(
                "not signed in to Run:ai (the sign-in has expired)",
                fix="run `runai login` in your own terminal; that step is yours",
            )

    def _matches(self, kind: str, text: str) -> bool:
        pattern = self.dialect.errors.get(kind)
        return bool(pattern and re.search(pattern, text, re.IGNORECASE))

    def _json(self, argv: Sequence[str]) -> Any:
        result = self._run(argv)
        if not result.ok:
            self._unexplained(result)
            raise AdapterError(f"`{shlex.join(argv)}` failed: {_error_text(result)}")
        text = result.stdout.strip()
        if text in ("", "null") or re.match(r"(?i)no( \w+)+ found", text):
            return []
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise AdapterError(f"`{argv[0]} {argv[1]}` did not return JSON: {exc}") from exc

    def _unexplained(self, result: CommandResult) -> None:
        """A failed read that none of the dialect's error patterns explains: perhaps the CLI
        changed (an unknown flag, a renamed command), so drift detection hears of it."""
        text = result.stderr + result.stdout
        if not any(self._matches(kind, text) for kind in self.dialect.errors):
            self.drift.error_unmatched(text or f"exit code {result.returncode}")

    def _need(self, obj: Any, key: str) -> Any:
        """A field every workload has: when no alternative finds it, drift detection hears."""
        value = self._field(obj, key)
        if value is None and key in self.dialect.fields:
            self.drift.field_missing(key, obj)
        return value

    def _field(self, obj: Any, key: str) -> Any:
        for path in self.dialect.fields.get(key, key).split("|"):
            value = _dialect.get_path(obj, path)
            if value not in (None, ""):
                return value
        return None

    def _alternatives(self, key: str) -> list[str]:
        return self.dialect.fields.get(key, "").split("|")

    def user(self) -> str | None:
        """Who is signed in, from ``runai whoami``; None if it can't be read."""
        if self._user is None:
            result = self._run(self.dialect.command("whoami"), timeout=30)
            m = (
                re.search(self.dialect.fields.get("whoami_user", "(.+)"), result.stdout)
                if result.ok
                else None
            )
            self._user = m.group(1) if m else ""
        return self._user or None

    def check_access(self) -> str:
        """A real call (``project list``), and the configured projects are among those listed:
        ``whoami`` alone answers from a cached sign-in even with the VPN down (P3)."""
        result = self._run(self.dialect.command("projects"), timeout=30)
        if not result.ok:
            raise AdapterError(f"`runai project list` failed: {_error_text(result)}")
        visible = set(_project_names(result.stdout))
        missing = [p for p in self.projects() if p not in visible]
        if missing:
            raise AdapterError(
                f"project {', '.join(missing)} is not among your projects "
                f"({', '.join(sorted(visible)) or 'none'})"
            )
        who = self.user()
        return (
            f"signed in{' as ' + who if who else ''}; project {', '.join(self.projects())} visible"
        )

    # Version

    def version(self) -> str:
        result = self._run(self.dialect.command("version"), timeout=30)
        m = re.search(r"(\d+\.\d+(?:\.\d+)?)", result.stdout)
        if not result.ok or not m:
            raise AdapterError(f"cannot read the Run:ai version from: {_error_text(result)}")
        self._pick(m.group(1))
        return m.group(1)

    # Reading

    def list_jobs(self, project: str | None = None) -> list[Job]:
        """Trainings and workspaces. Active ones are described too, for restarts, stuck starts
        and GPU-hours; ended ones are read from the list alone."""
        jobs: list[Job] = []
        me = self.user() if self.only_mine else None
        for p in [project] if project else self.projects():
            for kind, command in (("job", "list_trainings"), ("workspace", "list_workspaces")):
                for item in self._list_items(self._json(self.dialect.command(command, project=p))):
                    owner = self._field(item, "list_user")
                    if me and owner and owner != me:
                        continue  # someone else's workload in a shared project
                    job = self._job_from_list(item, kind, p)
                    if job.state not in ENDED and job.state is not State.SUSPENDED:
                        # gone between list and describe: keep what the list said
                        with contextlib.suppress(_NotFound):
                            job = self._describe_kind(job.name, kind, p).job
                    jobs.append(job)
        return jobs

    def _list_items(self, doc: Any) -> list[Mapping[str, Any]]:
        if isinstance(doc, dict):
            for key in self._alternatives("list_items"):
                if isinstance(doc.get(key), list):
                    doc = doc[key]
                    break
            else:
                lists = [v for v in doc.values() if isinstance(v, list)]
                if len(lists) != 1:
                    raise AdapterError(
                        f"cannot find the workloads in list output (keys: {', '.join(doc)})"
                    )
                doc = lists[0]
        if not isinstance(doc, list) or not all(isinstance(i, dict) for i in doc):
            raise AdapterError("list output is not a list of workloads")
        return doc

    def _job_from_list(self, item: Mapping[str, Any], kind: str, project: str) -> Job:
        name = self._need(item, "list_name")
        if not name:
            raise AdapterError(f"a workload in the list has no name (keys: {', '.join(item)})")
        raw = self._need(item, "list_phase")
        state = self._state(raw, kind)
        return Job(
            site=self.site.site,
            id=str(name),
            name=str(name),
            project=self._field(item, "list_project") or project,
            user=self._field(item, "list_user"),
            ended_at=_time(self._field(item, "list_completed")) if state in ENDED else None,
            kind="workspace" if kind == "workspace" else "job",
            state=state,
            raw_state=raw,
            waiting_plain="Waiting for a free GPU" if state is State.WAITING else None,
            submitted_at=_time(self._field(item, "list_created")),
        )

    def _state(self, raw: Any, kind: str) -> State:
        state = self.dialect.state(str(raw) if raw is not None else None)
        if raw not in (None, "") and str(raw) not in self.dialect.states:
            self.drift.state_unknown(str(raw))
        if kind == "workspace" and state is State.STOPPED and raw in ("Stopped", "Suspended"):
            return State.SUSPENDED
        return state

    def describe(self, job_id: str) -> JobDetail:
        last: Exception | None = None
        for project in self.projects():
            for kind in ("job", "workspace"):
                try:
                    return self._describe_kind(job_id, kind, project)
                except _NotFound as exc:
                    last = exc
        raise AdapterError(f"no workload {job_id} in {', '.join(self.projects())}") from last

    def _describe_kind(self, name: str, kind: str, project: str) -> JobDetail:
        command = "describe_training" if kind == "job" else "describe_workspace"
        argv = self.dialect.command(command, job=name, project=project)
        result = self._run(argv)
        if not result.ok:
            if self._matches("not_found", result.stderr + result.stdout):
                raise _NotFound(name)
            self._unexplained(result)
            raise AdapterError(f"`{shlex.join(argv)}` failed: {_error_text(result)}")
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise AdapterError(f"describe {name} did not return JSON: {exc}") from exc
        if isinstance(data, list) and len(data) == 1:
            data = data[0]
        return self._detail(data, kind, project)

    def _detail(self, data: Mapping[str, Any], kind: str, project: str) -> JobDetail:
        f = self._field
        name = str(self._need(data, "name") or "")
        raw = self._need(data, "phase")
        pods = f(data, "pods") or []
        parts = [
            JobPart(
                name=str(f(p, "pod_name") or "?"),
                kind="pod",
                raw_state=f(p, "pod_phase"),
                node=f(p, "pod_node"),
                ended_at=_time(f(p, "pod_completed")),
            )
            for p in pods
            if isinstance(p, dict)
        ]
        events = sorted(
            (
                SchedulerEvent(
                    time=_time(e.get("createdAt")), reason=e.get("reason"), message=e.get("message")
                )
                for e in (f(data, "events") or [])
                if isinstance(e, dict)
            ),
            key=lambda e: e.time or datetime.min.replace(tzinfo=self.now().tzinfo),
        )
        crashed = set(self._alternatives("crashed_pod_phases"))
        restarts = sum(1 for part in parts[:-1] if part.raw_state in crashed)
        state = self._state(raw, kind)
        node = parts[-1].node if parts else None

        bound = [
            e.time for e in events if e.reason in self._alternatives("bound_reasons") and e.time
        ]
        started = [
            e.time for e in events if e.reason in self._alternatives("started_reasons") and e.time
        ]
        last_bound = bound[-1] if bound else None
        # events go on after the end (an idle-timeout warning), so use the last *end* event
        ended = [e for e in events if e.reason in self._alternatives("end_reasons") and e.time]
        pulling = False
        if (
            state in (State.WAITING, State.STARTING)
            and last_bound is not None
            and not any(t >= last_bound for t in started)
        ):
            # a first download of a large image is slow, not stuck: the node is working
            pulls = [
                e.time for e in events if e.reason in self._alternatives("pull_reasons") and e.time
            ]
            done = [
                e.time
                for e in events
                if e.reason in self._alternatives("pulled_reasons") and e.time
            ]
            pulling = (
                bool(pulls) and pulls[-1] >= last_bound and not any(t >= pulls[-1] for t in done)
            )
            if pulling:
                state = State.STARTING
            if (self.now() - last_bound).total_seconds() > (
                IMAGE_PULL_S if pulling else STUCK_START_S
            ):
                state = State.STUCK_STARTING
        # between re-creations a crashing job reads Pending again (seen 2026-10-20): not waiting
        if state in (State.RUNNING, State.WAITING, State.STARTING) and restarts > 0:
            state = State.RESTARTING
        gpu_devices, gpu_fraction = self._gpu(data)

        waiting = None
        if state is State.WAITING:
            # Only scheduling events explain a wait; "Created pod" and the like do not
            sched = [e for e in events if e.reason in self._alternatives("scheduling_reasons")]
            latest = sched[-1] if sched else None
            template = self.dialect.waiting_reasons.get(str(latest.reason)) if latest else None
            plain_wait = "Waiting for a free GPU" if gpu_devices else "Waiting to start"
            if template:
                waiting = template
            elif latest and latest.message:
                waiting = f"{plain_wait} (the scheduler says: {latest.message[:MESSAGE_CHARS]})"
            else:
                waiting = plain_wait

        if state is State.STARTING and pulling:
            waiting = "Starting: downloading its container image"

        error = None
        if state is State.FAILED:
            reasons = [e.reason for e in events if e.reason]
            note = next(
                (
                    self.dialect.state_notes[r]
                    for r in reversed(reasons)
                    if r in self.dialect.state_notes
                ),
                None,
            )
            message = f(data, "phase_message")
            error = (
                note.format(pods=len(parts))
                if note
                else (str(message)[:MESSAGE_CHARS] if message else None)
            )

        gpu = gpu_devices * (gpu_fraction or 1.0)
        gpu_hours, whole = self._gpu_hours(data, gpu_devices, gpu_fraction, state)
        job = Job(
            site=self.site.site,
            id=name,
            name=name,
            project=f(data, "project") or project,
            user=f(data, "submitted_by"),
            kind="workspace" if kind == "workspace" else "job",
            state=state,
            raw_state=raw,
            reason=(
                ended[-1].reason
                if ended and state in ENDED
                else events[-1].reason
                if events
                else None
            ),
            waiting_plain=waiting,
            error=error,
            node=node,
            restarts=restarts,
            submitted_at=_time(f(data, "created")),
            started_at=bound[0] if bound else None,
            ended_at=(ended[-1].time if ended else None) if state in ENDED else None,
            resources=Resources(
                gpu=gpu,
                cpu=_number(f(data, "cpu_requested")),
                memory_bytes=_memory(f(data, "memory_requested")),
            ),
            gpu_hours=gpu_hours,
            extra={"gpu_hours_whole": whole, "pods": len(parts)}
            if whole is not None
            else {"pods": len(parts)},
        )
        return JobDetail(job=job, parts=parts, events=events)

    def _gpu(self, data: Mapping[str, Any]) -> tuple[int, float | None]:
        try:
            devices, fraction, *_ = ledger.find_gpu(data)
        except ledger.Refused:  # requested no GPU: CPU-only
            return 0, None
        except ledger.LedgerError:
            return 0, None
        return int(devices), fraction

    def _gpu_hours(
        self, data: Mapping[str, Any], devices: int, fraction: float | None, state: State
    ) -> tuple[float | None, float | None]:
        """GPU-hours as a fraction, and as whole GPUs: whether a fraction is billed as a
        fraction is not confirmed (spike S-6), so both are kept."""
        if devices == 0:
            return 0.0, 0.0
        try:
            window = ledger.runai_window(dict(data), now=self.now())
        except ledger.LedgerError:
            return (0.0, 0.0) if state is State.WAITING else (None, None)
        hours = window["seconds"] / 3600
        return round(devices * (fraction or 1.0) * hours, 6), round(devices * hours, 6)

    def logs(self, job_id: str, tail: int | None = None) -> LogText:
        last = ""
        for project in self.projects():
            argv = (
                self.dialect.command("logs_tail", job=job_id, project=project, tail=tail)
                if tail
                else self.dialect.command("logs_all", job=job_id, project=project)
            )
            for attempt in range(self.LOG_RETRIES + 1):
                result = self._run(argv)
                if result.ok:
                    return LogText(text=result.stdout, truncated=tail is not None)
                last = _error_text(result)
                if not self._matches("not_ready", result.stderr + result.stdout):
                    break
                if attempt < self.LOG_RETRIES:
                    time.sleep(self.LOG_RETRY_S)
            if not self._matches("not_found", last):
                break
        raise AdapterError(f"cannot read the logs of {job_id}: {last}")

    def sample_gpu(self, job_id: str) -> JobMetricsPayload:
        project = self._project_of(job_id)
        result = self._run(self.dialect.command("gpu_sample", job=job_id, project=project))
        if not result.ok:
            raise AdapterError(f"cannot sample the GPUs of {job_id}: {_error_text(result)}")
        rows = []
        for line in result.stdout.splitlines():
            cols = [c.strip() for c in line.split(",")]
            try:
                rows.append([float(c) if c not in ("[N/A]", "N/A") else 0.0 for c in cols[:4]])
            except ValueError:
                continue
        if not rows:
            raise AdapterError(f"{job_id} reported no GPUs")
        mib = 1024 * 1024
        return JobMetricsPayload(
            origin="nvidia-smi",
            gpu_count=len(rows),
            gpu_util_pct=sum(r[0] for r in rows) / len(rows),
            gpu_mem_used_bytes=int(sum(r[1] for r in rows) * mib),
            gpu_mem_total_bytes=int(sum(r[2] for r in rows) * mib),
            power_w=sum(r[3] for r in rows),
        )

    def sample_top(self, job_id: str) -> str:
        if "top_sample" not in self.dialect.commands:
            raise NotSupported("this Run:ai version's dialect has no process sample")
        project = self._project_of(job_id)
        result = self._run(self.dialect.command("top_sample", job=job_id, project=project))
        if not result.ok:
            raise AdapterError(f"cannot read the processes of {job_id}: {_error_text(result)}")
        return result.stdout

    def signal_process(self, job_id: str, pid: str, signal: str = "TERM") -> None:
        if "signal_process" not in self.dialect.commands:
            raise NotSupported("this Run:ai version's dialect can't signal a job's processes")
        if not pid.isdigit() or not signal.isalnum():
            raise AdapterError(f"not a process id and signal: {pid!r} {signal!r}")
        project = self._project_of(job_id)
        cmd = self.dialect.command(
            "signal_process", job=job_id, project=project, pid=pid, signal=signal
        )
        result = self._run(cmd)
        if not result.ok:
            raise AdapterError(f"cannot signal process {pid} in {job_id}: {_error_text(result)}")

    def project_usage(self) -> list[ProjectUsage]:
        """Each configured project's GPU quota, what it has in use now (summed over node pools)
        and Run:ai's own 24 h, 7 d and 30 d averages. The whole project's, colleagues
        included. A researcher can't list nodes or node pools, so free GPUs aren't known."""
        self.require("can_read_quota", "project quotas")
        wanted = set(self.projects())
        out: list[ProjectUsage] = []
        for item in (
            self._field(self._json(self.dialect.command("project_usage")), "usage_items") or []
        ):
            name = self._field(item, "usage_name")
            if name not in wanted:
                continue
            pools = self._field(item, "usage_pools") or []
            used = {"gpu": 0.0, "cpu": 0.0, "memory": 0.0}
            for pool in pools:
                for key in used:
                    used[key] += _number((pool.get("allocated") or {}).get(key)) or 0.0
            overtime = self._field(item, "usage_overtime") or {}
            averages = [
                UsageAverage(
                    period=period,
                    gpu_allocated=_number(d.get("averageGpuAllocation")),
                    gpu_busy_pct=_number(d.get("averageGpuUtilization")),
                    gpu_memory_pct=_number(d.get("averageGpuMemoryUtilization")),
                )
                for period, key in (
                    ("24h", "range24hData"),
                    ("7d", "range7dData"),
                    ("30d", "range30dData"),
                )
                if isinstance(d := overtime.get(key), dict)
            ]
            out.append(
                ProjectUsage(
                    project=str(name),
                    gpu_quota=_number(self._field(item, "usage_quota")),
                    gpu_in_use=used["gpu"] if pools else None,
                    cpu_cores_in_use=used["cpu"] / 1000 if pools else None,
                    memory_bytes_in_use=int(used["memory"] * 1_000_000) if pools else None,
                    averages=averages,
                )
            )
        return out

    def _project_of(self, job_id: str) -> str:
        projects = self.projects()
        if len(projects) == 1:
            return projects[0]
        return self.describe(job_id).job.project or projects[0]

    # Acting (WP2.1)

    def validate_extension(self, block: Mapping[str, Any]) -> dict[str, Any]:
        checked = super().validate_extension(block)
        project = checked.get("project")
        if project and project not in self.projects():
            raise SpecRefused(
                f"extensions.runai.project: {project!r} is not one of your projects in the site "
                f"config ({', '.join(self.projects())})"
            )
        return checked

    def submit(self, spec: JobSpec, *, dry_run: bool = False) -> str:
        """Submit a training; its name is its id. With ``dry_run``, check the spec and return
        the command instead."""
        self.require("can_submit", "submitting jobs")
        argv = self.submit_command(spec)
        if dry_run:
            return shlex.join(argv)
        result = self._run(argv, timeout=120)
        if not result.ok:
            if "at most 10000 characters" in result.stdout + result.stderr:
                raise SpecRefused(_too_big(None))
            raise AdapterError(f"Run:ai did not accept {spec.name}: {_error_text(result)}")
        return spec.name

    def submit_command(self, spec: JobSpec) -> list[str]:
        ext = self.validate_extension(spec.extensions.get(self.family, {}))
        image = ext.get("image")
        if not image:
            raise SpecRefused(
                "extensions.runai.image: say which container image to run, such as "
                "nvcr.io/nvidia/pytorch:25.06-py3"
            )
        project = ext.get("project") or self.projects()[0]
        gpu = resolve_gpu(spec, self.site)
        argv = self.dialect.command("submit", job=spec.name, project=project, image=image)
        if gpu >= 1:
            if gpu != int(gpu):
                raise SpecRefused("ask for whole GPUs, or for a fraction of one, such as 0.5")
            argv += ["--gpu-devices-request", str(int(gpu))]
        elif gpu > 0:
            if not self.capabilities.supports_fractions:
                raise SpecRefused(f"{self.site.display_name} takes whole GPUs only")
            argv += ["--gpu-portion-request", f"{gpu:g}"]
        known = [t.name for t in self.site.gpu_types]
        if spec.gpu_type and known and spec.gpu_type.upper() not in (k.upper() for k in known):
            raise SpecRefused(
                f"gpu_type {spec.gpu_type!r}: {self.site.display_name} has {', '.join(known)}"
            )
        if spec.cpu:
            argv += ["--cpu-core-request", f"{spec.cpu:g}"]
        if spec.memory:
            argv += ["--cpu-memory-request", f"{(memory_bytes(spec.memory) or 0) // 1_000_000}M"]
        if ext.get("large_shm", gpu > 0):
            argv.append("--large-shm")
        pools = ext.get("node_pool") or []
        for pool in [pools] if isinstance(pools, str) else pools:
            argv += ["--node-pools", pool]
        for node in ext.get("exclude_nodes") or []:
            argv += ["--exclude-node", node]
        if spec.preemptible is not None:
            argv += ["--preemptibility", "preemptible" if spec.preemptible else "non-preemptible"]
        st = self.site.storage
        if st.claim and st.mount:
            argv += ["--existing-pvc", f"claimname={st.claim},path={st.mount}"]
        for key, value in {**st.env(), **spec.env}.items():
            argv += ["-e", f"{key}={value}"]
        for key, value in spec.labels.items():
            argv += ["--label", f"{key}={value}"]
        argv += self.extension_flags(ext)
        workdir = expand(spec.workdir, st.env()) if spec.workdir else None
        wrapper = _job_wrapper(spec.command, workdir)
        if len(wrapper) > COMMAND_LIMIT:
            raise SpecRefused(_too_big(len(wrapper)))
        return [*argv, "--command", "--", "bash", "-c", wrapper]

    def stop(self, job_id: str) -> State:
        """Suspend a training or a workspace: its GPUs are freed, the workload stays."""
        self.require("can_stop", "stopping jobs")
        kind, project = self._locate(job_id)
        command = "suspend_training" if kind == "job" else "suspend_workspace"
        self._act(command, job_id, project)
        return State.SUSPENDED

    def extension_from_record(self, record: Mapping[str, Any]) -> dict[str, Any]:
        """The image by its digest, when the run record has a full reference (repo@sha256:...)."""
        digest = record.get("image_digest")
        return {"image": str(digest)} if digest and "@" in str(digest) else {}

    def suspend(self, job_id: str) -> State:
        self.require("has_workspaces", "suspending workspaces")
        kind, project = self._locate(job_id)
        if kind != "workspace":
            raise NotSupported(f"{job_id} is a training, not a workspace: stop it instead")
        self._act("suspend_workspace", job_id, project)
        return State.SUSPENDED

    def _act(self, command: str, job_id: str, project: str) -> None:
        """Suspend it, waiting up to a minute while Run:ai is still creating it: 2.26 refuses a
        suspend for the first seconds after a submit (seen live 2026-12-16)."""
        argv = self.dialect.command(command, job=job_id, project=project)
        for attempt in range(self.STOP_RETRIES + 1):
            result = self._run(argv)
            if result.ok:
                return
            if not self._matches("stop_too_soon", result.stderr + result.stdout):
                break
            if attempt < self.STOP_RETRIES:
                time.sleep(self.STOP_RETRY_S)
        raise AdapterError(f"Run:ai did not suspend {job_id}: {_error_text(result)}")

    def _locate(self, job_id: str) -> tuple[str, str]:
        """(``job`` or ``workspace``, project) of a workload, from the lists."""
        for project in self.projects():
            for kind, command in (("job", "list_trainings"), ("workspace", "list_workspaces")):
                items = self._list_items(self._json(self.dialect.command(command, project=project)))
                if any(self._field(i, "list_name") == job_id for i in items):
                    return kind, project
        raise AdapterError(f"no workload {job_id} in {', '.join(self.projects())}")

    # Throwaway checks

    CHECK_POLL_S: ClassVar[float] = 5.0

    def check_command(self, script: str, name: str) -> list[str]:
        """The submit command for a check, refused if it is too long for Run:ai."""
        if not self.site.scheduler.free_cpu_jobs:
            raise NotSupported(
                f"{self.site.display_name}'s config doesn't say CPU-only jobs are free "
                "(scheduler.free_cpu_jobs), so no throwaway check job is started"
            )
        image = self.site.scheduler.check_image
        if not image:
            raise NotSupported(
                "no image for throwaway checks: set scheduler.check_image in the site config"
            )
        argv = self.dialect.command(
            "submit_check", job=name, project=self.projects()[0], image=image
        )
        st = self.site.storage
        if st.claim and st.mount:
            argv += ["--existing-pvc", f"claimname={st.claim},path={st.mount}"]
        for key, value in st.env().items():
            argv += ["-e", f"{key}={value}"]
        wrapper = _wrapper(script)
        if len(wrapper) > COMMAND_LIMIT:
            raise AdapterError(
                f"the check is {len(wrapper)} characters once encoded; Run:ai takes at most "
                "10,000: put the code on shared storage first"
            )
        return [*argv, "--command", "--", "bash", "-c", wrapper]

    def run_throwaway_check(
        self, script: str, timeout: float, *, purpose: str = "check"
    ) -> ThrowawayResult:
        """Run a bash script in a free CPU-only training; wait for it and read its output.

        A job that hasn't finished by ``timeout`` is left in place (deleting is the
        researcher's call); the result says so and names it.
        """
        name = check_name(purpose)
        project = self.projects()[0]
        result = self._run(self.check_command(script, name), timeout=120)
        if not result.ok:
            raise AdapterError(f"the check job was not accepted: {_error_text(result)}")
        deadline = time.monotonic() + timeout
        phase = None
        while time.monotonic() < deadline:
            phase = self._check_phase(name, project)
            if phase is not None and self._state(phase, "job") in ENDED:
                break
            time.sleep(self.CHECK_POLL_S)
        else:
            return ThrowawayResult(
                exit_code=-1,
                output=f"{name} had not finished after {timeout:.0f} s (phase: {phase or '?'})",
                timed_out=True,
                name=name,
            )
        text = self.logs(name).text
        lines = text.splitlines()
        code = -1
        for i in range(len(lines) - 1, -1, -1):
            if lines[i].startswith(EXIT_MARK):
                with contextlib.suppress(ValueError):
                    code = int(lines[i][len(EXIT_MARK) :].strip())
                lines = lines[:i]
                break
        output = "\n".join(lines) + ("\n" if lines else "")
        return ThrowawayResult(exit_code=code, output=output, name=name)

    def _check_phase(self, name: str, project: str) -> str | None:
        for item in self._list_items(
            self._json(self.dialect.command("check_status", project=project))
        ):
            if self._field(item, "list_name") == name:
                phase = self._field(item, "list_phase")
                return str(phase) if phase is not None else None
        return None

    # Recording and replaying (WP2.7: adapting to a changed cluster)

    RECORD_DESCRIBES: ClassVar[int] = 8

    def record(self) -> Recording:
        """The fixed read-only commands, raw, in the layout ``replay_stub`` answers from.
        Nothing that acts and no logs (they can hold research data); describes of the
        researcher's own workloads only, one per phase first, then the newest."""
        d, rec = self.dialect, Recording(projects=self.projects())

        def get(path: str, argv: list[str]) -> str | None:
            result = self.conn().run(argv, timeout=60)
            if not result.ok:
                self._raise_for_connection(result)
                rec.files[path + ".err"] = result.stderr + result.stdout
                rec.notes.append(f"`{shlex.join(argv)}` failed: {_error_text(result)}")
                return None
            rec.files[path] = result.stdout
            return result.stdout

        get("version.txt", d.command("version"))
        who = get("whoami.txt", d.command("whoami")) or ""
        m = re.search(d.fields.get("whoami_user", r"(\S+@\S+)"), who)
        me = rec.me = m.group(1) if m else None
        visible = _project_names(get("projects.txt", d.command("projects")) or "")
        if "project_usage" in d.commands:
            get("project_list.json", d.command("project_usage"))
        project = rec.projects[0]
        items: list[tuple[str, Mapping[str, Any]]] = []
        for kind, command, path in (
            ("job", "list_trainings", "training_list.json"),
            ("workspace", "list_workspaces", "workspace_list.json"),
        ):
            text = (get(path, d.command(command, project=project)) or "").strip()
            try:
                listed = self._list_items(json.loads(text)) if text not in ("", "null") else []
            except (json.JSONDecodeError, AdapterError) as exc:
                rec.notes.append(f"{path}: not read with the {d.name} dialect ({exc})")
                listed = []
            items += [(kind, item) for item in listed]

        def name(item: Mapping[str, Any]) -> str | None:
            found = self._field(item, "list_name") or item.get("name") or item.get("workloadName")
            return str(found) if found else None

        users = {str(u) for _, i in items if (u := self._field(i, "list_user"))}
        newest = sorted(
            (ki for ki in items if name(ki[1]) and self._field(ki[1], "list_user") in (None, me)),
            key=lambda ki: str(self._field(ki[1], "list_created") or ""),
            reverse=True,
        )
        chosen, phases = [], set()
        for ki in newest:
            if self._field(ki[1], "list_phase") not in phases:
                phases.add(self._field(ki[1], "list_phase"))
                chosen.append(ki)
        chosen += [ki for ki in newest if ki not in chosen]
        for kind, item in chosen[: self.RECORD_DESCRIBES]:
            n = str(name(item))
            command = "describe_training" if kind == "job" else "describe_workspace"
            get(f"describe/{n}.json", d.command(command, job=n, project=project))
        rec.names = {
            "user": sorted(users),
            "project": list(dict.fromkeys([*rec.projects, *visible])),
            "workload": sorted({w for _, i in items if (w := name(i))}),
        }
        return rec

    def replaying(self, recordings: Path, state: Path, projects: Sequence[str]) -> RunaiAdapter:
        """This adapter answering from recordings instead of the cluster (``replay_stub``)."""
        from hpcnav.adapters.runai import replay_stub

        bin_dir = state / "bin"
        replay_stub.install_shim(bin_dir, recordings, state)
        scheduler = self.site.scheduler.model_copy(
            update={
                "connection": "local_cli",
                "cli_paths": [str(bin_dir)],
                "version": None,
                "projects": list(projects) or self.site.scheduler.projects,
            }
        )
        site = self.site.model_copy(update={"scheduler": scheduler})
        return RunaiAdapter(site, LocalCli([str(bin_dir)]), now=self.now)


class _NotFound(AdapterError):
    pass


def check_name(purpose: str) -> str:
    """``hpcnav-<purpose>-<time>-<random>``: unique, and recognisably HPC Navigator's own."""
    return f"{CHECK_PREFIX}{purpose}-{time.strftime('%H%M%S')}-{os.getpid() % 1000:03d}" + (
        f"{secrets.randbelow(1000):03d}"
    )


def _wrapper(script: str) -> str:
    """The pod side, one line: decode the script, run it with bash, print its exit code, and
    exit 0 whatever happened, so Run:ai never re-creates the pod. No backslashes and no single
    quotes, which don't survive the way into the pod unchanged."""
    b64 = base64.b64encode(script.encode()).decode()
    return (
        'f=$(mktemp "${TMPDIR:-/tmp}/hpcnav.XXXXXX") || f=/tmp/hpcnav.$$; '
        f'printf %s {b64} | base64 -d >"$f" || '
        '{ echo "[hpcnav] cannot decode the check: no base64 in the image?"; '
        'echo "[hpcnav] exit 125"; exit 0; }; '
        'cd "${WORKDIR:-/tmp}" 2>/dev/null || true; '
        'bash "$f"; rc=$?; rm -f "$f"; echo "[hpcnav] exit $rc"; exit 0'
    )


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


@cache
def _packed_wrapper() -> str:
    """``hpcnav-run`` without its comments and indentation, gzipped and base64-encoded: about
    6,500 characters, so it fits in a submitted command with room for the job's own. A trailing
    comment is one after two spaces; the wrapper has no "  # " inside a string."""
    lines = wrapper_script().read_text(encoding="utf-8").splitlines()
    kept = lines[:1] + [
        re.sub(r"\s{2,}# .*$", "", ln.strip())
        for ln in lines[1:]
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    return base64.b64encode(gzip.compress(("\n".join(kept) + "\n").encode(), 9, mtime=0)).decode()


def _job_wrapper(command: Sequence[str], workdir: str | None) -> str:
    """The pod side of a submitted job, one line, with no backslashes or single quotes (as for
    checks). It decodes each argument (encoded as "x<arg>", so an empty one survives), unpacks
    ``hpcnav-run`` onto PATH when the command runs under it, goes to the work folder and
    replaces itself with the command. The work folder is made if it isn't there yet (a new
    template's usually isn't). A setup failure exits 1, so the job reads as failed."""
    w = 'd=$(mktemp -d "${TMPDIR:-/tmp}/hpcnav.XXXXXX") || { d=/tmp/hpcnav.$$; mkdir -p "$d"; }; '
    if command[0] == "hpcnav-run":
        w += (
            f'printf %s {_packed_wrapper()} | base64 -d | gunzip >"$d/hpcnav-run" && '
            'chmod +x "$d/hpcnav-run" || '
            '{ echo "[hpcnav] cannot unpack hpcnav-run: no base64 or gunzip in the image?"; '
            'exit 1; }; export PATH="$d:$PATH"; '
        )
    args = " ".join(_b64("x" + a) for a in command)
    w += (
        f'a=(); for x in {args}; do v=$(printf %s "$x" | base64 -d; echo .); v=${{v%.}}; '
        'a+=("${v#x}"); done; '
    )
    if workdir:
        w += (
            f'w=$(printf %s {_b64(workdir)} | base64 -d); mkdir -p "$w" && cd "$w" || '
            '{ echo "[hpcnav] cannot make or go to the job folder (workdir)"; exit 1; }; '
        )
    else:
        w += 'cd "${WORKDIR:-.}" 2>/dev/null || true; '
    return w + 'exec "${a[@]}"'


def _too_big(size: int | None) -> str:
    packed = f" and this job's is {size:,} once packed" if size else ""
    return (
        f"Run:ai takes a submitted command of at most 10,000 characters{packed}. Put the code on "
        "the PVC first (a git clone inside a job, Globus, or pvc_sync_code.sh) and run it from "
        "there, such as command: [bash, $WORKDIR/myproject/train.sh]"
    )


def _project_names(text: str) -> list[str]:
    """The names in ``runai project list``'s table (its first column)."""
    return [
        line.split()[0]
        for line in text.splitlines()[1:]
        if line.split() and line.split()[0][0].isalnum()
    ]


def _error_text(result: CommandResult) -> str:
    """What a failed command said, all of it: Run:ai puts the reason after its first line (a
    policy refusal names the field on 2026-11-10, which showing only the first line hid)."""
    text = "\n".join(t.strip() for t in (result.stderr, result.stdout) if t and t.strip())
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " ".join(lines)[:2000] if lines else f"exit code {result.returncode}"


def _time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt: datetime = ledger.parse_iso(value)
    except ledger.LedgerError:
        return None
    return dt


def _number(value: Any) -> float | None:
    if isinstance(value, dict):
        value = value.get("requested", value.get("request"))
    n = ledger.as_number(value)
    return float(n) if n is not None else None


def _memory(value: Any) -> int | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return memory_bytes(value.strip())
    except SpecRefused:
        return None
