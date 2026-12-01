"""Environments researchers run jobs in (a PVC venv's Python, or an image), registered with
``hpcnav env add`` so ``hpcnav doctor`` can say whether each suits the current driver. Kept in
the store's settings; the checks themselves arrive as ``check.result`` events."""

from __future__ import annotations

import shlex
from dataclasses import asdict, dataclass

from hpcnav.events import Event
from hpcnav.store import Store


@dataclass(frozen=True)
class Environment:
    name: str
    python: str
    """The Python inside the job, e.g. ``$WORKDIR/venvs/esm/bin/python``."""
    image: str | None = None


def _key(site: str) -> str:
    return f"envs.{site}"


def list_envs(site: str, store: Store | None = None) -> list[Environment]:
    s = store or Store()
    try:
        return [Environment(**e) for e in s.get_setting(_key(site), [])]
    finally:
        if store is None:
            s.close()


def add_env(site: str, env: Environment, store: Store | None = None) -> bool:
    """Register or replace one; True if it was new."""
    s = store or Store()
    try:
        current = [e for e in list_envs(site, s) if e.name != env.name]
        new = len(current) == len(list_envs(site, s))
        s.set_setting(_key(site), [asdict(e) for e in [*current, env]])
        return new
    finally:
        if store is None:
            s.close()


def last_result(site: str, name: str, store: Store | None = None) -> Event | None:
    s = store or Store()
    try:
        results = [
            e
            for e in s.events(site=site, kind="check.result")
            if e.subject is not None and e.subject.name == f"env:{name}"
        ]
        return results[-1] if results else None
    finally:
        if store is None:
            s.close()


def check_command(env: Environment, driver: str | None) -> str:
    argv = [env.python, "-m", "hpcnav_job.envcheck", "--name", env.name]
    if driver:
        argv += ["--driver", driver]
    return "hpcnav-run -- " + shlex.join(argv)
