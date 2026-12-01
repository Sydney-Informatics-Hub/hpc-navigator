"""Institutions: what a university or institute offers its researchers, and how to get in.

A cluster's own facts live in its site pack (``hpcnav.site``). This is the layer above, for a
researcher who has set nothing up yet: one page per institution, ``institutions/<id>.md``, that
lists the clusters and other facilities its people can use, who may use each, the route in *at
this institution* (a cluster can serve several, and the route differs), and who to ask. A
facility names its HPC Navigator site, if there is one, so ``hpcnav site add`` is the next step.

A page is YAML front matter (what code reads, every entry with its source: docs, observed,
confirmed or inferred) and Markdown for people and agents. It is data only, read on this
machine; nothing about the researcher is sent anywhere or used to guess their institution.
Pages ship with HPC Navigator (``institutions/`` in the repository). One dropped into
``~/.hpcnav/institutions/`` is read too, so a university's team can offer theirs before it is
reviewed upstream; a bundled page of the same id wins.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from hpcnav.resources import home, institutions_dir
from hpcnav.site.pack import Contact, _Entry
from hpcnav.yamlio import YAMLError, load_yaml

ID = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
STALE_AFTER_DAYS = 365
"""A page nobody has reviewed for this long says so: access routes and rates change."""

Kind = Literal["gpu", "cpu", "storage", "cloud", "other"]
Origin = Literal["bundled", "local"]


class InstitutionError(ValueError):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Facility(_Entry):
    name: str
    kind: Kind = "other"
    about: str
    """What it is and who runs it, in a sentence or two."""
    eligible: str | None = None
    """Who may use it at this institution."""
    access: str | None = None
    """The route in, at this institution: the steps, in a short paragraph. The Markdown below
    the front matter can say more."""
    site: str | None = None
    """The HPC Navigator site for it, if one exists: ``hpcnav site add NAME`` is the next step."""
    url: str | None = None


class Institution(_Strict):
    institution: str = Field(pattern=ID.pattern)
    name: str
    updated: _dt.date
    """When a person last checked this page against the institution's own pages."""
    facilities: list[Facility] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)
    text: str = ""

    def stale(self, today: _dt.date) -> bool:
        return (today - self.updated).days > STALE_AFTER_DAYS

    def unconfirmed(self) -> list[_Entry]:
        """Entries whose source is a guess: shown, marked, and never relied on."""
        return [e for e in (*self.facilities, *self.contacts) if not e.source.drives_behaviour]


@dataclass(frozen=True)
class Listed:
    id: str
    origin: Origin
    path: Path
    institution: Institution | None = None
    error: str | None = None


def parse(text: str, *, source: Path | str = "<page>") -> Institution:
    """A page's text: front matter, then Markdown. Raises InstitutionError."""
    if not text.startswith("---\n"):
        raise InstitutionError(f"{source}: the page must start with a --- front matter line")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise InstitutionError(f"{source}: the front matter has no closing --- line")
    try:
        front = load_yaml(text[4:end]) or {}
    except YAMLError as exc:
        raise InstitutionError(f"{source}: {exc}") from exc
    if not isinstance(front, dict):
        raise InstitutionError(f"{source}: the front matter must be a YAML mapping")
    try:
        page = Institution.model_validate({**front, "text": text[end + 5 :].strip() + "\n"})
    except ValidationError as exc:
        raise InstitutionError(f"{source}: {exc}") from exc
    seen: set[str] = set()
    for entry in (*page.facilities, *page.contacts):
        if entry.id in seen:
            raise InstitutionError(f"{source}: id {entry.id!r} used twice")
        seen.add(entry.id)
    return page


def local_dir() -> Path:
    return home() / "institutions"


def _read(path: Path, origin: Origin) -> Listed:
    try:
        page = parse(path.read_text(encoding="utf-8"), source=path)
        if page.institution != path.stem:
            raise InstitutionError(
                f"{path}: institution is {page.institution!r}, so the file must be named "
                f"{page.institution}.md"
            )
    except (OSError, InstitutionError) as exc:
        return Listed(path.stem, origin, path, error=str(exc))
    return Listed(path.stem, origin, path, institution=page)


def listed() -> list[Listed]:
    """Every page that can be read: bundled ones, then local ones with another id. A broken
    page is listed with its error, so one bad file hides no other."""
    out: list[Listed] = []
    taken: set[str] = set()
    folders: tuple[tuple[Origin, Path], ...] = (
        ("bundled", institutions_dir()),
        ("local", local_dir()),
    )
    for origin, folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            if path.stem.startswith(("_", ".")) or path.stem in taken or not ID.match(path.stem):
                continue
            taken.add(path.stem)
            out.append(_read(path, origin))
    return out


def load(institution_id: str) -> Listed | None:
    return next((p for p in listed() if p.id == institution_id), None)


def known_sites() -> set[str]:
    """The HPC Navigator sites that can be added (bundled, packaged or made here)."""
    from hpcnav.site import available_sites

    return {s.name for s in available_sites()}
