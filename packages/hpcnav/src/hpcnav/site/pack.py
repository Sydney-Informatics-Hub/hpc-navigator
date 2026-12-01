"""Site packs (level 1, §5B.1): quirks, error -> fix table, human-only steps, facts and simple
doctor checks, each entry tagged with where it came from (§5B.6).

An entry tagged ``inferred`` is shown but never drives behaviour until a person confirms it.
"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from hpcnav.howto import HowTo, HowToError, load_dir
from hpcnav.yamlio import YAMLError, load_yaml

Tag = Literal["docs", "observed", "confirmed", "inferred"]


class PackError(ValueError):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_Strict):
    tag: Tag
    url: str | None = None
    command: str | None = None
    date: str | None = None
    platform: str | None = None
    by: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _enough(self) -> Source:
        need = {"docs": ["url"], "observed": ["date"], "confirmed": ["by", "date"], "inferred": []}
        missing = [k for k in need[self.tag] if not getattr(self, k)]
        if missing:
            raise ValueError(f"a {self.tag!r} source needs {', '.join(missing)}")
        return self

    @property
    def drives_behaviour(self) -> bool:
        return self.tag != "inferred"


class _Entry(_Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    source: Source


class Quirk(_Entry):
    behaviour: str
    evidence: str | None = None
    """Evidence code from the onboarding guide's improvement list (P1, P2, ...)."""
    what_to_do: str


class KnownError(_Entry):
    pattern: str
    """A regular expression matched against log tails."""
    cause: str
    fix: str

    @model_validator(mode="after")
    def _regex(self) -> KnownError:
        try:
            re.compile(self.pattern)
        except re.error as exc:
            raise ValueError(f"pattern is not a valid regular expression: {exc}") from exc
        return self


class HumanStep(_Entry):
    step: str
    why: str
    command: str | None = None


class Fact(_Entry):
    statement: str


class Expect(_Strict):
    returncode: int | None = 0
    stdout_contains: str | None = None


class DataCheck(_Entry):
    """A doctor check written as data: a read-only command, the answer expected, the fix."""

    title: str
    command: list[str] = Field(min_length=1)
    expect: Expect = Field(default_factory=Expect)
    fix: str


class BlockedCommand(_Entry):
    """A scheduler command that acts, which agent settings deny (``*`` matches any text)."""

    pattern: str
    """For glob-style rules (Claude Code): ``*`` matches any text."""
    prefixes: list[list[str | list[str]]] = Field(default_factory=list)
    """For prefix rules (Codex): literal tokens in order; a list means any one of them."""
    why: str


class ReadCommand(_Entry):
    """A scheduler command that only reads, which agent settings allow without asking, so the
    agent can check a fact for itself (E1, 2026-11-05). Only entries whose source drives
    behaviour (docs, observed, confirmed) become allow rules: an inferred one can't widen what
    an agent may run."""

    pattern: str
    """For glob-style rules (Claude Code): ``*`` matches any text."""
    prefixes: list[list[str | list[str]]] = Field(default_factory=list)
    """For prefix rules (Codex): literal tokens in order; a list means any one of them."""
    why: str


SETUP_FIELDS = re.compile(
    r"^(scheduler\.projects|scheduler\.ssh\.user|storage\.(claim|mount|workdir)"
    r"|transfer\.remotes\.[a-z0-9_-]+\.(host|user))$"
)
"""The config fields ``hpcnav setup`` may fill from a researcher's answer: who they are and
where their things are, never approvals, limits or blocked commands."""


class SetupQuestion(_Entry):
    """What ``hpcnav setup`` asks a researcher who adds this site; the answer fills one field of
    their copy of ``site.yaml``. ``{id}`` in a default is an earlier answer, so a default can
    follow from the project. A default from an ``inferred`` source is only offered, not used."""

    field: str
    ask: str
    help: str | None = None
    default: str | None = None
    pattern: str | None = None
    """A regular expression the answer must match."""

    @model_validator(mode="after")
    def _check(self) -> SetupQuestion:
        if not SETUP_FIELDS.match(self.field):
            raise ValueError(
                f"setup may not fill {self.field!r}: only the researcher's project, user name "
                "and storage folders"
            )
        if self.pattern is not None:
            try:
                re.compile(self.pattern)
            except re.error as exc:
                raise ValueError(f"pattern is not a valid regular expression: {exc}") from exc
        return self


class Round(_Entry):
    """An allocation round: when applications open and close."""

    name: str
    opens: _dt.date | None = None
    closes: _dt.date
    url: str | None = None


