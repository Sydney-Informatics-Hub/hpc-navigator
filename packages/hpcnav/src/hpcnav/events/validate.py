"""Check events against the JSON Schemas in ``schema/events/v1/``: the contract every writer
(adapters, hpcnav-job, hpcnav-run, the CLI, the mover, doctor) is tested against.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from jsonschema import Draft202012Validator

from hpcnav.resources import schema_dir

MAX_PAYLOAD_BYTES = 8192


def _load(name: str) -> dict[str, Any]:
    path = schema_dir() / "events" / "v1" / name
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


@cache
def _envelope() -> Draft202012Validator:
    return Draft202012Validator(_load("event.json"))


@cache
def _payloads() -> dict[str, Draft202012Validator]:
    folder = schema_dir() / "events" / "v1" / "payloads"
    return {
        p.name.removesuffix(".json"): Draft202012Validator(_load(f"payloads/{p.name}"))
        for p in sorted(folder.glob("*.json"))
    }


def known_kinds() -> frozenset[str]:
    return frozenset(_payloads())


def validate_event(obj: Any, *, strict_kind: bool = True) -> list[str]:
    """Errors in one event, as readable strings; an empty list means it is valid.

    ``strict_kind=False`` accepts kinds this version doesn't know (checking only the envelope),
    which is what ingest does so that a newer writer's events are kept, not dropped.
    """
    if not isinstance(obj, Mapping):
        return ["event: not a JSON object"]
    errors = [_fmt(e.absolute_path, e.message) for e in _envelope().iter_errors(obj)]
    if errors:
        return errors
    kind = obj["kind"]
    validator = _payloads().get(kind)
    if validator is None:
        if strict_kind:
            errors.append(f"kind: {kind!r} is not a known kind of hpcnav.event/1")
    else:
        errors += [
            _fmt(["payload", *e.absolute_path], e.message)
            for e in validator.iter_errors(obj["payload"])
        ]
    size = len(json.dumps(obj["payload"], separators=(",", ":")).encode())
    if size > MAX_PAYLOAD_BYTES:
        errors.append(f"payload: {size} bytes, over the {MAX_PAYLOAD_BYTES}-byte limit")
    return errors


def _fmt(path: Iterable[Any], message: str) -> str:
    where = ".".join(str(p) for p in path) or "event"
    return f"{where}: {message}"


@dataclass
class FileReport:
    path: str
    lines: int = 0
    valid: int = 0
    problems: list[tuple[int, list[str]]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def check_lines(
    lines: Iterable[str], *, path: str = "<lines>", strict_kind: bool = True
) -> FileReport:
    """Validate JSON Lines output from any writer: the contract-test harness of WP1.2."""
    report = FileReport(path)
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        report.lines += 1
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            report.problems.append((n, [f"not JSON: {exc.msg}"]))
            continue
        errs = validate_event(obj, strict_kind=strict_kind)
        if errs:
            report.problems.append((n, errs))
        else:
            report.valid += 1
    return report
