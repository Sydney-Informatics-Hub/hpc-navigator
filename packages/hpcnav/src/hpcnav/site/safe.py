"""Whether a command from a data file may run as a read-only check on a cluster.

Two places run commands that a site's files name: ``hpcnav doctor`` (a pack's ``checks.yaml``)
and ``hpcnav site probe`` (a fixed list in code). Both are meant to read. This is the shared,
deliberately blunt test: a command that names a word which acts is refused, however it is
meant, unless it only asks for help or a version.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterable, Sequence

from hpcnav.site.pack import BlockedCommand

ACTING_WORDS = frozenset(
    {
        *("submit", "delete", "cancel", "suspend", "resume", "stop", "kill", "update"),
        *("requeue", "hold", "release", "create", "set", "login", "logout"),
        *("sbatch", "scancel", "srun", "salloc"),
        *("qsub", "qdel", "qhold", "qrls", "qalter", "qmove", "qmsg", "qsig"),
        *("rm", "mv", "cp", "dd", "chmod", "chown", "sudo"),
    }
)
"""Scheduler verbs and shell commands that change something. ``show`` is not among them, so
``scontrol show config`` passes."""

READS = frozenset({"--help", "-h", "--version", "-V", "--helpformat"})
"""A command ending in one of these only prints, whatever else it names."""


def acting_words(argv: Sequence[str]) -> list[str]:
    """The words in ``argv`` that act, or none if it only asks for help or a version."""
    if argv and argv[-1] in READS:
        return []
    return sorted({a.lower() for a in argv if not a.startswith("-")} & ACTING_WORDS)


def refusal(argv: Sequence[str], blocked: Iterable[BlockedCommand] = ()) -> str | None:
    """Why this command may not run as a read-only check, or None."""
    text = " ".join(argv)
    for b in blocked:
        if fnmatch.fnmatchcase(text, b.pattern):
            return f"{text} is one of the site's blocked commands ({b.id}): {b.why}"
    words = acting_words(argv)
    if words:
        return f"{text} names {', '.join(words)}, which acts"
    return None
