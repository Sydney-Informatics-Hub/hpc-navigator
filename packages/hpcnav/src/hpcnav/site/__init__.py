"""Sites: folders that describe one cluster each (§5B), and the user's own configs (§5A.5).

- A **site folder** (``sites/<name>/`` in the repository, or the same folder in a package
  registered under ``hpcnav.sites``) holds ``site.yaml`` (a template), ``pack/`` and ``hooks.py``.
- A **local site folder** (``~/.hpcnav/site-folders/<name>/``) is a site's own folder on one
  machine, made by ``hpcnav site new`` for a cluster that isn't bundled yet. It carries data only
  (``site.yaml`` and ``pack/``): its ``hooks.py``, if any, is never imported, because nobody has
  reviewed it. A reviewed folder joins ``sites/`` in the repository, or ships in a package.
- A **user config** (``~/.hpcnav/sites/<name>.yaml``) is the researcher's copy of a template,
  made by ``hpcnav site add <name>`` and edited by them.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from hpcnav import plugins
from hpcnav.resources import home, sites_dir
from hpcnav.site.config import (
    Approvals,
    SiteConfig,
    SiteConfigError,
    cap_approvals,
    load_site_config,
    parse_site_config,
)
from hpcnav.site.hooks import SiteHooks, load_hooks
from hpcnav.site.pack import Pack, PackError, load_pack

__all__ = [
    "AvailableSite",
    "ConfiguredSite",
    "SiteConfig",
    "SiteConfigError",
    "SiteError",
    "add_site",
    "available_sites",
    "configured_sites",
    "load_site_config",
    "local_sites_dir",
    "parse_site_config",
    "released_approvals",
    "resolve_sites",
    "site_folder",
    "site_hooks",
    "site_origin",
    "site_pack",
    "user_sites_dir",
]


class SiteError(RuntimeError):
    pass


Origin = Literal["bundled", "package", "local"]


@dataclass(frozen=True)
class AvailableSite:
    name: str
    origin: Origin
    where: str


@dataclass
class ConfiguredSite:
    name: str
    path: Path
    config: SiteConfig | None = None
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.config is not None and not self.errors


def user_sites_dir() -> Path:
    return home() / "sites"


def _bundled() -> dict[str, Path]:
    return {
        p.name: p
        for p in sorted(sites_dir().iterdir())
        if p.is_dir() and not p.name.startswith(("_", ".")) and (p / "site.yaml").exists()
    }


def template_folder() -> Path:
    return sites_dir() / "_template"


def local_sites_dir() -> Path:
    """Where ``hpcnav site new`` puts a site that isn't in the repository or a package."""
    return home() / "site-folders"


def _local() -> dict[str, Path]:
    folder = local_sites_dir()
    if not folder.is_dir():
        return {}
    return {
        p.name: p
        for p in sorted(folder.iterdir())
        if p.is_dir() and not p.name.startswith(("_", ".")) and (p / "site.yaml").exists()
    }


def available_sites() -> list[AvailableSite]:
    """Site folders that can be added: bundled ones, packaged ones (not imported), then the
    ones made on this machine."""
    out = [AvailableSite(n, "bundled", str(p)) for n, p in _bundled().items()]
    taken = {s.name for s in out}
    for info in plugins.discover("hpcnav.sites"):
        if info.name not in taken:
            taken.add(info.name)
            where = f"{info.distribution or '?'} {info.version or ''}".strip()
            out.append(AvailableSite(info.name, "package", where))
    out += [AvailableSite(n, "local", str(p)) for n, p in _local().items() if n not in taken]
    return out


def site_folder(name: str) -> Path | None:
    """The folder for a site: bundled first, then a package under ``hpcnav.sites``, then one
    made on this machine."""
    bundled = _bundled()
    if name in bundled:
        return bundled[name]
    if name in plugins.names("hpcnav.sites"):
        module = plugins.load("hpcnav.sites", name)
        folder = getattr(module, "SITE_DIR", None)
        if folder is None or not Path(folder, "site.yaml").exists():
            raise SiteError(
                f"site package {name!r} must set SITE_DIR to a folder holding site.yaml"
            )
        return Path(folder)
    return _local().get(name)


def site_origin(name: str) -> Origin | None:
    """Where a site's folder comes from, or None if there is no such site."""
    if name in _bundled():
        return "bundled"
    if name in plugins.names("hpcnav.sites"):
        return "package"
    return "local" if name in _local() else None


def configured_sites() -> list[ConfiguredSite]:
    """Every config in the user's sites folder. A broken one is reported, not raised."""
    folder = user_sites_dir()
    out = []
    for path in sorted(folder.glob("*.yaml")) if folder.is_dir() else []:
        entry = ConfiguredSite(name=path.stem, path=path)
        try:
            entry.config, entry.warnings = load_site_config(path)
        except SiteConfigError as exc:
            entry.errors = exc.errors
        else:
            from hpcnav.adapt.additions import overlay_site  # approved presets, transfer (WP2.7)

            entry.config = overlay_site(entry.config)
            approvals, capped = cap_approvals(
                entry.config.approvals, released_approvals(entry.config.site)
            )
            entry.config = entry.config.model_copy(update={"approvals": approvals})
            entry.warnings += capped
        out.append(entry)
    return out


