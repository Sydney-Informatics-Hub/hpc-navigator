"""Known error messages, explained: a one-line cause and fix for lines in a log tail.

Entries come from the site's pack (``pack/errors.yaml``), the domain packs the researcher turned
on and ``hpcnav.known_errors`` plugins named after one of those or a configured site (WP2.8), and
a few generic ones shipped here; the same files feed the dashboard, ``hpcnav logs`` and the agent
skill, so they never disagree (§5B.1). Entries tagged ``inferred`` are left out until a person
confirms them. Log text is untrusted: it is only matched, never acted on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from hpcnav.site.pack import KnownError, Pack, Source

GENERIC: list[KnownError] = [
    KnownError(
        id="cuda-out-of-memory",
        pattern=r"CUDA out of memory|OutOfMemoryError: CUDA",
        cause="The GPU ran out of memory",
        fix="Use a smaller batch (or gradient accumulation), mixed precision, or a GPU with "
        "more memory",
        source=Source(tag="docs", url="https://pytorch.org/docs/stable/notes/cuda.html"),
    ),
    KnownError(
        id="no-space-left",
        pattern=r"No space left on device|\[Errno 28\]",
        cause="The disk or storage being written to is full",
        fix="Free space or write to storage with room; check the quota",
        source=Source(tag="docs", url="https://man7.org/linux/man-pages/man3/errno.3.html"),
    ),
    KnownError(
        id="module-not-found",
        pattern=r"ModuleNotFoundError: No module named",
        cause="A Python package is missing from the job's environment",
        fix="Install it in the image or environment the job uses",
        source=Source(
            tag="docs", url="https://docs.python.org/3/library/exceptions.html#ModuleNotFoundError"
        ),
    ),
]


@dataclass(frozen=True)
class Match:
    entry: KnownError
    line_no: int
    line: str


def entries(pack: Pack | None = None) -> list[KnownError]:
    """The site's active entries first (they know the site best), then the enabled domains'
    and plugins', then the generic ones. An id already taken is left out."""
    from hpcnav import domains

    out = list(pack.active_errors() if pack else [])
    try:
        more = domains.known_errors()
    except domains.DomainError:
        more = []
    for e in [*more, *GENERIC]:
        if e.id not in {x.id for x in out}:
            out.append(e)
    return out


def explain(text: str, pack: Pack | None = None, *, limit: int = 3) -> list[Match]:
    """Known errors in ``text``, most recent first, one match per entry."""
    compiled = [(e, re.compile(e.pattern)) for e in entries(pack)]
    found: list[Match] = []
    seen: set[str] = set()
    lines = text.splitlines()
    for n in range(len(lines) - 1, -1, -1):
        for entry, rx in compiled:
            if entry.id not in seen and rx.search(lines[n]):
                seen.add(entry.id)
                found.append(Match(entry, n + 1, lines[n].strip()[:300]))
        if len(found) >= limit:
            break
    return found
