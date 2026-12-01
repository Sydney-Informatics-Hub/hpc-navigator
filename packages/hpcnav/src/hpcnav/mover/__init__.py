"""The data mover (WP2.3): where data may come from and go to, which route moves it, the
manifests that prove a copy whole, and how much room there is.

Endpoints are written ``KIND:PATH``:

- ``local:PATH``: this computer (a folder, or a network drive mounted here).
- ``cluster:PATH``: the cluster's shared storage. A relative path is under your own folder
  there (``storage.workdir``); an absolute one must be under it or under ``storage.mount``.
- ``<remote>:PATH``: a store the site config lists under ``transfer.remotes`` (on Apollo,
  ``rds:``), only under that remote's ``roots``.
- ``https://...``: a public file, downloaded inside a free CPU job (``in_pod_download``).

Every path is normalised first and refused if it leaves its allowed root, so ``..`` can't
reach anything else. Routes are plugins (``hpcnav.transfer_routes``); the site config lists
which apply, in order, and the first that fits is used. Planning sends nothing; starting needs
the researcher's approval (``hpcnav.actions``); checking compares the copy with the source's
manifest. Nothing here deletes anything: a download whose checksum doesn't match is kept as
``<name>.mismatch`` for the researcher to look at.
"""

from __future__ import annotations

import posixpath
import shlex
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, Literal

from hpcnav import plugins
from hpcnav.adapters.base import SchedulerAdapter
from hpcnav.events import format_time
from hpcnav.jobspec import expand, unexpanded
from hpcnav.mover.manifest import Manifest, ManifestError, builder_source, parse
from hpcnav.plugins import PLUGIN_API
from hpcnav.resources import home
from hpcnav.site.config import SiteConfig

ROUTE_GROUP = "hpcnav.transfer_routes"
SPACE_KEY = "space.{site}"
LIST_TIMEOUT_S = 1800
SPACE_TIMEOUT_S = 900


class MoveRefused(ValueError):
    """The transfer can't be planned or done as asked. ``fix`` says what to do instead."""

    def __init__(self, message: str, *, fix: str | None = None) -> None:
        super().__init__(message)
        self.fix = fix


# Endpoints


@dataclass(frozen=True)
class Endpoint:
    kind: Literal["local", "cluster", "remote", "url"]
    path: str
    """An absolute, normalised path; for ``url``, the URL."""
    remote: str | None = None

    @property
    def label(self) -> str:
        if self.kind == "url":
            return self.path
        return f"{self.remote or self.kind}:{self.path}"


def parse_endpoint(text: str, site: SiteConfig) -> Endpoint:
    if text.startswith("https://"):
        return Endpoint("url", text)
    if text.startswith("http://"):
        raise MoveRefused("plain http downloads aren't checked in transit", fix="use https")
    kind, sep, path = text.partition(":")
    if not sep or not path:
        raise MoveRefused(
            f"{text!r} doesn't say where: write local:PATH, cluster:PATH, "
            + "".join(f"{r}:PATH, " for r in site.transfer.remotes)
            + "or an https:// address"
        )
    if kind == "local":
        return Endpoint("local", str(Path(path).expanduser().resolve()))
    if kind in ("cluster", "pvc"):
        return Endpoint("cluster", _cluster_path(path, site))
    remote = site.transfer.remotes.get(kind)
    if remote is None:
        known = ", ".join(["local", "cluster", *site.transfer.remotes]) or "local, cluster"
        raise MoveRefused(f"{kind!r} is not a place this site knows (known: {known})")
    if not remote.host:
        raise MoveRefused(
            f"the site config doesn't say {kind}'s host",
            fix=f"fill in transfer.remotes.{kind}.host in your site config"
            + (f" ({remote.about})" if remote.about else ""),
        )
    clean = _normal(path)
    if not clean.startswith("/") or not any(_under(clean, r) for r in remote.roots):
        raise MoveRefused(
            f"{clean} is outside what transfers may use at {kind} ({', '.join(remote.roots)})",
            fix=f"widen transfer.remotes.{kind}.roots in the site config if it should be allowed",
        )
    return Endpoint("remote", clean, remote=kind)


