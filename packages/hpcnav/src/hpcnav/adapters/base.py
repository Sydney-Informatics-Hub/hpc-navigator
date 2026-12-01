"""The scheduler adapter interface and capability flags (§5A.1). Contract: ``plugin_api = 1``.

Core code talks only to this. An adapter turns its scheduler's commands and output into the
neutral models in ``hpcnav.jobs``, reaching the cluster only through its ``Connection``.

Methods an adapter can't support raise ``NotSupported``; core checks the capability flags first,
so the dashboard and the commands hide what a cluster can't do instead of failing.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, Protocol, runtime_checkable

from jsonschema import Draft202012Validator

from hpcnav.connect import Connection
from hpcnav.events.models import JobMetricsPayload
from hpcnav.jobs import Job, JobDetail, LogText, ProjectUsage, StorageUsage, ThrowawayResult
from hpcnav.jobspec import JobSpec, SpecRefused
from hpcnav.plugins import PLUGIN_API
from hpcnav.site.config import SiteConfig
from hpcnav.states import State

__all__ = [
    "PLUGIN_API",
    "AdapterError",
    "BaseAdapter",
    "Capabilities",
    "DriftLog",
    "NotSupported",
    "Recording",
    "SchedulerAdapter",
    "SpecRefused",
]


class NotSupported(RuntimeError):
    """This scheduler (or this version of it, or this adapter) can't do that."""


class AdapterError(RuntimeError):
    """The scheduler answered in a way the adapter didn't expect."""


@dataclass(frozen=True)
class Capabilities:
    """What a cluster supports. Core checks these flags, never a scheduler name or version.

    Set from three places, later ones winning: the adapter's defaults, the dialect for the
    detected version, and the site config.
    """

    can_list: bool = False
    """Queue state: list and describe jobs."""
    can_read_logs: bool = False
    can_sample_gpu: bool = False
    can_submit: bool = False
    can_stop: bool = False
    can_run_checks: bool = False
    """Run a throwaway check (a free CPU job, or a command on a login node)."""
    can_read_storage: bool = False
    can_read_quota: bool = False
    """A project's GPU quota and what the project has in use now."""
    supports_fractions: bool = False
    has_rest_metrics: bool = False
    needs_ssh: bool = False
    has_workspaces: bool = False
    has_walltime: bool = False
    free_cpu_jobs: bool = False
    stop_keeps_job: bool = False
    """Stopping keeps the job (suspended, and it can resume); whether its log stays readable is
    the scheduler's (a site pack quirk says so where it doesn't)."""

    @classmethod
    def names(cls) -> frozenset[str]:
        return frozenset(f.name for f in fields(cls))

    def with_flags(self, flags: Mapping[str, bool]) -> Capabilities:
        unknown = sorted(set(flags) - self.names())
        if unknown:
            raise AdapterError(f"unknown capability flags: {', '.join(unknown)}")
        bad = [k for k, v in flags.items() if not isinstance(v, bool)]
        if bad:
            raise AdapterError(f"capability flags must be true or false: {', '.join(bad)}")
        return replace(self, **dict(flags))

    def as_dict(self) -> dict[str, bool]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass
class DriftLog:
    """What an adapter met that its dialect doesn't know (WP2.7): a version without a dialect,
    a field no alternative finds, a raw state with no neutral one, a failed read no error
    pattern explains. ``hpcnav.adapt`` takes these, keeps them in the store and raises one
    "the cluster changed" alert. Neutral words only: the field key, the state, the error."""

    version: str | None = None
    """The detected version, while no dialect is made for it."""
    nearest: str | None = None
    """The dialect read with meanwhile."""
    fields: dict[str, list[str]] = field(default_factory=dict)
    """Field key -> the keys the object had instead (a sample)."""
    states: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)
    checked: bool = False
    """The version was read since the last take."""
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    MAX_ERRORS: ClassVar[int] = 5

    def version_seen(self, version: str | None, nearest: str | None) -> None:
        if version is None:
            return
        with self._lock:
            self.version, self.nearest = (version, nearest) if nearest else (None, None)
            self.checked = True

    def field_missing(self, key: str, obj: object) -> None:
        keys = sorted(str(k) for k in obj)[:12] if isinstance(obj, Mapping) else []
        with self._lock:
            self.fields.setdefault(key, keys)

    def state_unknown(self, raw: str) -> None:
        with self._lock:
            self.states.add(raw)

    def error_unmatched(self, text: str) -> None:
        line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:200]
        with self._lock:
            if line and line not in self.errors and len(self.errors) < self.MAX_ERRORS:
                self.errors.append(line)

    def take(self) -> dict[str, Any]:
        """What was met since the last take (the version as it stands now)."""
        with self._lock:
            out = {
                "version": {"detected": self.version, "nearest": self.nearest}
                if self.version
                else None,
                "fields": dict(self.fields),
                "states": sorted(self.states),
                "errors": list(self.errors),
                "version_checked": self.checked,
            }
            self.fields, self.states, self.errors, self.checked = {}, set(), [], False
        return out


