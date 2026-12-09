"""Site config, schema ``hpcnav.site/1``: model, loading and validation."""

from __future__ import annotations

import datetime as _dt
import json
from functools import cache
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from hpcnav.resources import schema_dir
from hpcnav.yamlio import YAMLError, load_yaml

SCHEMA: Literal["hpcnav.site/1"] = "hpcnav.site/1"


class SiteConfigError(ValueError):
    def __init__(self, path: Path | str, errors: list[str]) -> None:
        self.path = str(path)
        self.errors = errors
        super().__init__(f"{path}: " + "; ".join(errors))


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Verified(_Strict):
    date: _dt.date
    by: str
    platform: str


class Trust(_Strict):
    label: Literal["draft", "community", "verified"] = "draft"
    verified: Verified | None = None


class SshSettings(_Strict):
    host: str
    user: str | None = None
    port: int | None = None
    persist: str = "4h"


class Scheduler(_Strict):
    type: str
    version: str | None = None
    connection: Literal["local_cli", "ssh", "rest", "none"]
    cli_paths: list[str] = Field(default_factory=list)
    ssh: SshSettings | None = None
    projects: list[str] = Field(default_factory=list)
    api_base: str | None = None
    free_cpu_jobs: bool = False
    check_image: str | None = None
    """Image for throwaway CPU check jobs (needs bash and python3)."""


class Runtime(_Strict):
    containers: Literal["docker", "apptainer", "modules"] = "docker"
    gpu_sharing: Literal["fraction", "mig", "whole"] = "whole"
    driver: str | None = None


class GpuType(_Strict):
    name: str
    memory_gb: float | None = None
    cost_per_gpu_hour: float | None = None


class Storage(_Strict):
    workdir_env: str | None = None
    mount_env: str | None = None
    events_dir: str = "$HOME/.hpcnav/events"
    claim: str | None = None
    """The shared storage's claim name, mounted into throwaway check jobs."""
    mount: str | None = None
    """Where that storage is mounted in jobs (the value of ``mount_env``)."""
    workdir: str | None = None
    """The researcher's own folder on it (the value of ``workdir_env``)."""

    def env(self) -> dict[str, str]:
        """The variables a check job sets, so ``events_dir`` resolves as it does in jobs."""
        out = {}
        if self.mount_env and self.mount:
            out[self.mount_env] = self.mount
        if self.workdir_env and self.workdir:
            out[self.workdir_env] = self.workdir
        return out


class Remote(_Strict):
    """A store outside the cluster the data mover may use, such as RDS."""

    host: str | None = None
    """Null until the researcher fills it in (site files carry no university host names)."""
    roots: list[str] = Field(min_length=1)
    user: str | None = None
    about: str | None = None


class Globus(_Strict):
    collections: dict[str, str] = Field(default_factory=dict)
    """Endpoint name (``cluster``, ``rds``, ...) -> collection id."""


class Transfer(_Strict):
    remotes: dict[str, Remote] = Field(default_factory=dict)
    workspace: str | None = None
    globus: Globus = Field(default_factory=Globus)


class Notice(_Strict):
    type: Literal["maintenance", "incident", "info"]
    starts: str | None = None
    ends: str | None = None
    text: str
    url: str | None = None


class Maintenance(_Strict):
    feed: str | None = None
    notices: list[Notice] = Field(default_factory=list)


class Approvals(_Strict):
    """Above max_*, a command waits for approval (every approval has the system dialog since
    2026-10-20, so higher_max_* adds no step for now). Agents going over the rate limits wait
    for approval too."""

    max_gpus: float = 1
    max_gpu_hours: float = 8
    higher_max_gpus: float = 4
    higher_max_gpu_hours: float = 50
    max_agent_submissions_per_hour: int = 10
    max_agent_gpu_jobs: int = 3
    """GPU jobs started by agents and still running or waiting."""