def _cluster_path(path: str, site: SiteConfig) -> str:
    st = site.storage
    known = st.env()
    workdir = expand(st.workdir, known) if st.workdir else None
    mount = expand(st.mount, known) if st.mount else None
    roots = [r for r in (workdir, mount) if r and not unexpanded(r)]
    if not roots:
        raise MoveRefused(
            "the cluster's storage folders aren't known",
            fix="fill in storage.mount and storage.workdir in the site config",
        )
    path = expand(path, known)
    if not path.startswith("/"):
        if not workdir or unexpanded(workdir):
            raise MoveRefused("a relative cluster path needs storage.workdir in the site config")
        path = f"{workdir}/{path}"
    clean = _normal(path)
    if not any(_under(clean, r) for r in roots):
        raise MoveRefused(f"{clean} is outside the cluster's storage ({', '.join(roots)})")
    return clean


def _normal(path: str) -> str:
    clean = posixpath.normpath(path)
    return "/" + clean.lstrip("/") if clean.startswith("//") else clean


def _under(path: str, root: str) -> bool:
    root = posixpath.normpath(root)
    return path == root or path.startswith(root.rstrip("/") + "/")


# Routes


@dataclass
class Step:
    who: Literal["you", "hpcnav"]
    """``you``: the researcher types it (a password, a terminal on the cluster)."""
    where: str
    text: str
    command: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"who": self.who, "where": self.where, "text": self.text, "command": self.command}


