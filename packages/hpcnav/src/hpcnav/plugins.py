"""Plugins through Python entry points (§5A.4).

Nothing is imported until a configured site needs it, so a broken plugin for one site cannot stop
another from working. Every plugin declares the plugin API it was built for (``plugin_api = 1``).
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from typing import Any

PLUGIN_API = 1

GROUPS = (
    "hpcnav.adapters",
    "hpcnav.probes",
    "hpcnav.transfer_routes",
    "hpcnav.doctor_checks",
    "hpcnav.known_errors",
    "hpcnav.sites",
    "hpcnav.domains",
    "hpcnav.progress_readers",
)


class PluginError(RuntimeError):
    pass


@dataclass(frozen=True)
class PluginInfo:
    group: str
    name: str
    value: str
    """Where it points, e.g. ``package.module:Object``."""
    distribution: str | None
    version: str | None


def _entry_points(group: str) -> list[EntryPoint]:
    if group not in GROUPS:
        raise PluginError(f"unknown plugin group {group!r}")
    return sorted(entry_points(group=group), key=lambda ep: ep.name)


def discover(group: str) -> list[PluginInfo]:
    """What is registered in a group, without importing any of it."""
    out = []
    for ep in _entry_points(group):
        dist = ep.dist
        out.append(
            PluginInfo(
                group=group,
                name=ep.name,
                value=ep.value,
                distribution=dist.name if dist else None,
                version=dist.version if dist else None,
            )
        )
    return out


def names(group: str) -> list[str]:
    return [ep.name for ep in _entry_points(group)]


def load(group: str, name: str) -> Any:
    """Import one plugin by name and check its plugin API version."""
    matches = [ep for ep in _entry_points(group) if ep.name == name]
    if not matches:
        known = ", ".join(names(group)) or "none"
        raise PluginError(f"no plugin {name!r} in {group} (installed: {known})")
    if len(matches) > 1:
        where = ", ".join(sorted({m.value for m in matches}))
        raise PluginError(f"plugin {name!r} in {group} is registered more than once ({where})")
    ep = matches[0]
    try:
        obj = ep.load()
    except Exception as exc:  # a broken plugin must not crash everything else
        raise PluginError(f"plugin {name!r} in {group} failed to load: {exc}") from exc
    check_api(obj, f"plugin {name!r} in {group}")
    return obj


def check_api(obj: Any, what: str) -> None:
    declared = getattr(obj, "plugin_api", None)
    if declared is None:
        raise PluginError(f"{what} does not declare plugin_api (expected {PLUGIN_API})")
    if declared != PLUGIN_API:
        raise PluginError(
            f"{what} was built for plugin API {declared}; this hpcnav supports {PLUGIN_API}. "
            "Update the plugin or hpcnav."
        )
