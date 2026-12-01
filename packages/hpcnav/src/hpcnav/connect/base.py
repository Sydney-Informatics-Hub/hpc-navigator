"""How commands reach a cluster (§5A.2). Adapters ask a connection to ``run`` a command or make a
``request``; they never spawn processes or open sockets themselves."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    duration_s: float = 0.0
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


class ConnectError(RuntimeError):
    """The cluster could not be reached. ``fix`` is one line telling the person what to do."""

    def __init__(self, message: str, fix: str | None = None) -> None:
        super().__init__(message)
        self.fix = fix


class ConnectFirst(ConnectError):
    """A human step is needed first (sign-in, MFA). Never a hang, never a crash."""


class CommandNotFound(ConnectError):
    pass


class RequestsNotSupported(ConnectError):
    pass


@runtime_checkable
class Connection(Protocol):
    kind: str

    def run(
        self, argv: Sequence[str], *, stdin: str | None = None, timeout: float | None = None
    ) -> CommandResult: ...

    def request(self, method: str, path: str, **kwargs: Any) -> Any: ...

    def describe(self) -> str: ...
