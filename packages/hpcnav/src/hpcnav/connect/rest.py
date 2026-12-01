"""HTTPS API connection. Waits for spike S-0 (how a researcher gets an API token); until then
adapters use command-line connections only."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from hpcnav.connect.base import CommandResult, ConnectError


class RestConnection:
    kind = "rest"

    def __init__(self, api_base: str | None) -> None:
        self.api_base = api_base

    def run(
        self, argv: Sequence[str], *, stdin: str | None = None, timeout: float | None = None
    ) -> CommandResult:
        raise ConnectError("the rest connection makes API requests; it runs no commands")

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        raise ConnectError(
            "the rest connection is not built yet (it waits for spike S-0)",
            fix="use connection: local_cli in the site config",
        )

    def describe(self) -> str:
        return f"API at {self.api_base or '(not set)'}"
