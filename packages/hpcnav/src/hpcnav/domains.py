"""Domain packs (WP2.8): support for each field of research, beside the site packs.

A site pack describes a cluster; a domain pack describes a field: the jobs its researchers run,
the tools they use and how those tools behave on a GPU. A pack is a folder, ``domains/<name>/``
in the repository or the same folder in a package registered under ``hpcnav.domains``:

- ``domain.yaml``: name, title, what it covers, its owners, ``plugin_api`` and its templates;
- ``templates/*.yaml``: starter job specs, as ``templates/jobs/``;
- ``profiles.yaml``: tool profiles, the GPU use to expect from each tool;
- ``errors.yaml``: known errors, in the site pack's format;
- ``glossary.yaml``, ``images.yaml``: hover definitions and suggested container images;
- ``readers.yaml``: which progress readers (reviewed code, ``hpcnav.progress_readers``) read
  which files a tool writes;
- ``agent.md``: the section the agent files add while the domain is on.

Everything is data with a source tag per entry (§5B.6), and nothing else may be in the folder:
a pack adds knowledge and starting points, never rules, so it can't carry approvals, limits or
blocked commands. Each researcher turns domains on for themselves (``domains:`` in
``~/.hpcnav/config.yaml``); a site may suggest some, never switch them on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from hpcnav import plugins
from hpcnav.howto import HowTo, HowToError, load_dir, load_scripts
from hpcnav.resources import domains_dir, home
from hpcnav.site.pack import KnownError, Source
from hpcnav.yamlio import YAMLError, dump_yaml, load_yaml

NAME = r"^[a-z][a-z0-9-]{1,40}$"
ID = r"^[a-z0-9][a-z0-9_.-]*$"
FILES = {
    "domain.yaml",
    "profiles.yaml",
    "errors.yaml",
    "glossary.yaml",
    "images.yaml",
    "readers.yaml",
    "agent.md",
    "README.md",
    "templates",
    "howto",
    "scripts",
}
"""What a domain folder may hold. Anything else is refused, so a pack can't smuggle in rules."""


class DomainError(ValueError):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class _Entry(_Strict):
    id: str = Field(pattern=ID)
    source: Source


class Owner(_Strict):
    name: str
    contact: str | None = None


class TemplateEntry(_Strict):
    name: str = Field(pattern=NAME, description="The file templates/<name>.yaml")
    about: str = Field(min_length=1)
    source: Source


class DomainInfo(_Strict):
    """``domain.yaml``."""

    schema_: Literal["hpcnav.domain/1"] = Field("hpcnav.domain/1", alias="schema")
    name: str = Field(pattern=NAME)
    title: str
    about: str = Field(description="What the domain covers, in one or two sentences")
    owners: list[Owner] = Field(min_length=1)
    plugin_api: int
    templates: list[TemplateEntry] = Field(default_factory=list)


def _regexes(items: list[str]) -> list[str]:
    for rx in items:
        try:
            re.compile(rx)
        except re.error as exc:
            raise ValueError(f"{rx!r} is not a valid regular expression: {exc}") from exc
    return items


class ToolMatch(_Strict):
    """How a job is recognised as this tool's, besides ``labels.tool`` naming the profile."""

    images: list[str] = Field(default_factory=list, description="Regular expressions")
    commands: list[str] = Field(default_factory=list, description="Regular expressions")

    @model_validator(mode="after")
    def _valid(self) -> ToolMatch:
        _regexes(self.images + self.commands)
        return self


class Range(_Strict):
    low: float = Field(ge=0, le=100)
    high: float = Field(ge=0, le=100)

    @model_validator(mode="after")
    def _ordered(self) -> Range:
        if self.low > self.high:
            raise ValueError("low must not be above high")
        return self

    def holds(self, value: float | None) -> bool:
        return value is not None and self.low <= value <= self.high