class Route:
    """A way to move data. Subclasses say when they fit and what the steps are; automatic
    routes are run by HPC Navigator once the transfer is approved."""

    name: ClassVar[str] = ""
    plugin_api: ClassVar[int] = PLUGIN_API
    automatic: ClassVar[bool] = False
    about: ClassVar[str] = ""

    def why_not(self, src: Endpoint, dst: Endpoint, site: SiteConfig) -> str | None:
        """None when this route can move from ``src`` to ``dst`` here; else why not."""
        raise NotImplementedError

    def steps(
        self, src: Endpoint, dst: Endpoint, site: SiteConfig, options: dict[str, Any]
    ) -> list[Step]:
        raise NotImplementedError

    def run(
        self, adapter: SchedulerAdapter, plan: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        raise NotImplementedError(f"{self.name} is run by the researcher, not by HPC Navigator")


def site_routes(site: SiteConfig) -> tuple[list[Route], list[str]]:
    """The site's routes in its order, and notes on any that couldn't be loaded."""
    out, notes = [], []
    for name in site.transfer_routes:
        try:
            cls = plugins.load(ROUTE_GROUP, name)
        except plugins.PluginError as exc:
            notes.append(f"route {name} isn't available: {exc}")
            continue
        out.append(cls())
    return out, notes


def choose(
    src: Endpoint, dst: Endpoint, site: SiteConfig, wanted: str | None = None
) -> tuple[Route, list[str]]:
    available, notes = site_routes(site)
    if wanted:
        available = [r for r in available if r.name == wanted]
        if not available:
            raise MoveRefused(
                f"{site.display_name} doesn't list the route {wanted!r}",
                fix=f"its routes are: {', '.join(site.transfer_routes) or 'none'}",
            )
    for r in available:
        why = r.why_not(src, dst, site)
        if why is None:
            return r, notes
        notes.append(f"{r.name}: {why}")
    raise MoveRefused(
        f"no route here moves {src.label} to {dst.label}",
        fix="; ".join(notes) or "the site config lists no transfer routes",
    )


# Listing a folder on the cluster, through a free CPU job


def list_on_cluster(
    adapter: SchedulerAdapter, path: str, *, hashed: bool = True, timeout: float = LIST_TIMEOUT_S
) -> Manifest:
    """The manifest of a folder on the cluster's storage, built by the same code as here."""
    if not adapter.capabilities.can_run_checks:
        raise MoveRefused(f"{adapter.site.display_name} can't run check jobs to list its storage")
    args = " ".join(shlex.quote(a) for a in ([] if hashed else ["--no-hash"]) + [path])
    script = (
        "command -v python3 >/dev/null || "
        "{ echo '[hpcnav] no python3 in the check image'; exit 3; }\n"
        f"python3 - {args} <<'HPCNAV_BUILDER'\n{builder_source()}HPCNAV_BUILDER\n"
    )
    result = adapter.run_throwaway_check(script, timeout, purpose="list")
    if result.timed_out:
        raise MoveRefused(
            f"listing {path} took longer than {timeout / 60:.0f} minutes",
            fix="list it by sizes only (--no-hash), or a smaller folder",
        )
    if result.exit_code != 0:
        raise MoveRefused(f"{path} couldn't be listed: {result.output.strip()[-300:]}")
    try:
        return parse(result.output, expect_end=True)
    except ManifestError as exc:
        raise MoveRefused(f"the listing of {path} couldn't be read: {exc}") from exc


def manifest_path(transfer_id: int) -> Path:
    return home() / "transfers" / f"{transfer_id}.manifest"


# How much room there is


def measure_space(
    adapter: SchedulerAdapter, root: str, *, depth: int = 2, mount: str | None = None
) -> dict[str, Any]:
    """Bytes used per folder under ``root`` (``du``, at most ``depth`` levels, with a time
    limit) and the free space, through a free CPU job. With ``mount``, also whether the
    project's storage is mounted there in a job (its own file system, not the image's), and
    whether ``root`` exists at all. Only reads."""
    if not adapter.capabilities.can_run_checks:
        raise MoveRefused(f"{adapter.site.display_name} can't run check jobs to measure storage")
    q = shlex.quote(root)
    script = ""
    if mount:
        script += f"echo '# mount'\ndf -kP {shlex.quote(mount)} 2>/dev/null | tail -n 1\n"
    script += (
        f"cd {q} || {{ echo '# no folder'; exit 0; }}\n"
        "echo '# du'\n"
        "if command -v timeout >/dev/null; then t='timeout 600'; else t=; fi\n"
        f"$t du -xk -d {int(depth)} . 2>/dev/null || true\n"
        "echo '# df'\n"
        "df -kP . | tail -n 1\n"
    )
    result = adapter.run_throwaway_check(script, SPACE_TIMEOUT_S, purpose="space")
    if result.exit_code != 0 or result.timed_out:
        raise MoveRefused(f"{root} couldn't be measured: {result.output.strip()[-300:]}")
    folders, free, total = [], None, None
    mounted: bool | None = None
    mount_df: str | None = None
    section = None
    for line in result.output.splitlines():
        if line.strip() in ("# mount", "# du", "# df", "# no folder"):
            section = line.strip()[2:]
            continue
        parts = line.split()
        if section == "mount" and len(parts) >= 6 and parts[1].isdigit():
            mounted = _normal(parts[-1]) == _normal(mount or "")
            mount_df = line.strip()
        elif section == "df" and len(parts) >= 4 and parts[1].isdigit():
            total, free = int(parts[1]) * 1024, int(parts[3]) * 1024
        elif section == "du" and len(parts) >= 2 and parts[0].isdigit():
            rel = line.split("\t", 1)[-1].strip() if "\t" in line else parts[-1]
            rel = rel[2:] if rel.startswith("./") else ("" if rel == "." else rel)
            folders.append({"path": rel, "bytes": int(parts[0]) * 1024})
    # mounted stays None when df printed nothing usable: unknown, not "not mounted"
    # largest first; on a tie the outer folder first (the root holds everything under it)
    folders.sort(key=lambda f: (-int(str(f["bytes"])), str(f["path"]).count("/") + bool(f["path"])))
    return {
        "root": root,
        "measured_at": format_time(datetime.now(UTC)),
        "folders": folders,
        "free_bytes": free,
        "total_bytes": total,
        "truncated": "Terminated" in result.output,
        "mount": mount,
        "mounted": mounted,
        "mount_df": mount_df,
        "folder_missing": "# no folder" in result.output.splitlines(),
    }


def size_words(n: int | None) -> str:
    if n is None:
        return "an unknown size"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000  # type: ignore[assignment]
    return f"{n} B"
