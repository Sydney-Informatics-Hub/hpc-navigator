"""Progress from the files a tool writes (WP2.8), run by the event sync.

For each recent job submitted through HPC Navigator whose tool a domain turned on has a progress
reader for (``readers.yaml``), the sync reads the newest file matching the reader's patterns in
the job's working folder: directly where that folder is readable here, otherwise in the same
throwaway check job that reads the event files (``pod_sync.py``). Only regular files inside the
job's folder are read, at most ``MAX_BYTES`` each, and nothing is written there. The reader turns
the text into a ``progress`` event, stored when it changed. The text is data: it is parsed,
never run or followed.
"""

from __future__ import annotations

import glob
import os
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from hpcnav import domains, plugins
from hpcnav.events import format_time, new
from hpcnav.jobspec import expand, unexpanded
from hpcnav.readers import Reader, Reading
from hpcnav.site.config import SiteConfig
from hpcnav.store import Store

RECENT = timedelta(days=2)
"""Jobs submitted this recently are read; older ones have stopped writing."""
MAX_TARGETS = 8
MAX_BYTES = 4_000_000
SOURCE = "progress-reader"


@dataclass(frozen=True)
class Target:
    job_id: str
    name: str
    folder: str
    patterns: list[str]
    reader: str
    unit: str | None
    tool: str

    @property
    def key(self) -> str:
        return f"{self.job_id}:{self.reader}"

    def wire(self) -> dict[str, Any]:
        """What ``pod_sync.py`` needs to find the file."""
        return {"key": self.key, "dir": self.folder, "globs": self.patterns}


def targets(site: SiteConfig, store: Store, now: Any) -> list[Target]:
    """The recent jobs whose tool has a progress reader in a domain turned on, newest first."""
    enabled = domains.on()
    if not enabled:
        return []
    out: list[Target] = []
    env = site.storage.env()
    for row in store.submissions(site=site.site, since=format_time(now - RECENT)):
        launch = (row.get("spec") or {}).get("launch") or {}
        workdir = launch.get("workdir")
        if not workdir:
            continue
        folder = expand(workdir, env)
        if unexpanded(folder):
            continue
        matched = domains.match(domains.facts_from(launch, None), enabled)
        if matched is None:
            continue
        for use in domains.readers_for(matched, enabled):
            out.append(
                Target(
                    job_id=row["job_id"],
                    name=row["name"],
                    folder=folder,
                    patterns=use.files,
                    reader=use.reader,
                    unit=use.unit,
                    tool=matched.profile.tool,
                )
            )
        if len(out) >= MAX_TARGETS:
            break
    return out[:MAX_TARGETS]


def newest_file(folder: str, patterns: list[str]) -> str | None:
    """The newest regular file matching a pattern, inside ``folder`` (links out of it are not
    followed). The same rule as ``pod_sync.py``'s, for a folder readable here."""
    root = os.path.realpath(os.path.expanduser(folder))
    if not os.path.isdir(root):
        return None
    best: tuple[float, str] | None = None
    for pattern in patterns:
        for path in glob.glob(os.path.join(root, pattern)):
            real = os.path.realpath(path)
            if not real.startswith(root + os.sep) or not os.path.isfile(real):
                continue
            mtime = os.path.getmtime(real)
            if best is None or mtime > best[0]:
                best = (mtime, real)
    return best[1] if best else None


def read_local(target: Target) -> str | None:
    path = newest_file(target.folder, target.patterns)
    if path is None:
        return None
    with open(path, "rb") as fh:
        return fh.read(MAX_BYTES).decode("utf-8", "replace")


def reader(name: str) -> Reader:
    return plugins.load("hpcnav.progress_readers", name)  # type: ignore[no-any-return]


def record(site: SiteConfig, store: Store, target: Target, text: str) -> bool:
    """Read the text with the target's reader and store a ``progress`` event if it changed.
    A reader that fails or can't tell stores nothing."""
    try:
        reading: Reading | None = reader(target.reader).read(text)
    except Exception:  # a reader's bug must not stop the sync
        return False
    if reading is None:
        return False
    payload = {
        **reading.payload(),
        "unit": target.unit or reading.unit,
        "reader": target.reader,
        "tool": target.tool,
    }
    last = store.events(site=site.site, kind="progress", subject_id=target.job_id)
    mine = [e for e in last if e.source == SOURCE and e.payload.get("reader") == target.reader]
    if mine and _same(mine[-1].payload, payload):
        return False
    store.add(
        new(
            "progress",
            site=site.site,
            source=SOURCE,
            subject={"type": "workload", "name": target.name, "id": target.job_id},
            payload=payload,
        )
    )
    return True


def _same(old: dict[str, Any], new_: dict[str, Any]) -> bool:
    keys = ("done", "total", "failed", "groups")
    return all(old.get(k) == new_.get(k) for k in keys)


def sync_local(site: SiteConfig, store: Store, now: Any) -> int:
    """Read every target's file here; returns how many progress events were stored."""
    stored = 0
    for t in targets(site, store, now):
        text = read_local(t)
        if text is not None:
            stored += record(site, store, t, text)
    return stored


def hide_groups(payload: dict[str, Any]) -> dict[str, Any]:
    """For restricted projects: group names (sample names, barcodes) replaced by numbers."""
    groups = payload.get("groups")
    if not groups:
        return payload
    return {
        **payload,
        "groups": [{**g, "name": f"sample {i}"} for i, g in enumerate(groups, start=1)],
    }


__all__ = ["Target", "hide_groups", "newest_file", "record", "sync_local", "targets"]
