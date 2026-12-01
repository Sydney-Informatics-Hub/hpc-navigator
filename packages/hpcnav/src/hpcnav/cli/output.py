"""Output for every command: plain text for people, ``--json`` for agents, and the shared exit
codes 0 (fine), 1 (warnings), 2 (failed), 3 (waiting for approval, from Stage 2)."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any, NoReturn

OK, WARN, FAILED, WAITING = 0, 1, 2, 3


def finish(
    data: Any,
    *,
    as_json: bool,
    text: Callable[[], str],
    warnings: list[str] | None = None,
    errors: list[str] | None = None,
) -> NoReturn:
    warnings, errors = warnings or [], errors or []
    code = FAILED if errors else WARN if warnings else OK
    if as_json:
        out = {"ok": not errors, "data": data, "warnings": warnings, "errors": errors}
        sys.stdout.write(json.dumps(out, indent=2, default=str) + "\n")
    else:
        body = text()
        if body:
            sys.stdout.write(body.rstrip("\n") + "\n")
        for w in warnings:
            sys.stderr.write(f"warning: {w}\n")
        for e in errors:
            sys.stderr.write(f"error: {e}\n")
    sys.exit(code)


def fail(message: str, *, as_json: bool, fix: str | None = None) -> NoReturn:
    errors = [message] + ([f"fix: {fix}"] if fix else [])
    finish(None, as_json=as_json, text=lambda: "", errors=errors)
