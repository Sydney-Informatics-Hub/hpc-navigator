"""Open the adapter for a configured site, by name, through the ``hpcnav.adapters`` entry point."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from hpcnav import plugins
from hpcnav.adapters.base import SchedulerAdapter
from hpcnav.connect import open_connection
from hpcnav.site.config import SiteConfig


def adapter_class(family: str) -> type[SchedulerAdapter]:
    cls = plugins.load("hpcnav.adapters", family)
    if getattr(cls, "family", None) != family:
        raise plugins.PluginError(
            f"adapter registered as {family!r} says its family is {getattr(cls, 'family', None)!r}"
        )
    return cls  # type: ignore[no-any-return]


def open_adapter(
    site: SiteConfig, *, now: Callable[[], datetime] | None = None
) -> SchedulerAdapter:
    cls = adapter_class(site.scheduler.type)
    kwargs = {"now": now} if now else {}
    return cls(site, open_connection(site), **kwargs)  # type: ignore[call-arg]
