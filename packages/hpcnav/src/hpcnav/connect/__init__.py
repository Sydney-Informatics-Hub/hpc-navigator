"""Connections: ``local_cli``, ``ssh`` and (later) ``rest`` (§5A.2)."""

from __future__ import annotations

from hpcnav.connect.base import (
    CommandNotFound,
    CommandResult,
    ConnectError,
    ConnectFirst,
    Connection,
    RequestsNotSupported,
)
from hpcnav.connect.local_cli import LocalCli
from hpcnav.connect.rest import RestConnection
from hpcnav.connect.ssh import SshConnection
from hpcnav.site.config import SiteConfig

__all__ = [
    "CommandNotFound",
    "CommandResult",
    "ConnectError",
    "ConnectFirst",
    "Connection",
    "LocalCli",
    "RequestsNotSupported",
    "RestConnection",
    "SshConnection",
    "open_connection",
]


def open_connection(site: SiteConfig) -> Connection | None:
    """The connection a site config asks for; None for ``connection: none``."""
    sched = site.scheduler
    local = LocalCli(sched.cli_paths)
    if sched.connection == "local_cli":
        return local
    if sched.connection == "ssh":
        if sched.ssh is None:
            raise ConnectError(f"site {site.site!r}: scheduler.ssh is missing")
        s = sched.ssh
        return SshConnection(s.host, user=s.user, port=s.port, persist=s.persist, local=local)
    if sched.connection == "rest":
        return RestConnection(sched.api_base)
    return None