def cap_approvals(approvals: Approvals, ceiling: Approvals) -> tuple[Approvals, list[str]]:
    """Approval limits no higher than ``ceiling``, the ones the site was released with.

    The limits are part of the protected core: a user's config, which an agent with file access
    could edit, may make them stricter but never looser. A raised value is put back to the
    ceiling, with a warning."""
    capped: dict[str, float] = {}
    warnings = []
    for name in Approvals.model_fields:
        own, top = getattr(approvals, name), getattr(ceiling, name)
        if own > top:
            capped[name] = top
            warnings.append(
                f"approvals.{name} is {own:g}, above the released {top:g}: using {top:g} "
                "(a local config can only lower approval limits)"
            )
    return approvals.model_copy(update=capped), warnings


class Allocation(_Strict):
    gpu_hours: float | None = None
    period_start: _dt.date | None = None
    period_end: _dt.date | None = None
    note: str | None = None


class Branding(_Strict):
    logo: str | None = None
    colour: str | None = None


class SiteConfig(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    schema_: Literal["hpcnav.site/1"] = Field(SCHEMA, alias="schema")
    site: str
    display_name: str
    command_alias: str | None = None
    trust: Trust = Field(default_factory=Trust)
    scheduler: Scheduler
    runtime: Runtime = Field(default_factory=Runtime)
    gpu_types: list[GpuType] = Field(default_factory=list)
    gpu_presets: dict[str, float] = Field(default_factory=dict)
    storage: Storage = Field(default_factory=Storage)
    transfer_routes: list[str] = Field(default_factory=list)
    transfer: Transfer = Field(default_factory=Transfer)
    maintenance: Maintenance = Field(default_factory=Maintenance)
    approvals: Approvals = Field(default_factory=Approvals)
    retention_days: int = 90
    allocation: Allocation = Field(default_factory=Allocation)
    docs: dict[str, str | None] = Field(default_factory=dict)
    support: str | None = None
    branding: Branding = Field(default_factory=Branding)
    domains_suggested: list[str] = Field(default_factory=list)
    """Domain packs the site suggests to its users; never switched on for them (WP2.8)."""

    def unknown_keys(self) -> list[str]:
        return sorted(self.model_extra or {})


@cache
def _validator() -> Draft202012Validator:
    path = schema_dir() / "site" / "v1" / "site.schema.json"
    return Draft202012Validator(json.loads(path.read_text(encoding="utf-8")))


def parse_site_config(
    data: Any, *, source: Path | str = "<config>"
) -> tuple[SiteConfig, list[str]]:
    """Validate config data. Returns the config and warnings; raises SiteConfigError."""
    if not isinstance(data, dict):
        raise SiteConfigError(source, ["the file must hold a YAML mapping"])
    errors = [
        f"{'.'.join(str(p) for p in e.absolute_path) or 'config'}: {e.message}"
        for e in _validator().iter_errors(data)
    ]
    if errors:
        raise SiteConfigError(source, errors)
    try:
        config = SiteConfig.model_validate(data)
    except ValidationError as exc:
        raise SiteConfigError(source, [str(exc)]) from exc
    warnings = [f"unknown key {k!r} ignored (from a newer version?)" for k in config.unknown_keys()]
    if config.scheduler.connection == "ssh" and config.scheduler.ssh is None:
        raise SiteConfigError(source, ["scheduler.ssh: needed when scheduler.connection is ssh"])
    return config, warnings


def load_site_config(path: Path | str) -> tuple[SiteConfig, list[str]]:
    """Load one site config file. Its ``site`` must match the file name."""
    path = Path(path)
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YAMLError) as exc:
        raise SiteConfigError(path, [f"cannot read: {exc}"]) from exc
    config, warnings = parse_site_config(data, source=path)
    if path.name not in ("site.yaml", f"{config.site}.yaml"):
        raise SiteConfigError(
            path, [f"site is {config.site!r}, so the file must be named {config.site}.yaml"]
        )
    return config, warnings
