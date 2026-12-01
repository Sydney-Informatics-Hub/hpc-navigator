"""How-to pages (2026-11-06): know-how the agent reads when a task needs it, as Markdown.

Prose for what the agent should read and judge; structure (the site pack's facts, errors,
quirks, steps and checks) only where code also uses it. A page is a Markdown file with YAML
front matter::

    ---
    id: python-environments
    title: Python packages, environments and images
    when: setting up packages, a virtual environment or a container image
    source: {tag: docs, url: "https://..."}
    ---
    The how-to, written to act through hpcnav and read through anything.

Pages come from four layers, read in this order, and a later page with the same ``id``
replaces an earlier one: general (``agent-guide/howto/``), the site (``<site>/pack/howto/``),
the domain packs turned on (``<domain>/howto/``), and the researcher's own, added through
``hpcnav adapt start --kind howto`` with one approval. Scripts a page names ship beside it
(``scripts/``) from the reviewed layers only: general and domain packs. An ``inferred`` page
is listed as unconfirmed and never bundled.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from hpcnav.yamlio import YAMLError, load_yaml

Layer = Literal["general", "site", "domain", "yours"]
MAX_BYTES = 20_000
"""A page longer than this is refused from a researcher's addition (a guardrail on size)."""


class HowToError(ValueError):
    pass


class HowTo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")
    title: str = Field(min_length=1)
    when: str = Field(min_length=1)
    """When to read it, in one line: the situations, not a summary."""
    source: dict[str, object]
    """Where it comes from, as a site pack entry's source (``tag``, then ``url``, ``date`` ...)."""
    text: str = Field(min_length=1)
    layer: Layer = "general"
    replaced: Layer | None = None
    """The layer of the page this one replaced, if any."""

    @property
    def confirmed(self) -> bool:
        return self.source.get("tag") != "inferred"

    @property
    def path(self) -> str:
        """Where the agent files put it, beside the instructions."""
        return f"howto/{self.id}.md"

    def rendered(self) -> str:
        """The page as the agent reads it: a title line, where it comes from, the text."""
        src = self.source
        where = ", ".join(str(src[k]) for k in ("url", "note", "date", "by") if src.get(k))
        mark = ""
        if self.layer == "yours":
            mark = " (your version)" if self.replaced else " (added by you)"
        return (
            f"# {self.title}{mark}\n\nRead when: {self.when}.\n"
            f"Source: {src.get('tag')}{': ' + where if where else ''}.\n\n{self.text.strip()}\n"
        )


def split_front_matter(text: str, where: str) -> tuple[dict[str, object], str]:
    """YAML front matter between ``---`` lines at the top, and the Markdown after it."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        raise HowToError(f"{where}: the front matter has no closing --- line")
    try:
        loaded = load_yaml(text[4:end]) or {}
    except YAMLError as exc:
        raise HowToError(f"{where}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise HowToError(f"{where}: the front matter must be a YAML mapping")
    return loaded, text[end + 5 :]


def parse_page(text: str, where: str, layer: Layer) -> HowTo:
    front, body = split_front_matter(text, where)
    if not front:
        raise HowToError(
            f"{where}: a how-to page starts with front matter (id, title, when, source)"
        )
    try:
        page = HowTo.model_validate({**front, "text": body.strip() + "\n", "layer": layer})
    except ValidationError as exc:
        msgs = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'top'}: {e['msg']}" for e in exc.errors()[:5]
        )
        raise HowToError(f"{where}: {msgs}") from exc
    _check_source(page, where)
    return page


def _check_source(page: HowTo, where: str) -> None:
    need = {"docs": ["url"], "observed": ["date"], "confirmed": ["by", "date"], "inferred": []}
    tag = page.source.get("tag")
    if tag not in need:
        raise HowToError(f"{where}: source.tag must be one of {', '.join(need)}")
    missing = [k for k in need[str(tag)] if not page.source.get(k)]
    if missing:
        raise HowToError(f"{where}: a {tag!r} source needs {', '.join(missing)}")


def load_dir(folder: Path, layer: Layer) -> list[HowTo]:
    """The pages in ``folder`` (``*.md``, sorted); none if it doesn't exist."""
    if not folder.is_dir():
        return []
    pages = []
    for path in sorted(folder.glob("*.md")):
        page = parse_page(path.read_text(encoding="utf-8"), str(path), layer)
        if page.id != path.stem:
            raise HowToError(f"{path}: id {page.id!r} must match the file name")
        pages.append(page)
    return pages


def load_scripts(folder: Path) -> dict[str, str]:
    """Scripts shipped beside the pages, by their path in the agent files (``scripts/<name>``)."""
    if not folder.is_dir():
        return {}
    return {
        f"scripts/{p.name}": p.read_text(encoding="utf-8")
        for p in sorted(folder.iterdir())
        if p.is_file() and not p.name.startswith(".")
    }


def merge(*layers: Iterable[HowTo]) -> list[HowTo]:
    """All layers' pages, a later page replacing an earlier one with the same id; in the order
    first seen."""
    out: dict[str, HowTo] = {}
    for pages in layers:
        for page in pages:
            old = out.get(page.id)
            out[page.id] = page.model_copy(update={"replaced": old.layer}) if old else page
    return list(out.values())
