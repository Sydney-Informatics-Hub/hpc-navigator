"""Progress readers (WP2.8): turn a file a tool writes on shared storage into progress, for tools
that don't call ``progress()``. Reviewed code, registered under ``hpcnav.progress_readers``; a
domain pack's ``readers.yaml`` says which reader reads which files of which tool's jobs.

A reader gets the file's text and returns a ``Reading``, or None when it can't tell. The text is
data: a reader only parses it, never runs or follows anything in it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class Group:
    """Progress of one part of the work, such as one sample of a pipeline run."""

    name: str
    done: int
    failed: int = 0
    total: int | None = None


@dataclass(frozen=True)
class Reading:
    done: float
    unit: str
    total: float | None = None
    failed: int = 0
    groups: list[Group] = field(default_factory=list)

    def payload(self) -> dict[str, Any]:
        """As a ``progress`` event's payload (its extra fields are allowed by the schema)."""
        out = asdict(self)
        if not self.groups:
            del out["groups"]
        return out


class Reader(Protocol):
    plugin_api: int
    name: str

    def read(self, text: str) -> Reading | None: ...


def table(text: str) -> tuple[list[str], list[list[str]]]:
    """A tab-separated file with a header line: (columns, rows), ragged rows padded."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [], []
    head = lines[0].split("\t")
    rows = []
    for ln in lines[1:]:
        cells = ln.split("\t")
        rows.append(cells + [""] * (len(head) - len(cells)))
    return head, rows
