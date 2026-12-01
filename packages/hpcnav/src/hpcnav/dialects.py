"""Dialects: one data file per scheduler version range (§5B.2), shared by the adapters, and
the base class of adapters that use them. Scheduler-neutral: each adapter keeps its own dialect
files; ``schema/dialect/v1`` says what a dialect may hold.

A dialect holds command templates, the paths of the fields the adapter reads, the raw state ->
neutral state table, waiting reasons in plain words, and capability flags. Version differences
live here, not in ``if version >= ...`` branches.

From WP2.7 a researcher's install may also hold dialects it adapted itself, approved with the
system dialog: ``~/.hpcnav/overrides/<site>/dialects/``, loaded before the bundled ones (a local
dialect with the same name replaces the bundled one). For a version no dialect is made for,
reading goes on with the nearest older dialect, with a warning, and the capabilities that act
are off until a dialect for it is approved.
"""

from __future__ import annotations

import shlex
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from hpcnav.adapters.base import AdapterError, BaseAdapter
from hpcnav.resources import home
from hpcnav.states import State
from hpcnav.yamlio import YAMLError, load_yaml

ACTING_FLAGS = ("can_submit", "can_stop")
"""Capabilities that act: off for a version no dialect is made for."""
KEYS = frozenset(
    {
        "name",
        "versions",
        "commands",
        "fields",
        "states",
        "waiting_reasons",
        "state_notes",
        "errors",
        "capabilities",
    }
)


@dataclass(frozen=True)
class Dialect:
    name: str
    versions: SpecifierSet
    path: Path
    commands: dict[str, list[str]] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)
    states: dict[str, State] = field(default_factory=dict)
    waiting_reasons: dict[str, str] = field(default_factory=dict)
    state_notes: dict[str, str] = field(default_factory=dict)
    """Why a job ended, in plain words, by raw state (e.g. a time limit)."""
    errors: dict[str, str] = field(default_factory=dict)
    """Regular expressions for the scheduler's own error output: ``unreachable``, ``login``."""
    capabilities: dict[str, bool] = field(default_factory=dict)
    origin: Literal["bundled", "local"] = "bundled"
    """``local``: adapted on this computer and approved by the researcher (WP2.7)."""

    @property
    def lowest(self) -> Version:
        lows = [Version(s.version) for s in self.versions if s.operator in (">=", "==", "~=")]
        if not lows:
            raise AdapterError(f"dialect {self.path.name}: versions needs a lower bound (>=)")
        return min(lows)

    def command(self, name: str, **values: object) -> list[str]:
        """Fill a command template; ``{key}`` placeholders become argv items, never shell text."""
        if name not in self.commands:
            raise AdapterError(f"dialect {self.name} has no command {name!r}")
        return [part.format(**values) for part in self.commands[name]]

    def state(self, raw: str | None) -> State:
        return self.states.get(raw or "", State.UNKNOWN)


