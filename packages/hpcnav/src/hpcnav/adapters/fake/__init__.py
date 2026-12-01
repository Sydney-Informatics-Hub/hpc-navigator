"""The ``fake`` adapter: a worked example for anyone writing an adapter, the engine of
``hpcnav demo``, and the partner the shared contract suite runs against (§5A.8).

It drives ``slurm_stub.py`` (fake ``squeue``, ``sacct``, ``sbatch`` ...) through a connection and
a dialect file, exactly as a real adapter drives a real scheduler. Read it top to bottom:

1. ``version()`` asks the scheduler its version and picks a dialect (``dialects/*.yaml``).
2. ``list_jobs()`` and ``describe()`` run dialect commands, read fields by their dialect paths,
   and build neutral ``Job`` models: a neutral state, a plain sentence, GPU-hours.
3. ``submit()`` turns a neutral job spec plus its ``extensions.fake`` block into a command.
4. Everything goes through ``self.conn().run(...)``, never a subprocess of its own.
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

from hpcnav.adapters.base import AdapterError, Capabilities, NotSupported, SpecRefused
from hpcnav.connect import CommandResult, Connection
from hpcnav.dialects import DialectAdapter, get_path
from hpcnav.events.models import JobMetricsPayload
from hpcnav.jobs import (
    Job,
    JobDetail,
    JobPart,
    LogText,
    ProjectUsage,
    Resources,
    SchedulerEvent,
    StorageUsage,
    ThrowawayResult,
)
from hpcnav.jobspec import JobSpec, memory_bytes
from hpcnav.site.config import SiteConfig
from hpcnav.states import STUCK_START_S, State

HERE = Path(__file__).resolve().parent
VERSION_COMMAND = ["scontrol", "--version"]
HISTORY_DAYS = 7


class FakeAdapter(DialectAdapter):
    family: ClassVar[str] = "fake"
    dialect_folder: ClassVar[Path] = HERE / "dialects"
    acting_commands: ClassVar[Mapping[str, str]] = {
        "submit": "sbatch",
        "cancel": "scancel",
        "check": "bash",
    }
    reserved_flags: ClassVar[frozenset[str]] = frozenset(
        {"--job-name", "--gres", "--cpus-per-task", "--mem", "--time", "--signal", "--chdir"}
        | {"--partition", "--account", "--export", "--wrap"}
    )
    default_capabilities: ClassVar[Capabilities] = Capabilities(
        can_list=True,
        can_read_logs=True,
        can_sample_gpu=True,
        can_submit=True,
        can_stop=True,
        can_run_checks=True,
        can_read_storage=True,
        can_read_quota=True,
    )
    extension_schema: ClassVar[Path | None] = HERE / "extension.schema.json"

    def __init__(self, site: SiteConfig, connection: Connection | None, **kwargs: Any) -> None:
        # Until the real version is asked for, the dialect is the one the site config expects
        super().__init__(site, connection, **kwargs)

    def _run(self, argv: Sequence[str], *, timeout: float = 60) -> CommandResult:
        result = self.conn().run(argv, timeout=timeout)
        if result.timed_out:
            raise AdapterError(f"{argv[0]} did not answer within {timeout:.0f} s")
        return result

    def _json(self, argv: Sequence[str]) -> Any:
        result = self._run(argv)
        if not result.ok:
            raise AdapterError(
                f"{shlex.join(argv)} failed: {result.stderr.strip() or result.returncode}"
            )
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise AdapterError(f"{argv[0]} did not return JSON: {exc}") from exc

    # 1. Version and dialect

    def version(self) -> str:
        result = self._run(VERSION_COMMAND, timeout=30)
        m = re.search(r"(\d+\.\d+(?:\.\d+)?)", result.stdout)
        if not result.ok or not m:
            raise AdapterError(f"cannot read the version from {shlex.join(VERSION_COMMAND)}")
        self._pick(m.group(1))
        return m.group(1)

    # 2. Reading jobs

    def list_jobs(self, project: str | None = None) -> list[Job]:
        d = self.dialect
        since = int((self.now() - timedelta(days=HISTORY_DAYS)).timestamp())
        history = get_path(self._json(d.command("accounting", since=since)), d.fields["jobs"]) or []
        queue_cmd = d.command("queue_for", project=project) if project else d.command("queue")
        live = {
            str(r["job_id"]): r for r in get_path(self._json(queue_cmd), d.fields["jobs"]) or []
        }
        jobs = [self._job(row, live.get(str(get_path(row, d.fields["id"])))) for row in history]
        return [j for j in jobs if project is None or j.project == project]

    def describe(self, job_id: str) -> JobDetail:
        d = self.dialect
        rows = get_path(self._json(d.command("one_job", job=job_id)), d.fields["jobs"]) or []
        if not rows:
            raise AdapterError(f"no job {job_id} at {self.site.site}")
        row = rows[0]
        live = None
        if self.dialect.state(get_path(row, d.fields["state"])) not in (
            State.FINISHED,
            State.FAILED,
            State.STOPPED,
        ):
            queue = get_path(self._json(d.command("queue")), d.fields["jobs"]) or []
            live = next((r for r in queue if str(r["job_id"]) == job_id), None)
        job = self._job(row, live)
        parts = [
            JobPart(
                name=str(get_path(step, "step.id")),
                kind="step",
                raw_state=(get_path(step, "state") or [None])[0],
                node=get_path(step, "nodes.range") or None,
                started_at=_time(get_path(step, "time.start")),
                ended_at=_time(get_path(step, "time.end")),
                exit_code=_number(get_path(step, "exit_code.return_code")),
            )
            for step in get_path(row, d.fields["steps"]) or []
        ]
        events = [
            SchedulerEvent(time=t, reason=reason)
            for t, reason in (
                (job.submitted_at, "Submitted"),
                (job.started_at, "Started"),
                (job.ended_at, "Ended"),
            )
            if t is not None
        ]
        return JobDetail(job=job, parts=parts, events=events)

    def _job(self, row: Mapping[str, Any], live: Mapping[str, Any] | None) -> Job:
        d, f = self.dialect, self.dialect.fields
        raw = get_path(row, f["state"])
        state = d.state(raw)
        if raw is None:
            self.drift.field_missing("state", row)
        elif str(raw) not in d.states:
            self.drift.state_unknown(str(raw))
        reason = (live or {}).get(f["queue_reason"]) or get_path(row, f["reason"])
        restarts = int((live or {}).get(f["queue_restarts"]) or get_path(row, f["restarts"]) or 0)
        submitted, started, ended = (
            _time(get_path(row, f[k])) for k in ("submitted", "started", "ended")
        )
        requested = _tres(get_path(row, f["requested"]))
        allocated = _tres(get_path(row, f["allocated"]))
        gpu = requested.get("gpu", 0.0)
        gpu_type = next((k.split(":", 1)[1] for k in requested if k.startswith("gpu:")), None)

        if (
            state is State.STARTING
            and started
            and (self.now() - started).total_seconds() > STUCK_START_S
        ):
            state = State.STUCK_STARTING
        if state is State.RUNNING and restarts > 0:
            state = State.RESTARTING
        waiting = None
        if state is State.WAITING:
            gpu_words = (
                _with_article(gpu_type.upper()) if gpu_type else ("a GPU" if gpu else "a free slot")
            )
            template = d.waiting_reasons.get(str(reason))
            waiting = (
                template.format(gpu=gpu_words)
                if template
                else f"Waiting (the scheduler says {reason})"
            )
        exit_code = _number(get_path(row, f["exit_code"]))
        error = d.state_notes.get(str(raw)) or (f"exit code {exit_code}" if exit_code else None)

        gpu_hours = None
        if started is not None:
            elapsed = ((ended or self.now()) - started).total_seconds()
            gpu_hours = round(allocated.get("gpu", 0.0) * elapsed / 3600, 6)

        node = get_path(row, f["node"]) or None
        return Job(
            site=self.site.site,
            id=str(get_path(row, f["id"])),
            name=str(get_path(row, f["name"])),
            project=get_path(row, f["project"]),
            user=get_path(row, f["user"]),
            state=state,
            raw_state=raw,
            reason=None if reason in (None, "None") else str(reason),
            waiting_plain=waiting,
            error=error if state is State.FAILED else None,
            node=node,
            restarts=restarts,
            submitted_at=submitted,
            started_at=started,
            ended_at=ended,
            resources=Resources(
                gpu=gpu,
                gpu_type=gpu_type,
                cpu=requested.get("cpu"),
                memory_bytes=int(requested["mem"] * 1024 * 1024) if "mem" in requested else None,
            ),
            gpu_hours=gpu_hours,
            exit_code=exit_code,
        )

    def logs(self, job_id: str, tail: int | None = None) -> LogText:
        d = self.dialect
        path = get_path(self._json(d.command("show_job", job=job_id)), d.fields["stdout"])
        if not path:
            return LogText(text="")
        cmd = (
            d.command("log_tail", tail=tail, path=path) if tail else d.command("log_all", path=path)
        )
        result = self._run(cmd)
        if not result.ok:
            return LogText(text="")
        return LogText(text=result.stdout, truncated=tail is not None)

    def sample_gpu(self, job_id: str) -> JobMetricsPayload:
        result = self._run(self.dialect.command("gpu_sample", job=job_id))
        if not result.ok:
            raise AdapterError(f"cannot sample the GPUs of job {job_id}: {result.stderr.strip()}")
        rows = [
            [float(x) for x in line.split(",")]
            for line in result.stdout.splitlines()
            if line.strip()
        ]
        if not rows:
            raise AdapterError(f"job {job_id} reported no GPUs")
        mib = 1024 * 1024
        return JobMetricsPayload(
            origin="nvidia-smi",
            gpu_count=len(rows),
            gpu_util_pct=sum(r[0] for r in rows) / len(rows),
            gpu_mem_used_bytes=int(sum(r[1] for r in rows) * mib),
            gpu_mem_total_bytes=int(sum(r[2] for r in rows) * mib),
            power_w=sum(r[3] for r in rows),
        )

    # 3. Acting

    def validate_extension(self, block: Mapping[str, Any]) -> dict[str, Any]:
        checked = super().validate_extension(block)
        return {"signal": "B:TERM@300", **checked}

    def submit(self, spec: JobSpec, *, dry_run: bool = False) -> str:
        ext = self.validate_extension(spec.extensions.get(self.family, {}))
        gpu = (
            spec.gpu
            if isinstance(spec.gpu, float | int)
            else self.site.gpu_presets.get(spec.gpu, -1)
        )
        if gpu < 0:
            raise SpecRefused(f"gpu preset {spec.gpu!r} is not defined for {self.site.site}")
        if gpu != int(gpu):
            raise SpecRefused(f"{self.site.site} has no GPU fractions; ask for whole GPUs")
        bad_env = [k for k, v in spec.env.items() if "," in v]
        if bad_env:
            raise SpecRefused(f"env values may not contain commas here: {', '.join(bad_env)}")
        argv = [*self.dialect.command("submit"), "--job-name", spec.name]
        if gpu:
            argv.append(
                f"--gres=gpu:{spec.gpu_type}:{int(gpu)}"
                if spec.gpu_type
                else f"--gres=gpu:{int(gpu)}"
            )
        if spec.cpu:
            argv += ["--cpus-per-task", str(int(spec.cpu))]
        if spec.memory:
            argv += ["--mem", f"{(memory_bytes(spec.memory) or 0) // 1_000_000}M"]
        argv += ["--time", ext.get("walltime") or _minutes(spec.expected_hours * 1.5)]
        argv += ["--signal", ext["signal"]]
        for key in ("partition", "account"):
            if ext.get(key):
                argv += [f"--{key}", ext[key]]
        if spec.workdir:
            argv += ["--chdir", spec.workdir]
        if spec.env:
            argv.append("--export=ALL," + ",".join(f"{k}={v}" for k, v in spec.env.items()))
        argv += self.extension_flags(ext)
        argv += ["--wrap", shlex.join(spec.command)]
        if dry_run:
            return shlex.join(argv)
        result = self._run(argv)
        if not result.ok or not result.stdout.strip().isdigit():
            raise AdapterError(f"submit failed: {result.stderr.strip() or result.stdout.strip()}")
        return result.stdout.strip()

    def stop(self, job_id: str) -> State:
        result = self._run(self.dialect.command("cancel", job=job_id))
        if not result.ok:
            raise AdapterError(f"cannot stop job {job_id}: {result.stderr.strip()}")
        return State.STOPPED

    # 4. Checks and storage

    def run_throwaway_check(
        self, script: str, timeout: float, *, purpose: str = "check"
    ) -> ThrowawayResult:
        result = self.conn().run(self.dialect.command("check", script=script), timeout=timeout)
        return ThrowawayResult(
            exit_code=result.returncode,
            output=result.stdout + result.stderr,
            timed_out=result.timed_out,
        )

    def project_usage(self) -> list[ProjectUsage]:
        """Each account's GPU limit (``GrpTRES``) and the GPUs its jobs hold now. Slurm keeps no
        averages of its own here."""
        result = self._run(self.dialect.command("gpu_limits"))
        if not result.ok:
            raise AdapterError(f"cannot read account limits: {result.stderr.strip()}")
        limits = {}
        for line in result.stdout.splitlines():
            account, _, tres = line.partition("|")
            m = re.search(r"gres/gpu=(\d+)", tres)
            if m:
                limits[account] = float(m.group(1))
        wanted = set(self.site.scheduler.projects) or set(limits)
        jobs = [j for j in self.list_jobs() if j.state in IN_USE]
        out = []
        for account in sorted(wanted):
            mine = [j for j in jobs if j.project == account]
            out.append(
                ProjectUsage(
                    project=account,
                    gpu_quota=limits.get(account),
                    gpu_in_use=sum(j.resources.gpu or 0 for j in mine),
                    cpu_cores_in_use=sum(j.resources.cpu or 0 for j in mine),
                    memory_bytes_in_use=sum(j.resources.memory_bytes or 0 for j in mine),
                    shared=False,
                )
            )
        return out

    def storage_usage(self, paths: Sequence[str]) -> list[StorageUsage]:
        out = []
        for path in paths:
            free = self._run(self.dialect.command("disk_free", path=path))
            used = self._run(self.dialect.command("disk_used", path=path))
            if not free.ok:
                raise NotSupported(f"cannot read free space for {path}: {free.stderr.strip()}")
            cols = free.stdout.splitlines()[-1].split()
            total, avail = int(cols[1]) * 1024, int(cols[3]) * 1024
            used_bytes = (
                int(used.stdout.split()[0]) * 1024 if used.ok and used.stdout.strip() else None
            )
            out.append(
                StorageUsage(path=path, used_bytes=used_bytes, free_bytes=avail, total_bytes=total)
            )
        return out


IN_USE = (State.RUNNING, State.RESTARTING, State.STARTING, State.STUCK_STARTING)


def _number(v: Any) -> int | None:
    """Slurm numbers come as plain ints or as {set, infinite, number}."""
    if isinstance(v, dict):
        return int(v["number"]) if v.get("set") else None
    return int(v) if isinstance(v, int | float) else None


def _time(v: Any) -> datetime | None:
    n = _number(v)
    return datetime.fromtimestamp(n, UTC) if n else None


def _tres(items: Any) -> dict[str, float]:
    """``[{type, name, count}]`` -> ``{"cpu": 4, "mem": 16000, "gpu": 1, "gpu:h200": 1}``."""
    out: dict[str, float] = {}
    for item in items or []:
        key = item.get("name") if item.get("type") == "gres" else item.get("type")
        if key:
            out[str(key)] = float(item.get("count") or 0)
    return out


def _with_article(name: str) -> str:
    """'an H200', 'an A100', 'a V100': letters read out by name take the article of their sound."""
    vowel_sound = name[:1] in "AEFHILMNORSX" if name[:1].isupper() else name[:1].lower() in "aeiou"
    return f"{'an' if vowel_sound else 'a'} {name}"


def _minutes(hours: float) -> str:
    return str(max(1, int(hours * 60 + 0.5)))
