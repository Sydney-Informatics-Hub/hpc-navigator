"""The site kit, part one (§5B.4): ``hpcnav site new`` starts a site folder from the template.

The folder holds ``site.yaml``, ``pack/`` and ``questions.md``, and ``hooks.py`` when the folder
is meant for review (the repository or a package). One made on this machine is data only: its
``hooks.py`` would never be imported (``hpcnav.site``), so none is written.

Nothing is written without ``run=True``, and an existing folder is never touched.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from hpcnav import plugins
from hpcnav.site import SiteError, available_sites, local_sites_dir, site_folder, template_folder
from hpcnav.site.config import parse_site_config
from hpcnav.site.probes import default_connection
from hpcnav.yamlio import load_yaml

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
FAMILY = re.compile(r"^[a-z][a-z0-9_-]*$")

Where = Literal["checkout", "local", "out"]


@dataclass(frozen=True)
class NewSite:
    site: str
    folder: Path
    where: Where
    """``checkout``: ``sites/<name>/`` of a source checkout (for a pull request); ``local``: this
    machine's own site folders; ``out``: the folder the person named."""
    family: str
    scheduler_type: str
    """What went into ``scheduler.type``: the family if its adapter is installed, else ``none``."""
    connection: str
    files: list[str]
    created: bool
    """False for a dry run, and when the folder was already there."""
    exists: bool
    notes: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)


def checkout_root(start: Path) -> Path | None:
    """The source checkout of HPC Navigator that ``start`` is in, if any."""
    for p in (start, *start.parents):
        if (p / "packages" / "hpcnav" / "pyproject.toml").is_file() and (
            p / "sites" / "_template"
        ).is_dir():
            return p
    return None


def _render_config(
    text: str, name: str, display_name: str, family: str, scheduler_type: str, connection: str
) -> str:
    def line(pattern: str, replacement: str, source: str) -> str:
        out, n = re.subn(pattern, lambda _m: replacement, source, count=1, flags=re.M)
        if n != 1:  # the template changed and this file no longer matches it
            raise SiteError(f"the site template has no line matching {pattern!r}")
        return out

    text = line(r"^site: <name>", f"site: {name}", text)
    text = line(
        r"^display_name: <Cluster name, Institution>.*$",
        f"display_name: {json.dumps(display_name)}  # cluster, institution (set by site new)",
        text,
    )
    if scheduler_type == family:
        text = line(r"^  type: <family>", f"  type: {family}", text)
    else:
        text = line(
            r"^  type: <family>.*$",
            f"  type: none                     # {family} is the scheduler, but no adapter for it "
            "is installed yet; see docs/add-your-site.md (set by site new)",
            text,
        )
    text = line(
        r"^  connection: <local_cli\|ssh\|rest\|none>.*$",
        f"  connection: {connection:<16} # local_cli | ssh | rest | none (set by site new)",
        text,
    )
    if connection == "ssh":
        text = line(
            r"^  ssh: null.*$",
            "  ssh:\n"
            "    host: login.example.org      # replace: the login node's address\n"
            "    user: null                   # your username there, if not the same as here\n"
            "    persist: 4h                  # how long one sign-in is reused (set by site new)",
            text,
        )
    return text


def _blank_folder(folder: Path) -> bool:
    return not folder.exists() or (folder.is_dir() and not any(folder.iterdir()))


def new_site(
    name: str,
    scheduler: str,
    *,
    display_name: str | None = None,
    out: Path | None = None,
    run: bool = False,
    cwd: Path | None = None,
) -> NewSite:
    """Plan (or, with ``run``, write) a new site folder. Raises SiteError."""
    if not NAME.match(name):
        raise SiteError(
            f"{name!r} is not a site name: use lowercase letters, digits, - and _, "
            "starting with a letter or digit"
        )
    family = scheduler.strip().lower()
    if not FAMILY.match(family):
        raise SiteError(
            f"{scheduler!r} is not a scheduler family name: use lowercase letters, digits, - and _"
        )
    where: Where
    if out is not None:
        folder, where = out.expanduser().resolve(), "out"
    elif (root := checkout_root((cwd or Path.cwd()).resolve())) is not None:
        folder, where = root / "sites" / name, "checkout"
    else:
        folder, where = local_sites_dir() / name, "local"

    known = next((s for s in available_sites() if s.name == name), None)
    taken = site_folder(name) if known else None
    if known and (taken is None or taken.resolve() != folder):
        raise SiteError(f"a site called {name!r} already exists ({known.origin}: {known.where})")
    exists = (folder / "site.yaml").is_file()
    if not exists and not _blank_folder(folder):
        raise SiteError(f"{folder} already exists and is not a site folder; it was left alone")

    has_adapter = family in plugins.names("hpcnav.adapters")
    scheduler_type = family if has_adapter else "none"
    connection = default_connection(family)
    template = template_folder()
    config = _render_config(
        (template / "site.yaml").read_text(encoding="utf-8"),
        name,
        display_name or name,
        family,
        scheduler_type,
        connection,
    )
    config_data, _ = parse_site_config(load_yaml(config), source="the new site.yaml")
    if config_data.site != name:  # the template and this code have drifted apart
        raise SiteError(f"the site template rendered as {config_data.site!r}, not {name!r}")

    pack = sorted(p.name for p in (template / "pack").iterdir() if p.is_file())
    files = ["site.yaml", "questions.md", *(f"pack/{n}" for n in pack)]
    if where != "local":
        files.append("hooks.py")

    notes = []
    if not has_adapter:
        notes.append(
            f"No adapter for {family} is installed, so the site starts with scheduler.type none: "
            "no queue state and no commands that act. What jobs write themselves (progress, "
            "checkpoints, GPU use, guards) still shows when storage.events_dir is a folder this "
            "computer can read, such as on the login node; fetching it from elsewhere takes an "
            "adapter. See docs/add-your-site.md."
        )
    if where == "out":
        notes.append(
            f"hpcnav does not look in {folder.parent}: to use it here, move the folder to "
            f"{local_sites_dir()}"
        )
    if where == "local":
        notes.append(
            "This folder is data only (site.yaml and pack/): hpcnav never imports a hooks.py "
            "from it. To add one, contribute the folder for review."
        )
    steps = [
        f"Fill in {folder / 'site.yaml'} from the cluster's documentation (the placeholders and "
        "empty lists), and answer questions.md with the people who run it.",
        f"hpcnav site add {name}   # your own copy of the config, with your account in it",
    ]
    probe = f"hpcnav site probe {name}" + (f" --scheduler {family}" if not has_adapter else "")
    steps.append(f"{probe} --run   # once you can reach the cluster: read-only commands, saved")
    if where == "checkout":
        steps.append(f"A pull request may change only sites/{name}/ (CODEOWNERS and CI check it).")

    created = False
    if run and not exists:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            (folder / "site.yaml").write_text(config, encoding="utf-8")
            for rel in files[1:]:
                dest = folder / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(template / rel, dest)
        except OSError as exc:
            raise SiteError(f"could not write {folder}: {exc}") from exc
        created = True
    return NewSite(
        site=name,
        folder=folder,
        where=where,
        family=family,
        scheduler_type=scheduler_type,
        connection=connection,
        files=files,
        created=created,
        exists=exists,
        notes=notes,
        next_steps=steps,
    )
