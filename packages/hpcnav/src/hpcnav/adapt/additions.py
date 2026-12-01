"""Data additions (WP2.7, part 2): small things a researcher asks for that HPC Navigator lacks,
added the same way as an adapted dialect: drafted by their agent, tested, approved once with
the system dialog, undone with one command.

Seven kinds, each one small file (``schema/addition/v1/addition.schema.json``):

- ``known_error``: a log message, its cause and fix, for ``hpcnav logs`` and the dashboard;
- ``fact``: a fact about the site, with its source, for the agent skill;
- ``template``: a starter job spec for ``hpcnav new-job``;
- ``gpu_preset``: a named GPU amount a job spec may use (``gpu: half-h200``);
- ``transfer``: a remote store's host or user name, the transfer workspace, Globus
  collection ids (never a remote's roots, and never a new remote: roots are set by hand);
- ``extension_key``: a setting for the adapter's extension block in job specs, with the
  scheduler flag it becomes;
- ``howto``: a how-to page for the agent files (``hpcnav.howto``), new or replacing a shipped
  page with the same id (2026-11-06).

Approved files live in ``~/.hpcnav/overrides/<site>/additions/<name>.yaml``. The site pack,
the templates, the site config and the adapters read them at load (``pack_with_additions``,
``templates``, ``overlay_site``, ``extension_keys``); one that doesn't load is left out.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from hpcnav.dialects import override_dir
from hpcnav.howto import HowTo
from hpcnav.site.config import SiteConfig, Transfer
from hpcnav.site.pack import Fact, KnownError, Pack, Source
from hpcnav.yamlio import YAMLError, load_yaml

SCHEMA: Literal["hpcnav.addition/1"] = "hpcnav.addition/1"
NAME = r"^[a-z][a-z0-9-]{1,40}$"
"""Starts with a letter, so an addition's name never looks like a dialect's version."""
KIND_WORDS = {
    "known_error": "known error",
    "fact": "site fact",
    "template": "starter template",
    "gpu_preset": "GPU preset",
    "transfer": "transfer settings",
    "extension_key": "job setting",
    "howto": "how-to page",
}


class _Addition(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["hpcnav.addition/1"] = Field(SCHEMA, alias="schema")
    name: str = Field(pattern=NAME, description="Also the work folder's and the override's name")
    about: str = Field(min_length=1, description="What it adds and why, in one sentence")


class KnownErrorAddition(_Addition):
    kind: Literal["known_error"]
    entry: KnownError
    examples: list[str] = Field(
        min_length=1, description="Log lines, as written, that the pattern must explain"
    )


class FactAddition(_Addition):
    kind: Literal["fact"]
    entry: Fact


class TemplateAddition(_Addition):
    kind: Literal["template"]
    spec: dict[str, Any] = Field(description="A job spec (hpcnav.jobspec/1)")


class GpuPresetAddition(_Addition):
    kind: Literal["gpu_preset"]
    preset: str = Field(pattern=r"^[a-z][a-z0-9-]{0,40}$")
    gpu: float = Field(gt=0, description="GPUs: a whole number, or a fraction of one")


class RemoteSettings(BaseModel):
    """What may change about a remote store the site config already has. Not its roots."""

    model_config = ConfigDict(extra="forbid")

    host: str | None = None
    user: str | None = None
    about: str | None = None


class TransferAddition(_Addition):
    kind: Literal["transfer"]
    remotes: dict[str, RemoteSettings] = Field(default_factory=dict)
    workspace: str | None = None
    globus_collections: dict[str, str] = Field(default_factory=dict)


class ExtensionKeyAddition(_Addition):
    kind: Literal["extension_key"]
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,40}$")
    value_schema: dict[str, Any] = Field(
        description="JSON Schema for the value: type string, integer, number or boolean"
    )
    flag: list[str] = Field(
        min_length=1,
        description='The scheduler flag, e.g. ["--priority", "{value}"]; for a boolean, the '
        "flag alone, added when true",
    )
    example: Any = Field(description="A value to test with")


class HowToPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(
        pattern=r"^[a-z][a-z0-9-]{1,40}$", description="A shipped page's id replaces it"
    )
    title: str = Field(min_length=1)
    when: str = Field(min_length=1, description="When the agent should read it, in one line")
    source: Source
    text: str = Field(min_length=1, description="The page, in Markdown")


class HowToAddition(_Addition):
    kind: Literal["howto"]
    page: HowToPage


Addition = Annotated[
    KnownErrorAddition
    | FactAddition
    | TemplateAddition
    | GpuPresetAddition
    | TransferAddition
    | ExtensionKeyAddition
    | HowToAddition,
    Field(discriminator="kind"),
]
_ADAPTER: TypeAdapter[Any] = TypeAdapter(Addition)


class AdditionError(ValueError):
    pass


def parse(data: Any) -> Any:
    try:
        return _ADAPTER.validate_python(data)
    except ValidationError as exc:
        errors = [
            f"{'.'.join(str(p) for p in e['loc']) or 'top'}: {e['msg']}" for e in exc.errors()
        ]
        raise AdditionError("; ".join(errors[:6])) from exc


def load(path: Path) -> Any:
    try:
        return parse(load_yaml(path.read_text(encoding="utf-8")))
    except YAMLError as exc:
        raise AdditionError(f"{path.name}: {exc}") from exc


def json_schema() -> dict[str, Any]:
    schema = _ADAPTER.json_schema(by_alias=True)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:hpcnav:addition:1",
        "title": "HPC Navigator data addition, version 1",
        "description": "One small thing a researcher asked for, added as a local override "
        "after a test and one approval (WP2.7 part 2). Generated from hpcnav.adapt.additions.",
        **schema,
    }


def schema_text() -> str:
    return json.dumps(json_schema(), indent=2, sort_keys=True) + "\n"


# Reading the approved ones


def folder(site: str) -> Path:
    return override_dir(site).parent / "additions"


def applied(site: str, kind: str | None = None) -> list[Any]:
    """The approved additions for a site (of one kind), in name order; broken ones left out."""
    out = []
    for path in sorted(folder(site).glob("*.yaml")) if folder(site).is_dir() else []:
        try:
            a = load(path)
        except AdditionError:
            continue
        if kind is None or a.kind == kind:
            out.append(a)
    return out


def _local(source_note: str | None) -> str:
    return "; ".join(n for n in (source_note, "added locally (hpcnav adapt)") if n)


def pack_with_additions(site: str, pack: Pack) -> Pack:
    """The site pack with approved known errors, facts and how-to pages (a local one replaces
    the same id)."""
    errors = {e.id: e for e in pack.errors}
    facts = {f.id: f for f in pack.facts}
    for a in applied(site, "known_error"):
        e = a.entry
        errors[e.id] = e.model_copy(
            update={"source": e.source.model_copy(update={"note": _local(e.source.note)})}
        )
    for a in applied(site, "fact"):
        f = a.entry
        facts[f.id] = f.model_copy(
            update={"source": f.source.model_copy(update={"note": _local(f.source.note)})}
        )
    pages = [*pack.howto, *map(how_to, applied(site, "howto"))]
    return pack.model_copy(
        update={"errors": list(errors.values()), "facts": list(facts.values()), "howto": pages}
    )


def how_to(a: HowToAddition) -> HowTo:
    """An approved how-to addition as a page of the researcher's own layer."""
    p = a.page
    source = p.source.model_copy(update={"note": _local(p.source.note)})
    return HowTo(
        id=p.id,
        title=p.title,
        when=p.when,
        source=source.model_dump(exclude_none=True),
        text=p.text.strip() + "\n",
        layer="yours",
    )


