"""Run commands on this machine: the scheduler's CLI on the laptop, or any command on a login
node where hpcnav itself runs."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from hpcnav.connect.base import CommandNotFound, CommandResult, RequestsNotSupported

# Agent apps started from the Dock or a launcher may hand commands a minimal PATH, so look in the
# usual install places too, after the site's own cli_paths.
DEFAULT_EXTRA_PATHS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin")


class LocalCli:
    kind = "local_cli"

    def __init__(
        self, search_paths: Sequence[str] = (), *, env: dict[str, str] | None = None
    ) -> None:
        self.search_paths = [str(Path(p).expanduser()) for p in search_paths]
        self.env = env

    def search_path(self) -> str:
        parts = [*self.search_paths, *(os.environ.get("PATH", "").split(os.pathsep))]
        parts += [str(Path(p).expanduser()) for p in DEFAULT_EXTRA_PATHS]
        seen: list[str] = []
        for p in parts:
            if p and p not in seen:
                seen.append(p)
        return os.pathsep.join(seen)

    def find(self, name: str) -> str:
        if os.sep in name:
            if os.access(name, os.X_OK):
                return name
            raise CommandNotFound(f"{name} is not an executable file")
        found = shutil.which(name, path=self.search_path())
        if not found:
            raise CommandNotFound(
                f"cannot find the command {name!r}",
                fix=f"install it, or add its folder to scheduler.cli_paths in the site config "
                f"(looked in {self.search_path()})",
            )
        return found

    def run(
        self, argv: Sequence[str], *, stdin: str | None = None, timeout: float | None = None
    ) -> CommandResult:
        if not argv:
            raise ValueError("empty command")
        full = [self.find(argv[0]), *argv[1:]]
        env = dict(os.environ if self.env is None else self.env)
        env["PATH"] = self.search_path()
        started = time.monotonic()
        try:
            proc = subprocess.run(
                full,
                input=stdin,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            return CommandResult(
                argv=tuple(argv),
                returncode=124,
                stdout=_text(exc.stdout),
                stderr=_text(exc.stderr),
                duration_s=time.monotonic() - started,
                timed_out=True,
            )
        return CommandResult(
            argv=tuple(argv),
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            duration_s=time.monotonic() - started,
        )

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        raise RequestsNotSupported(
            "the local_cli connection runs commands; it makes no API requests"
        )

    def describe(self) -> str:
        return "commands on this machine"


def _text(data: bytes | str | None) -> str:
    if data is None:
        return ""
    return data.decode(errors="replace") if isinstance(data, bytes) else data
