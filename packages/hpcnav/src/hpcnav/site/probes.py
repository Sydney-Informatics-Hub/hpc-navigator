"""The site kit, part two (§5B.4): ``hpcnav site probe`` runs a fixed list of read-only commands
on a cluster and saves what they answer, names removed, for drafting a site's config, its pack
and, for a new scheduler, an adapter.

The list for each scheduler family is data in ``hpcnav.adapters.probes`` (one module per family,
found by name under the ``hpcnav.probes`` entry point), so this module names no scheduler. A
site can't add a command to a list. Every command only prints (versions, help text, partitions,
the person's own jobs); ``refused`` checks each one again before it runs.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from hpcnav import plugins
from hpcnav.adapt.scrub import Scrubber, leaks
from hpcnav.connect import CommandNotFound, Connection
from hpcnav.resources import home
from hpcnav.site import safe
from hpcnav.site.config import SiteConfig

TIMEOUT_S = 60.0


@dataclass(frozen=True)
class Probe:
    id: str
    argv: tuple[str, ...]
    why: str

    @property
    def command(self) -> str:
        return shlex.join(self.argv)


def probe(id_: str, why: str, *argv: str) -> Probe:
    """One entry of a family's list: ``{project}`` in a word stands for the site's project."""
    return Probe(id_, argv, why)


def families() -> list[str]:
    return plugins.names("hpcnav.probes")


def probe_set(family: str) -> ModuleType:
    """The family's list (``PROBES``), its ``PROGRAMS`` and its usual ``CONNECTION``."""
    if family not in families():
        known = ", ".join(families()) or "none"
        raise ValueError(f"no probes for {family!r} (known: {known})")
    module: ModuleType = plugins.load("hpcnav.probes", family)
    return module


def default_connection(family: str) -> str:
    """How a cluster of this family is usually reached; ssh to a login node if unknown."""
    if family in families():
        return str(probe_set(family).CONNECTION)
    return "none" if family == "none" else "ssh"


def refused(family: str, argv: tuple[str, ...]) -> str | None:
    """Why this command may not be run as a probe, or None."""
    programs = probe_set(family).PROGRAMS
    if not argv or argv[0] not in programs:
        return f"{argv[0] if argv else 'an empty command'} is not a {family} command"
    return safe.refusal(argv)


def plan(family: str, site: SiteConfig) -> tuple[list[Probe], list[str]]:
    """The commands to run for this site, and what was left out and why."""
    project = site.scheduler.projects[0] if site.scheduler.projects else None
    use: list[Probe] = []
    skipped: list[str] = []
    for p in probe_set(family).PROBES:
        bad = refused(family, p.argv)  # checked as written: a project's name is not a command
        if bad:  # the list is wrong: say so rather than run it
            raise ValueError(f"probe {p.id}: {bad}")
        if "{project}" in p.command:
            if project is None:
                skipped.append(f"{p.id}: needs a project (scheduler.projects in your site config)")
                continue
            p = Probe(p.id, tuple(a.replace("{project}", project) for a in p.argv), p.why)
        use.append(p)
    return use, skipped


_VERSION = re.compile(r"\d+\.\d+(?:\.\d+)*")


def _version(text: str) -> str | None:
    m = _VERSION.search(text)
    return m.group(0) if m else None


def _names(site: SiteConfig) -> dict[str, list[str]]:
    users = [site.scheduler.ssh.user if site.scheduler.ssh else None, getpass.getuser()]
    users += [os.environ.get("USER"), os.environ.get("LOGNAME")]
    return {
        "user": [u for u in dict.fromkeys(users) if u and len(u) > 2],
        "project": list(site.scheduler.projects),
    }


def run_probes(
    family: str,
    site: SiteConfig,
    conn: Connection,
    *,
    folder: Path | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Run the plan over ``conn`` and save the answers in a new folder (never an old one).

    A command that isn't there, fails or times out is a result, not an error; a connection that
    needs the person first (sign-in, MFA) raises ``ConnectError`` with the fix, and nothing is
    saved. Answers are saved with names removed, and one that would still hold something
    identifying is withheld.
    """
    probes, skipped = plan(family, site)
    started = now()
    if folder is None:
        base = home() / "probes" / site.site / started.strftime("%Y%m%dT%H%M%SZ")
        folder, n = base, 1
        while folder.exists():  # an earlier run's answers are never overwritten
            n += 1
            folder = base.with_name(f"{base.name}-{n}")
    scrub = Scrubber(_names(site))
    rows: list[dict[str, Any]] = []
    version: str | None = None
    saved: dict[str, str] = {}
    for n, p in enumerate(probes, 1):
        row: dict[str, Any] = {"id": p.id, "command": p.command, "why": p.why}
        try:
            result = conn.run(list(p.argv), timeout=TIMEOUT_S)
        except CommandNotFound as exc:
            rows.append({**row, "status": "missing", "detail": str(exc)})
            continue
        row["returncode"] = result.returncode
        if result.timed_out:
            row["status"] = "timed_out"
        elif result.returncode != 0:
            row["status"] = "failed"
        else:
            row["status"] = "ok"
        if p.id == "version" and result.ok:
            version = _version(result.stdout + " " + result.stderr)
        stem = f"{n:02d}-{p.id}"
        suffix = "json" if "--json" in p.argv else "txt"
        for kind, text in (("out", result.stdout), ("err", result.stderr)):
            if not text.strip():
                continue
            rel = f"{stem}.{suffix}" if kind == "out" else f"{stem}.err"
            clean = scrub.file(rel, text)
            found = leaks(clean)
            if found:
                row["status"] = "withheld"
                row["detail"] = f"the answer would still hold {', '.join(found)}"
                continue
            saved[rel] = clean
            row["file" if kind == "out" else "error_file"] = rel
        rows.append(row)
    index = {
        "site": site.site,
        "family": family,
        "version": version,
        "probed_at": started.isoformat(timespec="seconds"),
        "connection": conn.describe(),
        "skipped": skipped,
        "probes": rows,
    }
    folder.mkdir(parents=True, exist_ok=True)
    for rel, text in saved.items():
        (folder / rel).write_text(text, encoding="utf-8")
    (folder / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    return {**index, "folder": str(folder)}


__all__ = [
    "Probe",
    "default_connection",
    "families",
    "plan",
    "probe",
    "probe_set",
    "refused",
    "run_probes",
]