class GpuUse(_Strict):
    busy_pct: Range = Field(description="GPU busy (median, %) the tool shows when all is well")
    memory_pct: Range | None = Field(None, description="Peak GPU memory used, % of the GPU's")
    fraction_enough: bool | None = Field(None, description="Whether a GPU fraction will do")


class ToolProfile(_Entry):
    """What GPU use to expect from a tool. One tagged ``inferred`` is shown but never changes a
    verdict until it is measured on the cluster (``observed``) or ``confirmed``."""

    tool: str
    match: ToolMatch = Field(default_factory=ToolMatch)
    gpu: GpuUse
    note: str | None = None


class Term(_Entry):
    word: str
    forms: list[str] = Field(default_factory=list, description="Other spellings, as written")
    definition: str


class Image(_Entry):
    tool: str
    image: str
    about: str


class ReaderUse(_Entry):
    reader: str = Field(description="A progress reader's name in hpcnav.progress_readers")
    tool: str = Field(description="The id of the tool profile whose jobs write these files")
    files: list[str] = Field(
        min_length=1, description="Glob patterns, relative to the job's working folder"
    )
    unit: str | None = None

    @model_validator(mode="after")
    def _inside(self) -> ReaderUse:
        for f in self.files:
            if f.startswith(("/", "~")) or ".." in Path(f).parts or "**" in f:
                raise ValueError(f"{f!r}: files are patterns inside the job's folder, no ** or ..")
        return self


_LISTS: dict[str, type[BaseModel]] = {
    "profiles": ToolProfile,
    "errors": KnownError,
    "glossary": Term,
    "images": Image,
    "readers": ReaderUse,
}


@dataclass(frozen=True)
class Template:
    domain: str
    name: str
    about: str
    text: str
    source: Source

    @property
    def full_name(self) -> str:
        return f"{self.domain}/{self.name}"


@dataclass
class Domain:
    info: DomainInfo
    folder: Path
    origin: Literal["bundled", "package"] = "bundled"
    templates: list[Template] = field(default_factory=list)
    profiles: list[ToolProfile] = field(default_factory=list)
    errors: list[KnownError] = field(default_factory=list)
    glossary: list[Term] = field(default_factory=list)
    images: list[Image] = field(default_factory=list)
    readers: list[ReaderUse] = field(default_factory=list)
    agent_md: str = ""
    howto: list[HowTo] = field(default_factory=list)
    """How-to pages in ``howto/`` (``hpcnav.howto``)."""
    scripts: dict[str, str] = field(default_factory=dict)
    """Scripts in ``scripts/`` that its pages name, shipped beside them."""

    @property
    def name(self) -> str:
        return self.info.name

    def entries(self) -> list[Any]:
        return [*self.profiles, *self.errors, *self.glossary, *self.images, *self.readers]

    def unconfirmed(self) -> list[Any]:
        return [e for e in self.entries() if not e.source.drives_behaviour]


# Loading


def _yaml(path: Path) -> Any:
    try:
        return load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YAMLError) as exc:
        raise DomainError(f"{path}: {exc}") from exc


def _errors(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'top'}: {e['msg']}" for e in exc.errors()[:6]
    )


