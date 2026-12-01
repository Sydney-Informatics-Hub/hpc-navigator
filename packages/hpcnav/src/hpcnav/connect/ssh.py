"""Reach a login node over SSH, with one multiplexed connection (ControlMaster) for every call.

The first connection, with any password or MFA prompt, is always the person's own step in their
own terminal (``hpcnav connect <site>`` prints the command). This module only reuses that
connection: it runs ssh with ``BatchMode=yes``, so it can never prompt, and it stores no keys,
passwords or codes.
"""

from __future__ import annotations

import os
import shlex
import stat
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from hpcnav.connect.base import CommandResult, ConnectFirst, RequestsNotSupported
from hpcnav.connect.local_cli import LocalCli
from hpcnav.resources import home


class SshConnection:
    kind = "ssh"

    def __init__(
        self,
        host: str,
        *,
        user: str | None = None,
        port: int | None = None,
        persist: str = "4h",
        control_dir: Path | None = None,
        local: LocalCli | None = None,
    ) -> None:
        self.host = host
        self.user = user
        self.port = port
        self.persist = persist
        self.control_dir = control_dir or home() / "ssh"
        self.local = local or LocalCli()

    def _control_path(self) -> str:
        return str(self.control_dir / "%C")

    def _target(self) -> list[str]:
        out = []
        if self.port:
            out += ["-p", str(self.port)]
        if self.user:
            out += ["-l", self.user]
        return [*out, self.host]

    def _ensure_control_dir(self) -> None:
        self.control_dir.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(self.control_dir.stat().st_mode)
        if mode != 0o700:
            os.chmod(self.control_dir, 0o700)

    def connect_command(self) -> str:
        """The command the person runs once, in their own terminal, to open the connection."""
        argv = [
            "ssh", "-M", "-f", "-N",
            "-o", f"ControlPath={self._control_path()}",
            "-o", f"ControlPersist={self.persist}",
            *self._target(),
        ]  # fmt: skip
        return shlex.join(argv)

    def is_connected(self) -> bool:
        self._ensure_control_dir()
        check = self.local.run(
            ["ssh", "-O", "check", "-o", f"ControlPath={self._control_path()}", *self._target()],
            timeout=15,
        )
        return check.ok

    def run(
        self, argv: Sequence[str], *, stdin: str | None = None, timeout: float | None = None
    ) -> CommandResult:
        if not self.is_connected():
            raise self._connect_first()
        ssh = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "ControlMaster=no",
            "-o", f"ControlPath={self._control_path()}",
            *self._target(),
            shlex.join(argv),
        ]  # fmt: skip
        result = self.local.run(ssh, stdin=stdin, timeout=timeout)
        if result.returncode == 255 and not self.is_connected():
            raise self._connect_first()
        return CommandResult(
            argv=tuple(argv),
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_s=result.duration_s,
            timed_out=result.timed_out,
        )

    def _connect_first(self) -> ConnectFirst:
        return ConnectFirst(
            f"not connected to {self.host}",
            fix=f"connect in your own terminal first (it may ask for your password or MFA code): "
            f"{self.connect_command()}",
        )

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        raise RequestsNotSupported("the ssh connection runs commands; it makes no API requests")

    def describe(self) -> str:
        who = f"{self.user}@" if self.user else ""
        return f"ssh to {who}{self.host}"