@dataclass
class Recording:
    """Fresh output of an adapter's fixed read-only commands (``hpcnav site record``), before
    names are removed: ``files`` by the path the adapter's replay reads them from, and the
    ``names`` to hide by kind (``user``, ``project``, ``workload``, ``node``)."""

    files: dict[str, str] = field(default_factory=dict)
    names: dict[str, list[str]] = field(default_factory=dict)
    projects: list[str] = field(default_factory=list)
    me: str | None = None
    """The signed-in user, who becomes ``user@example.org``."""
    notes: list[str] = field(default_factory=list)
    """What couldn't be recorded, in words."""


@runtime_checkable
class SchedulerAdapter(Protocol):
    family: ClassVar[str]
    """The adapter family name it is registered under, e.g. ``fake``."""
    plugin_api: ClassVar[int]

    site: SiteConfig
    capabilities: Capabilities

    def version(self) -> str: ...
    def list_jobs(self, project: str | None = None) -> list[Job]: ...
    def describe(self, job_id: str) -> JobDetail: ...
    def logs(self, job_id: str, tail: int | None = None) -> LogText: ...
    def sample_gpu(self, job_id: str) -> JobMetricsPayload: ...
    def sample_top(self, job_id: str) -> str: ...

    def signal_process(self, job_id: str, pid: str, signal: str = "TERM") -> None: ...
    def submit(self, spec: JobSpec, *, dry_run: bool = False) -> str: ...
    def stop(self, job_id: str) -> State: ...
    def suspend(self, job_id: str) -> State: ...
    def extension_from_record(self, record: Mapping[str, Any]) -> dict[str, Any]: ...
    def run_throwaway_check(
        self, script: str, timeout: float, *, purpose: str = "check"
    ) -> ThrowawayResult: ...
    def storage_usage(self, paths: Sequence[str]) -> list[StorageUsage]: ...
    def project_usage(self) -> list[ProjectUsage]: ...
    def validate_extension(self, block: Mapping[str, Any]) -> dict[str, Any]: ...
    def estimate_gpu_hours(self, spec: JobSpec, gpu: float) -> float: ...