def load_domain(folder: Path, *, origin: Literal["bundled", "package"] = "bundled") -> Domain:
    """Load and check one domain folder. Raises DomainError saying what is wrong."""
    from hpcnav.jobspec import SpecRefused, parse_spec

    extra = sorted(p.name for p in folder.iterdir() if p.name not in FILES | {".DS_Store"})
    if extra:
        raise DomainError(
            f"{folder}: {', '.join(extra)} can't be in a domain pack. It holds only "
            f"{', '.join(sorted(FILES))}: knowledge and starting points, never approvals, "
            "limits or blocked commands"
        )
    if not (folder / "domain.yaml").is_file():
        raise DomainError(f"{folder}: no domain.yaml")
    try:
        info = DomainInfo.model_validate(_yaml(folder / "domain.yaml"))
    except ValidationError as exc:
        raise DomainError(f"{folder / 'domain.yaml'}: {_errors(exc)}") from exc
    if info.plugin_api != plugins.PLUGIN_API:
        raise DomainError(
            f"{folder}: built for plugin API {info.plugin_api}; this hpcnav supports "
            f"{plugins.PLUGIN_API}"
        )
    domain = Domain(info=info, folder=folder, origin=origin)
    for key, model in _LISTS.items():
        path = folder / f"{key}.yaml"
        if not path.exists():
            continue
        items = _yaml(path) or []
        if not isinstance(items, list):
            raise DomainError(f"{path}: must hold a YAML list")
        try:
            setattr(domain, key, [model.model_validate(i) for i in items])
        except ValidationError as exc:
            raise DomainError(f"{path}: {_errors(exc)}") from exc
    seen: set[str] = set()
    for entry in domain.entries():
        if entry.id in seen:
            raise DomainError(f"{folder}: id {entry.id!r} used twice")
        seen.add(entry.id)
    tools = {p.id for p in domain.profiles}
    for r in domain.readers:
        if r.tool not in tools:
            raise DomainError(f"{folder}: reader {r.id!r} names tool {r.tool!r}, not a profile")
    listed = {t.name: t for t in info.templates}
    files = {p.stem: p for p in sorted((folder / "templates").glob("*.yaml"))}
    if set(listed) != set(files):
        missing = sorted(set(listed) - set(files))
        unlisted = sorted(set(files) - set(listed))
        raise DomainError(
            f"{folder}: templates in domain.yaml and templates/ differ"
            + (f"; no file for {', '.join(missing)}" if missing else "")
            + (f"; not in domain.yaml: {', '.join(unlisted)}" if unlisted else "")
        )
    for name, path in files.items():
        text = path.read_text(encoding="utf-8")
        try:
            parse_spec(load_yaml(text))
        except (SpecRefused, YAMLError) as exc:
            raise DomainError(f"{path}: not a valid job spec: {exc}") from exc
        t = listed[name]
        domain.templates.append(Template(info.name, name, t.about, text, t.source))
    agent = folder / "agent.md"
    domain.agent_md = agent.read_text(encoding="utf-8").strip() if agent.is_file() else ""
    try:
        domain.howto = load_dir(folder / "howto", "domain")
    except HowToError as exc:
        raise DomainError(str(exc)) from exc
    domain.scripts = load_scripts(folder / "scripts")
    return domain


def _bundled() -> dict[str, Path]:
    root = domains_dir()
    return {
        p.name: p
        for p in sorted(root.iterdir())
        if p.is_dir() and not p.name.startswith(("_", ".")) and (p / "domain.yaml").exists()
    }


def available() -> dict[str, str]:
    """Domain packs that can be turned on: name -> where from (packages are not imported)."""
    out = {name: "bundled" for name in _bundled()}
    for info in plugins.discover("hpcnav.domains"):
        out.setdefault(info.name, f"{info.distribution or '?'} {info.version or ''}".strip())
    return out


_CACHE: dict[str, tuple[tuple[Any, ...], Domain]] = {}


def _signature(folder: Path) -> tuple[Any, ...]:
    return tuple(
        (str(p), p.stat().st_mtime_ns, p.stat().st_size)
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    )


def load(name: str) -> Domain:
    """One domain pack by name: bundled first, else a package under ``hpcnav.domains``."""
    bundled = _bundled()
    origin: Literal["bundled", "package"] = "bundled"
    if name in bundled:
        folder = bundled[name]
    elif name in plugins.names("hpcnav.domains"):
        try:
            module = plugins.load("hpcnav.domains", name)
        except plugins.PluginError as exc:
            raise DomainError(str(exc)) from exc
        found = getattr(module, "DOMAIN_DIR", None)
        if found is None or not Path(found, "domain.yaml").is_file():
            raise DomainError(f"domain package {name!r} must set DOMAIN_DIR to its folder")
        folder, origin = Path(found), "package"
    else:
        known = ", ".join(available()) or "none"
        raise DomainError(f"there is no domain pack {name!r} (there are: {known})")
    sig = _signature(folder)
    hit = _CACHE.get(name)
    if hit and hit[0] == sig:
        return hit[1]
    domain = load_domain(folder, origin=origin)
    if domain.name != name:
        raise DomainError(f"{folder}: domain.yaml says {domain.name!r}, not {name!r}")
    _CACHE[name] = (sig, domain)
    return domain