def templates(site: str | None) -> dict[str, tuple[str, str]]:
    """Approved starter templates: name -> (description, spec as YAML text)."""
    from hpcnav.yamlio import dump_yaml

    if site is None:
        return {}
    return {
        a.name: (a.about, f"# {a.about}\n# Added locally (hpcnav adapt).\n" + dump_yaml(a.spec))
        for a in applied(site, "template")
    }


def overlay_site(cfg: SiteConfig) -> SiteConfig:
    """The site config with approved GPU presets and transfer settings on top."""
    adds = applied(cfg.site, "gpu_preset") + applied(cfg.site, "transfer")
    if not adds:
        return cfg
    presets = dict(cfg.gpu_presets)
    transfer = cfg.transfer.model_dump()
    for a in adds:
        if a.kind == "gpu_preset":
            presets[a.preset] = a.gpu
            continue
        for name, settings in a.remotes.items():
            if name in transfer["remotes"]:  # never a new remote: its roots are set by hand
                transfer["remotes"][name].update(settings.model_dump(exclude_none=True))
        if a.workspace:
            transfer["workspace"] = a.workspace
        transfer["globus"]["collections"].update(a.globus_collections)
    return cfg.model_copy(
        update={"gpu_presets": presets, "transfer": Transfer.model_validate(transfer)}
    )


def extension_keys(site: str) -> dict[str, ExtensionKeyAddition]:
    return {a.key: a for a in applied(site, "extension_key")}


def flags(keys: dict[str, ExtensionKeyAddition], block: dict[str, Any]) -> list[str]:
    """The scheduler flags for the added keys a job spec sets: each value one argv item."""
    out: list[str] = []
    for key, a in keys.items():
        if key not in block:
            continue
        value = block[key]
        if isinstance(value, bool):
            if value:
                out += [p for p in a.flag if "{value}" not in p]
        else:
            out += [p.replace("{value}", str(value)) for p in a.flag]
    return out
