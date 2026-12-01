"""The neutral job spec, schema ``hpcnav.jobspec/1`` (§5A.3)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from hpcnav.resources import schema_dir
from hpcnav.yamlio import YAMLError, load_yaml

if TYPE_CHECKING:
    from hpcnav.adapters.base import SchedulerAdapter
    from hpcnav.site.config import SiteConfig

SCHEMA: Literal["hpcnav.jobspec/1"] = "hpcnav.jobspec/1"


class SpecRefused(ValueError):
    """The spec can't be run as written. The message says why in one sentence."""


class JobSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["hpcnav.jobspec/1"] = Field(SCHEMA, alias="schema")
    name: str
    command: list[str] = Field(min_length=1)
    workdir: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    gpu: float | str = 0
    gpu_type: str | None = None
    cpu: float | None = None
    memory: str | None = None
    expected_hours: float
    idle_minutes: float | None = None
    """``hpcnav-run``'s idle guard: stop once the GPU is idle this long, after the first 10 min.
    On a GPU fraction, whose busy figure is the whole GPU's, it's the job's processes that must
    be idle (their CPU use)."""
    preemptible: bool | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    extensions: dict[str, dict[str, Any]] = Field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True, exclude_defaults=False)


@cache
def _validator() -> Draft202012Validator:
    path = schema_dir() / "jobspec" / "v1" / "jobspec.schema.json"
    return Draft202012Validator(json.loads(path.read_text(encoding="utf-8")))


def parse_spec(data: Any) -> JobSpec:
    errors = [
        f"{'.'.join(str(p) for p in e.absolute_path) or 'spec'}: {e.message}"
        for e in _validator().iter_errors(data)
    ]
    if errors:
        raise SpecRefused("; ".join(errors))
    try:
        return JobSpec.model_validate(data)
    except ValidationError as exc:
        raise SpecRefused(str(exc)) from exc


def load_spec(path: Path | str) -> JobSpec:
    try:
        data = load_yaml(Path(path).read_text(encoding="utf-8"))
    except (OSError, YAMLError) as exc:
        raise SpecRefused(f"cannot read {path}: {exc}") from exc
    return parse_spec(data)


_MEMORY = re.compile(r"^([0-9]+(?:\.[0-9]+)?)([KMGT])(i?)B?$")


def memory_bytes(text: str | None) -> int | None:
    """``32G`` and ``32GB`` are decimal, ``32Gi`` and ``32GiB`` binary."""
    if text is None:
        return None
    m = _MEMORY.match(text)
    if not m:
        raise SpecRefused(f"memory {text!r} is not a size such as 32G or 64GiB")
    base = 1024 if m.group(3) else 1000
    return int(float(m.group(1)) * base ** "KMGT".index(m.group(2)) * base)


_VAR = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def expand(text: str, env: Mapping[str, str]) -> str:
    """``$NAME`` and ``${NAME}`` replaced from ``env``; names it doesn't hold are left as they
    are (``unexpanded`` finds them)."""
    return _VAR.sub(lambda m: env.get(m.group(1) or m.group(2), m.group(0)), text)


def unexpanded(text: str) -> list[str]:
    return [m.group(1) or m.group(2) for m in _VAR.finditer(text)]


def resolve_gpu(spec: JobSpec, site: SiteConfig) -> float:
    """The number of GPUs, looking up a preset name in the site's ``gpu_presets``."""
    if isinstance(spec.gpu, str):
        if spec.gpu not in site.gpu_presets:
            known = ", ".join(sorted(site.gpu_presets)) or "none"
            raise SpecRefused(
                f"gpu preset {spec.gpu!r} is not defined for {site.site} (known: {known})"
            )
        return site.gpu_presets[spec.gpu]
    return spec.gpu


def estimate_gpu_hours(
    spec: JobSpec, site: SiteConfig, adapter: SchedulerAdapter | None = None
) -> float:
    """Neutral estimate: GPUs x expected hours. An adapter may refine it."""
    if adapter is not None:
        return adapter.estimate_gpu_hours(spec, resolve_gpu(spec, site))
    return resolve_gpu(spec, site) * spec.expected_hours


@dataclass
class CheckedSpec:
    spec: JobSpec
    gpu: float
    gpu_hours: float
    extension: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def check_spec(spec: JobSpec, site: SiteConfig, adapter: SchedulerAdapter) -> CheckedSpec:
    """Neutral checks, then the adapter's check of its own extension block.

    Blocks for other scheduler families are left alone (a spec may carry several, so it can
    run at several sites), with a warning, so a misspelt family name doesn't go unnoticed.
    """
    gpu = resolve_gpu(spec, site)
    warnings = [
        f"extensions.{fam} is ignored at {site.site} (its scheduler is {adapter.family})"
        for fam in sorted(spec.extensions)
        if fam != adapter.family
    ]
    extension = adapter.validate_extension(spec.extensions.get(adapter.family, {}))
    return CheckedSpec(
        spec=spec,
        gpu=gpu,
        gpu_hours=adapter.estimate_gpu_hours(spec, gpu),
        extension=extension,
        warnings=warnings,
    )