# The researcher's own choice (~/.hpcnav/config.yaml)


def config_path() -> Path:
    return home() / "config.yaml"


def _config() -> dict[str, Any]:
    path = config_path()
    if not path.is_file():
        return {}
    data = _yaml(path)
    if not isinstance(data, dict):
        raise DomainError(f"{path}: must hold a YAML mapping")
    return data


def chosen() -> list[str]:
    """The domains the researcher turned on, by name, as their config lists them."""
    names = _config().get("domains") or []
    if not isinstance(names, list):
        raise DomainError(f"{config_path()}: domains must be a list of names")
    return [str(n) for n in names]


def setting(key: str) -> Any:
    """One of the researcher's own settings (None when unset), such as ``institution``."""
    return _config().get(key)


def save_setting(key: str, value: Any) -> None:
    """Set one of the researcher's own settings, keeping the others."""
    data = _config()
    data[key] = value
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# HPC Navigator: your own settings. `hpcnav domain on|off NAME` changes domains;\n"
        "# `hpcnav setup` sets your institution.\n" + dump_yaml(data),
        encoding="utf-8",
    )


def _save(names: list[str]) -> None:
    save_setting("domains", names)


def turn_on(name: str) -> Domain:
    domain = load(name)  # refuses a pack that doesn't load
    names = chosen()
    if name not in names:
        _save([*names, name])
    return domain


def turn_off(name: str) -> bool:
    """False when it wasn't on. Changes nothing else."""
    names = chosen()
    if name not in names:
        return False
    _save([n for n in names if n != name])
    return True


def enabled() -> tuple[list[Domain], list[str]]:
    """The domains turned on that load, and a problem for each that doesn't."""
    out: list[Domain] = []
    problems: list[str] = []
    try:
        names = chosen()
    except DomainError as exc:
        return [], [str(exc)]
    for name in names:
        try:
            out.append(load(name))
        except DomainError as exc:
            problems.append(str(exc))
    return out, problems


def on() -> list[Domain]:
    return enabled()[0]


# What the enabled domains add


def templates() -> dict[str, Template]:
    """``domain/name`` -> template, for every domain turned on."""
    return {t.full_name: t for d in on() for t in d.templates}


def known_errors() -> list[KnownError]:
    """Active known errors from the domains turned on, and from ``hpcnav.known_errors``
    plugins named after one of them or a configured site (loaded only when so named)."""
    out = [e for d in on() for e in d.errors if e.source.drives_behaviour]
    return out + plugin_errors([d.name for d in on()] + _site_names())


def _site_names() -> list[str]:
    from hpcnav.site import configured_sites

    return [s.name for s in configured_sites()]


def plugin_errors(names: list[str]) -> list[KnownError]:
    """Entries from ``hpcnav.known_errors`` plugins with these names: a module (or object) with
    ``plugin_api = 1`` and ``KNOWN_ERRORS``, a list in the site pack's format. A broken one is
    left out, so it can't stop anything else."""
    out: list[KnownError] = []
    registered = set(plugins.names("hpcnav.known_errors"))
    for name in dict.fromkeys(names):
        if name not in registered:
            continue
        try:
            obj = plugins.load("hpcnav.known_errors", name)
            items = [KnownError.model_validate(i) for i in getattr(obj, "KNOWN_ERRORS", [])]
        except (plugins.PluginError, ValidationError):
            continue
        out += [e for e in items if e.source.drives_behaviour]
    return out