def load_dialect(path: Path, *, origin: Literal["bundled", "local"] = "bundled") -> Dialect:
    data = load_yaml(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AdapterError(f"dialect {path}: must be a YAML mapping")
    unknown = set(data) - KEYS
    if unknown:
        raise AdapterError(f"dialect {path}: unknown keys {', '.join(sorted(unknown))}")
    try:
        versions = SpecifierSet(str(data["versions"]))
    except (KeyError, InvalidSpecifier) as exc:
        raise AdapterError(
            f"dialect {path}: versions must be a range such as '>=2.25,<2.26'"
        ) from exc
    try:
        states = {str(k): State(v) for k, v in (data.get("states") or {}).items()}
    except ValueError as exc:
        raise AdapterError(f"dialect {path}: {exc}") from exc
    d = Dialect(
        name=str(data.get("name") or path.stem),
        versions=versions,
        path=path,
        commands={k: [str(x) for x in v] for k, v in (data.get("commands") or {}).items()},
        fields={k: str(v) for k, v in (data.get("fields") or {}).items()},
        states=states,
        waiting_reasons={str(k): str(v) for k, v in (data.get("waiting_reasons") or {}).items()},
        state_notes={str(k): str(v) for k, v in (data.get("state_notes") or {}).items()},
        errors={str(k): str(v) for k, v in (data.get("errors") or {}).items()},
        capabilities={str(k): bool(v) for k, v in (data.get("capabilities") or {}).items()},
        origin=origin,
    )
    _ = d.lowest
    return d


def override_dir(site: str) -> Path:
    """Where a researcher's approved local dialects for a site live (WP2.7)."""
    return home() / "overrides" / site / "dialects"


def load_dialects(folder: Path, *, overrides: Path | None = None) -> list[Dialect]:
    """The bundled dialects in ``folder``; local ones in ``overrides`` replace a bundled one of
    the same name or add a version. A local dialect that doesn't load is left out (the bundled
    ones still work), and ``hpcnav adapt list`` shows why."""
    by_name = {d.name: d for d in (load_dialect(p) for p in folder.glob("*.yaml"))}
    if not by_name:
        raise AdapterError(f"no dialect files in {folder}")
    if overrides is not None and overrides.is_dir():
        for p in sorted(overrides.glob("*.yaml")):
            try:
                local = load_dialect(p, origin="local")
            except (AdapterError, YAMLError):
                continue
            by_name[local.name] = local
    return sorted(by_name.values(), key=lambda d: d.lowest)


def pick_dialect(dialects: list[Dialect], version: str) -> tuple[Dialect, str | None]:
    """The dialect for a version, or the nearest older one with a warning (never a failure
    for a newer version). A version older than every dialect is an error."""
    try:
        v = Version(version)
    except InvalidVersion as exc:
        raise AdapterError(f"cannot read the scheduler version {version!r}") from exc
    for d in dialects:
        if v in d.versions:
            return d, None
    older = [d for d in dialects if d.lowest <= v]
    if not older:
        raise AdapterError(
            f"version {version} is older than every dialect (oldest: {dialects[0].name}); "
            "not supported"
        )
    nearest = older[-1]
    return nearest, f"no dialect for version {version}; using the {nearest.name} dialect"


class DialectAdapter(BaseAdapter):
    """An adapter whose version differences live in dialect files (``dialect_folder``).

    It picks the dialect for the version (the site config's until ``version()`` asks the
    scheduler), loads approved local dialects first, keeps the acting capabilities off for a
    version without a dialect, and notes in ``drift`` what it met that its dialect doesn't know.
    """

    dialect_folder: ClassVar[Path]
    acting_commands: ClassVar[Mapping[str, str]] = {}
    """Dialect commands that act, each with the word it must keep: an adapted dialect may
    rename how ``submit`` is spelled, never make it do something else (WP2.7)."""
    dialect: Dialect

    def __init__(self, site: Any, connection: Any, **kwargs: Any) -> None:
        super().__init__(site, connection, **kwargs)
        self.version_warning: str | None = None
        self.use_dialects(
            load_dialects(self.dialect_folder, overrides=override_dir(self.site.site))
        )

    def use_dialects(self, dialects: list[Dialect]) -> None:
        """Pick from these dialects from now on (``hpcnav adapt test`` passes a candidate)."""
        self._dialects = dialects
        expected = self.site.scheduler.version
        if not expected:
            self._use(dialects[-1], None)
            return
        try:
            self._pick(expected)
        except AdapterError as exc:
            # a candidate for a newer version, say: no acting until version() reads the real one
            self._use(dialects[-1], f"{exc}; the version is read before anything acts")

    VERSION_RECHECK_S: ClassVar[float] = 600.0

    def ensure_version(self) -> None:
        """Read the scheduler's version unless it was read in the last 10 minutes (before
        acting: the cluster may have been upgraded since the site config was written)."""
        if time.monotonic() - getattr(self, "_version_read", -1e9) > self.VERSION_RECHECK_S:
            self.version()
            self._version_read = time.monotonic()

    def _pick(self, version: str) -> None:
        dialect, warning = pick_dialect(self._dialects, version)
        self._use(dialect, warning, version)

    def _use(self, dialect: Dialect, warning: str | None, version: str | None = None) -> None:
        self.dialect, self.version_warning = dialect, warning
        site_flags = {
            "needs_ssh": self.capabilities.needs_ssh,
            "free_cpu_jobs": self.capabilities.free_cpu_jobs,
        }
        flags = {**dialect.capabilities, **site_flags}
        if warning:
            flags |= dict.fromkeys(ACTING_FLAGS, False)
        self.capabilities = self.default_capabilities.with_flags(flags)
        self.drift.version_seen(version, dialect.name if warning else None)

    @property
    def adapted_locally(self) -> bool:
        return self.dialect.origin == "local"


def get_path(obj: Any, path: str) -> Any:
    """Read ``a.b.c``, ``a.b[0].c`` or ``a.b[].c`` (every item) from parsed JSON."""
    current: list[Any] = [obj]
    many = False
    for part in path.split("."):
        name, index = part, None
        if part.endswith("]") and "[" in part:
            name, _, rest = part.partition("[")
            index = rest[:-1]
        nxt: list[Any] = []
        for item in current:
            value = item.get(name) if isinstance(item, dict) and name else item
            if index is None:
                nxt.append(value)
            elif index == "":
                many = True
                nxt.extend(value if isinstance(value, list) else [])
            elif isinstance(value, list) and -len(value) <= int(index) < len(value):
                nxt.append(value[int(index)])
            else:
                nxt.append(None)
        current = nxt
    return current if many else current[0]


def dialect_command(adapter: Any, key: str, **values: object) -> str | None:
    """A dialect command as one line, for a person or agent to run themselves to check a
    result; None when the adapter has no dialect or no such command."""
    d = getattr(adapter, "dialect", None)
    if d is None or key not in getattr(d, "commands", {}):
        return None
    try:
        return shlex.join(d.command(key, **values))
    except (KeyError, IndexError, ValueError):
        return None
