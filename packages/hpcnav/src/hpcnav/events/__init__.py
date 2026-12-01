"""Event schema v1: models, the ``new()`` helper, and validation against the JSON Schemas."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from hpcnav.events.ids import new_id, uuid7
from hpcnav.events.models import PAYLOAD_MODELS, SCHEMA, Event, Severity, Subject, format_time
from hpcnav.events.validate import check_lines, known_kinds, validate_event

__all__ = [
    "PAYLOAD_MODELS",
    "SCHEMA",
    "Event",
    "EventError",
    "Severity",
    "Subject",
    "check_lines",
    "format_time",
    "known_kinds",
    "new",
    "new_id",
    "parse",
    "uuid7",
    "validate_event",
]


class EventError(ValueError):
    """An event could not be made or read."""


def new(
    kind: str,
    *,
    site: str,
    source: str,
    payload: Mapping[str, Any] | BaseModel,
    project: str | None = None,
    user: str | None = None,
    subject: Subject | Mapping[str, Any] | None = None,
    severity: Severity = "info",
    time: datetime | None = None,
) -> Event:
    """Make a valid event with a fresh UUIDv7 id. Refuses unknown kinds and bad payloads."""
    model = PAYLOAD_MODELS.get(kind)
    if model is None:
        raise EventError(f"unknown event kind {kind!r}")
    try:
        typed = (
            payload
            if isinstance(payload, model)
            else model.model_validate(
                payload.model_dump(by_alias=True) if isinstance(payload, BaseModel) else payload
            )
        )
        body = typed.model_dump(mode="json", by_alias=True, exclude_unset=True)
        return Event.model_validate(
            {
                "schema": SCHEMA,
                "id": new_id(),
                "time": time or datetime.now(UTC),
                "site": site,
                "project": project,
                "user": user,
                "source": source,
                "kind": kind,
                "subject": subject,
                "severity": severity,
                "payload": body,
            }
        )
    except ValidationError as exc:
        raise EventError(f"invalid {kind} event: {exc}") from exc


def parse(obj: Mapping[str, Any] | str, *, strict_kind: bool = False) -> Event:
    """Read one event (a dict or a JSON line), checked against the JSON Schema first."""
    import json

    data = json.loads(obj) if isinstance(obj, str) else obj
    errors = validate_event(data, strict_kind=strict_kind)
    if errors:
        raise EventError("; ".join(errors))
    return Event.model_validate(data)