@dataclass(frozen=True)
class JobFacts:
    """What is known about what a job runs: its spec's ``labels.tool``, image and command."""

    tool: str | None = None
    image: str | None = None
    command: str | None = None


@dataclass(frozen=True)
class Matched:
    domain: str
    profile: ToolProfile
    how: str
    """What matched: ``label``, ``image`` or ``command``."""


def match(facts: JobFacts, domains: list[Domain] | None = None) -> Matched | None:
    """The tool profile for a job, from the domains turned on: ``labels.tool`` naming a profile
    first, then the image, then the command."""
    pool = [(d.name, p) for d in (on() if domains is None else domains) for p in d.profiles]
    if facts.tool:
        for dname, p in pool:
            if p.id == facts.tool:
                return Matched(dname, p, "label")
    for attr, how in ((facts.image, "image"), (facts.command, "command")):
        if not attr:
            continue
        for dname, p in pool:
            pats = p.match.images if how == "image" else p.match.commands
            if any(re.search(rx, attr) for rx in pats):
                return Matched(dname, p, how)
    return None


def facts_from(spec: dict[str, Any] | None, record: dict[str, Any] | None) -> JobFacts:
    """JobFacts from a submitted spec (as stored) and the job's run record, either may be None.
    Any scheduler's extension block may name the image."""
    spec = spec or {}
    record = record or {}
    image = record.get("image_digest")
    for block in (spec.get("extensions") or {}).values():
        if isinstance(block, dict) and block.get("image"):
            image = image or str(block["image"])
    command = spec.get("command") or record.get("command")
    if isinstance(command, list):
        command = " ".join(str(c) for c in command)
    return JobFacts(
        tool=(spec.get("labels") or {}).get("tool"),
        image=image,
        command=str(command) if command else None,
    )


def glossary() -> list[Term]:
    return [t for d in on() for t in d.glossary]


def images() -> list[tuple[str, Image]]:
    return [(d.name, i) for d in on() for i in d.images]


def readers_for(m: Matched, domains: list[Domain] | None = None) -> list[ReaderUse]:
    """The progress readers for a matched tool, from its own domain, active entries only."""
    for d in on() if domains is None else domains:
        if d.name == m.domain:
            return [r for r in d.readers if r.tool == m.profile.id and r.source.drives_behaviour]
    return []


def suggested(site_configs: list[Any]) -> list[str]:
    """Domains the configured sites suggest (``domains_suggested``), in order, once each."""
    return list(dict.fromkeys(n for c in site_configs for n in c.domains_suggested))


def json_schemas() -> dict[str, dict[str, Any]]:
    """One JSON Schema per file of a domain pack, generated from the models here."""
    out: dict[str, dict[str, Any]] = {}
    models: dict[str, type[BaseModel]] = {"domain": DomainInfo, **_LISTS}
    for key, model in models.items():
        schema = model.model_json_schema(by_alias=True)
        if key != "domain":
            defs = schema.pop("$defs", {})
            schema = {"type": "array", "items": schema, **({"$defs": defs} if defs else {})}
        out[key] = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": f"urn:hpcnav:domain:1:{key}",
            "title": f"HPC Navigator domain pack, {key}.yaml, version 1",
            "description": "Generated from hpcnav.domains (WP2.8).",
            **schema,
        }
    return out


def write_schemas(folder: Path) -> list[Path]:
    """Write ``<file>.schema.json`` for each file of a domain pack (``schema/domain/v1/``)."""
    import json

    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for key, schema in json_schemas().items():
        path = folder / f"{key}.schema.json"
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        out.append(path)
    return out


if __name__ == "__main__":  # python -m hpcnav.domains: refresh schema/domain/v1/
    from hpcnav.resources import schema_dir

    for p in write_schemas(schema_dir() / "domain" / "v1"):
        print(p)