class Contact(_Entry):
    name: str
    about: str
    url: str | None = None
    email: str | None = None


class Access(_Strict):
    """``access.md``: how to get an account and an allocation (WP2.6). Its YAML front matter
    holds what code uses (rounds and contacts, each with a source); the Markdown below is for
    people and agents, each fact marked with its source in the text."""

    rounds: list[Round] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)
    text: str = ""

    def rounds_closing(self, today: _dt.date, within_days: int) -> list[Round]:
        """Rounds that close within the days given, from sources that may drive behaviour."""
        return [
            r
            for r in self.rounds
            if r.source.drives_behaviour and 0 <= (r.closes - today).days <= within_days
        ]


class Pack(_Strict):
    quirks: list[Quirk] = Field(default_factory=list)
    errors: list[KnownError] = Field(default_factory=list)
    human_steps: list[HumanStep] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    checks: list[DataCheck] = Field(default_factory=list)
    blocked_commands: list[BlockedCommand] = Field(default_factory=list)
    read_commands: list[ReadCommand] = Field(default_factory=list)
    setup: list[SetupQuestion] = Field(default_factory=list)
    howto: list[HowTo] = Field(default_factory=list)
    """How-to pages in ``howto/`` (``hpcnav.howto``): prose the agent reads when it needs it."""
    access: Access | None = None

    def active_errors(self) -> list[KnownError]:
        return [e for e in self.errors if e.source.drives_behaviour]

    def active_checks(self) -> list[DataCheck]:
        return [c for c in self.checks if c.source.drives_behaviour]

    def unconfirmed(self) -> list[_Entry]:
        everything: list[_Entry] = [
            *self.quirks,
            *self.errors,
            *self.human_steps,
            *self.facts,
            *self.checks,
            *self.blocked_commands,
            *self.read_commands,
            *self.setup,
            *(self.access.rounds if self.access else []),
            *(self.access.contacts if self.access else []),
        ]
        return [e for e in everything if not e.source.drives_behaviour]


_FILES = {
    "quirks": "quirks.yaml",
    "errors": "errors.yaml",
    "human_steps": "human_steps.yaml",
    "facts": "facts.yaml",
    "checks": "checks.yaml",
    "blocked_commands": "blocked_commands.yaml",
    "read_commands": "read_commands.yaml",
    "setup": "setup.yaml",
}


def load_pack(folder: Path) -> Pack:
    """Load ``<site>/pack/``. Missing files are empty; each file holds a YAML list."""
    data: dict[str, list[object]] = {}
    for key, name in _FILES.items():
        path = folder / name
        if not path.exists():
            continue
        try:
            items = load_yaml(path.read_text(encoding="utf-8")) or []
        except YAMLError as exc:
            raise PackError(f"{path}: {exc}") from exc
        if not isinstance(items, list):
            raise PackError(f"{path}: must hold a YAML list")
        data[key] = items
    try:
        data["howto"] = load_dir(folder / "howto", "site")  # type: ignore[assignment]
    except HowToError as exc:
        raise PackError(str(exc)) from exc
    access = folder / "access.md"
    if access.exists():
        data["access"] = _access(access)  # type: ignore[assignment]
    try:
        pack = Pack.model_validate(data)
    except ValidationError as exc:
        raise PackError(f"{folder}: {exc}") from exc
    seen: set[str] = set()
    everything: list[_Entry] = [
        *pack.quirks,
        *pack.errors,
        *pack.human_steps,
        *pack.facts,
        *pack.checks,
        *pack.blocked_commands,
        *pack.read_commands,
        *pack.setup,
        *(pack.access.rounds if pack.access else []),
        *(pack.access.contacts if pack.access else []),
    ]
    for entry in everything:
        if entry.id in seen:
            raise PackError(f"{folder}: id {entry.id!r} used twice")
        seen.add(entry.id)
    return pack


def _access(path: Path) -> dict[str, object]:
    """Front matter (between ``---`` lines at the top) and the Markdown after it."""
    text = path.read_text(encoding="utf-8")
    front: dict[str, object] = {}
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end < 0:
            raise PackError(f"{path}: the front matter has no closing --- line")
        try:
            loaded = load_yaml(text[4:end]) or {}
        except YAMLError as exc:
            raise PackError(f"{path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise PackError(f"{path}: the front matter must be a YAML mapping")
        front, text = loaded, text[end + 5 :]
    return {**front, "text": text.strip() + "\n"}


def active_blocked(pack: Pack) -> list[BlockedCommand]:
    """Blocked commands, inferred ones included: blocking more is the safe direction."""
    return list(pack.blocked_commands)