class BaseAdapter:
    """Defaults for adapters to build on: every operation is ``NotSupported`` until overridden.

    Subclasses set ``family``, ``default_capabilities`` and, if they take an extension block in
    job specs, ``extension_schema`` (a path to its JSON Schema, with ``additionalProperties:
    false`` so unknown keys are refused).
    """

    family: ClassVar[str] = ""
    plugin_api: ClassVar[int] = PLUGIN_API
    default_capabilities: ClassVar[Capabilities] = Capabilities()
    extension_schema: ClassVar[Path | None] = None
    reserved_flags: ClassVar[frozenset[str]] = frozenset()
    """Flags the adapter sets itself: an added extension key may not use them (WP2.7)."""

    def __init__(
        self,
        site: SiteConfig,
        connection: Connection | None,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.site = site
        self.connection = connection
        self.now = now or (lambda: datetime.now(UTC))
        caps = self.default_capabilities.with_flags(
            {
                "needs_ssh": site.scheduler.connection == "ssh",
                "free_cpu_jobs": site.scheduler.free_cpu_jobs,
            }
        )
        self.capabilities = caps
        self.drift = DriftLog()
        from hpcnav import localplugins
        from hpcnav.adapt.additions import extension_keys

        self.added_keys: dict[str, Any] = {
            **localplugins.extension_keys(self.family),
            **extension_keys(site.site),
        }
        """Extension keys the researcher added (WP2.7: data additions, and enabled local
        plugins, kept as data): key -> its schema and flag."""

    @property
    def source(self) -> str:
        """The ``source`` this adapter writes on events."""
        return f"{self.family}-adapter"

    def conn(self) -> Connection:
        if self.connection is None:
            raise NotSupported(f"site {self.site.site!r} has no connection to a scheduler")
        return self.connection

    def require(self, flag: str, what: str) -> None:
        if not getattr(self.capabilities, flag):
            raise NotSupported(f"{what} is not available at {self.site.site}")

    def version(self) -> str:
        raise NotSupported("version detection")

    def list_jobs(self, project: str | None = None) -> list[Job]:
        raise NotSupported(f"listing jobs is not available at {self.site.site}")

    def describe(self, job_id: str) -> JobDetail:
        raise NotSupported(f"job details are not available at {self.site.site}")

    def logs(self, job_id: str, tail: int | None = None) -> LogText:
        raise NotSupported(f"reading logs is not available at {self.site.site}")

    def sample_gpu(self, job_id: str) -> JobMetricsPayload:
        raise NotSupported(f"GPU samples are not available at {self.site.site}")

    def sample_top(self, job_id: str) -> str:
        """``top -bn1`` from inside a running job: its busiest processes."""
        raise NotSupported(f"process samples are not available at {self.site.site}")

    def signal_process(self, job_id: str, pid: str, signal: str = "TERM") -> None:
        """Send a signal to one process inside a running job (``kill -SIGNAL PID`` there), for
        a stop that lets the program save first."""
        raise NotSupported(f"signalling a job's processes is not available at {self.site.site}")

    def submit(self, spec: JobSpec, *, dry_run: bool = False) -> str:
        """Submit the spec as it is (``hpcnav.actions`` has already named it, wrapped its
        command in ``hpcnav-run`` and added its environment) and return the scheduler's id.
        With ``dry_run``, check everything and return the command instead of running it, so
        a request can wait for approval knowing it will be accepted."""
        raise NotSupported(f"submitting jobs is not available at {self.site.site}")

    def stop(self, job_id: str) -> State:
        """End a job, or suspend it where that is the scheduler's gentlest stop (it must never
        delete data). Returns the state it is left in."""
        raise NotSupported(f"stopping jobs is not available at {self.site.site}")

    def suspend(self, job_id: str) -> State:
        """Suspend a workspace (``has_workspaces``), so it holds no GPU until resumed."""
        raise NotSupported(f"suspending workspaces is not available at {self.site.site}")

    def extension_from_record(self, record: Mapping[str, Any]) -> dict[str, Any]:
        """Settings for this adapter's extension block that pin what a job's run record
        (``job.record``) says ran, such as its image, for ``hpcnav rerun``. None by default."""
        return {}

    def run_throwaway_check(
        self, script: str, timeout: float, *, purpose: str = "check"
    ) -> ThrowawayResult:
        """Run a bash script somewhere free (a CPU-only job, a login node); ``purpose`` names
        the job, where there is one, as ``hpcnav-<purpose>-<HHMMSS>-<6 digits>``, so the views
        can leave it out (``hpcnav.jobs.is_own_check``)."""
        raise NotSupported(f"throwaway checks are not available at {self.site.site}")

    def storage_usage(self, paths: Sequence[str]) -> list[StorageUsage]:
        raise NotSupported(f"storage use is not available at {self.site.site}")

    def project_usage(self) -> list[ProjectUsage]:
        """The configured projects' GPU quota and what each has in use now (read-only)."""
        raise NotSupported(f"project quotas are not available at {self.site.site}")

    def extension_properties(self) -> dict[str, Any]:
        """The extension block's keys: the adapter's own, then those the researcher added."""
        if self.extension_schema is None:
            return {}
        schema = json.loads(self.extension_schema.read_text(encoding="utf-8"))
        own: dict[str, Any] = schema.get("properties", {})
        return {**{k: a.value_schema for k, a in self.added_keys.items()}, **own}

    def extension_flags(self, block: Mapping[str, Any]) -> list[str]:
        """The scheduler flags for the added keys a job spec sets (each value one argv item)."""
        from hpcnav.adapt.additions import flags

        return flags(self.added_keys, dict(block))

    def validate_extension(self, block: Mapping[str, Any]) -> dict[str, Any]:
        if self.extension_schema is None:
            if block:
                raise SpecRefused(f"extensions.{self.family} takes no settings")
            return {}
        schema = json.loads(self.extension_schema.read_text(encoding="utf-8"))
        schema["properties"] = self.extension_properties()
        where = f"extensions.{self.family}"
        errors = [
            f"{'.'.join([where, *(str(p) for p in e.absolute_path)])}: {e.message}"
            for e in Draft202012Validator(schema).iter_errors(dict(block))
        ]
        if errors:
            raise SpecRefused("; ".join(errors))
        return dict(block)

    def estimate_gpu_hours(self, spec: JobSpec, gpu: float) -> float:
        return gpu * spec.expected_hours