def released_approvals(name: str) -> Approvals:
    """The approval limits a site was released with: those in its reviewed folder (bundled or
    packaged), else the defaults. A folder made on this machine is as easy to edit as the
    user's config, so it sets no limits of its own."""
    if site_origin(name) in ("bundled", "package"):
        folder = site_folder(name)
        if folder is not None:
            try:
                return load_site_config(folder / "site.yaml")[0].approvals
            except SiteConfigError:
                pass
    return Approvals()


@dataclass(frozen=True)
class AddResult:
    path: Path
    replaced: bool
    source: Path
    alias: str | None = None
    """The site's short command, if it has one (``hpcnav site alias`` makes it)."""
    domains_suggested: list[str] = field(default_factory=list)
    """Domain packs the site suggests; ``hpcnav domain on`` turns one on (WP2.8)."""


def add_site(name: str, *, force: bool = False) -> AddResult:
    """Copy a site's ``site.yaml`` template to the user's folder, comments and all."""
    folder = site_folder(name)
    if folder is None:
        known = ", ".join(s.name for s in available_sites()) or "none"
        raise SiteError(f"no site called {name!r} (available: {known})")
    source = folder / "site.yaml"
    config, _ = load_site_config(source)
    if config.site != name:
        raise SiteError(f"{source} says site {config.site!r}, not {name!r}")
    dest = user_sites_dir() / f"{name}.yaml"
    replaced = dest.exists()
    if replaced and not force:
        raise SiteError(f"{dest} already exists; edit it, or pass --force to replace it")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)
    return AddResult(dest, replaced, source, config.command_alias, config.domains_suggested)


@dataclass(frozen=True)
class AliasResult:
    alias: str
    path: Path
    target: Path
    changed: bool
    """False when the link was already there (or already gone)."""


def site_alias(name: str, *, remove: bool = False, bin_dir: Path | None = None) -> AliasResult:
    """Make (or remove) the site's short command: a link named its ``command_alias``, next to
    ``hpcnav``, so ``apollo doctor`` runs ``hpcnav doctor --site apollo``. Never replaces or
    removes a file that isn't such a link."""
    [cfg] = resolve_sites(name)
    alias = cfg.command_alias
    if not alias:
        raise SiteError(f"{name} has no command alias (command_alias in its site config)")
    found = shutil.which("hpcnav")
    if found is None:
        raise SiteError("hpcnav is not on your PATH, so there is nowhere to put the link")
    target = Path(found)
    link = (bin_dir or target.parent) / alias
    ours = link.is_symlink() and Path(os.readlink(link)) == target
    if remove:
        if not link.is_symlink() and not link.exists():
            return AliasResult(alias, link, target, changed=False)
        if not ours:
            raise SiteError(f"{link} is not a link to hpcnav; left as it is")
        link.unlink()
        return AliasResult(alias, link, target, changed=True)
    if ours:
        return AliasResult(alias, link, target, changed=False)
    if link.exists() or link.is_symlink():
        raise SiteError(f"{link} already exists and is not a link to hpcnav; left as it is")
    other = shutil.which(alias)
    if other is not None:
        raise SiteError(f"another {alias} command is already on your PATH ({other})")
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    return AliasResult(alias, link, target, changed=True)


def resolve_sites(site: str | None, *, acting: bool = False) -> list[SiteConfig]:
    """Which sites a command applies to (§5A.5).

    With ``--site`` given, that one. Otherwise: the only configured site; or, with several,
    all of them for a read command, while a command that acts refuses and asks which.
    """
    ok = [s for s in configured_sites() if s.ok and s.config is not None]
    if site is not None:
        for s in ok:
            if s.name == site and s.config is not None:
                return [s.config]
        raise SiteError(f"site {site!r} is not configured; run: hpcnav site add {site}")
    if not ok:
        raise SiteError(
            "no site is configured yet; run: hpcnav setup (it asks which institution you "
            "belong to, then what the cluster needs; an AI agent runs it with --json and asks "
            "the researcher each question it returns, never answering one itself; or by hand: "
            "hpcnav site add <name>)"
        )
    if acting and len(ok) > 1:
        raise SiteError(
            f"several sites are configured ({', '.join(s.name for s in ok)}); "
            "choose one with --site"
        )
    return [s.config for s in ok if s.config is not None]


def site_pack(name: str) -> Pack:
    """The site's pack, with the known errors and facts the researcher added (WP2.7)."""
    from hpcnav.adapt.additions import pack_with_additions

    folder = site_folder(name)
    if folder is None or not (folder / "pack").is_dir():
        return pack_with_additions(name, Pack())
    try:
        return pack_with_additions(name, load_pack(folder / "pack"))
    except PackError as exc:
        raise SiteError(str(exc)) from exc


def site_hooks(name: str) -> SiteHooks:
    """The site's hooks. A folder made on this machine has none: its ``hooks.py`` is code
    nobody has reviewed, so it is never imported."""
    if site_origin(name) == "local":
        return SiteHooks(site=name)
    return load_hooks(name, site_folder(name))
