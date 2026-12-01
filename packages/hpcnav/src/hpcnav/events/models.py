"""Pydantic models for event schema v1. The JSON Schemas in ``schema/events/v1/`` are the
contract; ``tests/test_events.py`` checks these models against them.

Every model keeps unknown fields (``extra="allow"``), so newer writers don't break older readers.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

from hpcnav.states import State

SCHEMA: Literal["hpcnav.event/1"] = "hpcnav.event/1"
Severity = Literal["info", "notice", "warning", "critical"]


def format_time(t: datetime) -> str:
    """UTC, RFC 3339, millisecond precision, ending in Z."""
    if t.tzinfo is None:
        raise ValueError("event times must carry a time zone")
    return t.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class Subject(_Open):
    type: str
    name: str | None = None
    id: str | None = None
    pod: str | None = None
    step: str | None = None


class Event(_Open):
    schema_: Literal["hpcnav.event/1"] = Field(SCHEMA, alias="schema")
    id: str
    time: datetime
    site: str
    project: str | None = None
    user: str | None = None
    source: str
    kind: str
    subject: Subject | None = None
    severity: Severity = "info"
    payload: dict[str, Any]

    @field_validator("time")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("event times must carry a time zone")
        return v.astimezone(UTC)

    @field_serializer("time")
    def _ser_time(self, v: datetime) -> str:
        return format_time(v)

    def to_dict(self) -> dict[str, Any]:
        """The event as JSON-ready data. Top-level nulls are left out; payload nulls are kept,
        because some payload fields are required but may be null (``job.exit.exit_code``)."""
        data = self.model_dump(mode="json", by_alias=True)
        if data.get("subject"):
            data["subject"] = {k: v for k, v in data["subject"].items() if v is not None}
        return {k: v for k, v in data.items() if v is not None}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"), ensure_ascii=False)

    def typed_payload(self) -> BaseModel | None:
        """The payload as its kind's model, or None for a kind this version doesn't know."""
        model = PAYLOAD_MODELS.get(self.kind)
        return model.model_validate(self.payload) if model else None


# Payloads, one per kind


class JobStatePayload(_Open):
    from_: State | None = Field(None, alias="from")
    to: State
    raw_phase: str | None = None
    reason: str | None = None
    node: str | None = None
    plain: str | None = None
    attempt: int | None = Field(None, ge=0)


class JobRestartPayload(_Open):
    count: int = Field(ge=0)
    pod: str | None = None
    exit_code: int | None = None


class JobMetricsPayload(_Open):
    gpu_util_pct: float | None = Field(None, ge=0, le=100)
    gpu_mem_used_bytes: int | None = Field(None, ge=0)
    gpu_mem_total_bytes: int | None = Field(None, ge=0)
    power_w: float | None = Field(None, ge=0)
    cpu_cores_used: float | None = Field(None, ge=0)
    window_s: float | None = Field(None, ge=0)
    gpu_count: float | None = Field(None, ge=0)
    origin: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")


class JobVerdictPayload(_Open):
    verdict: Literal[
        "working_well",
        "waiting_on_cpu",
        "waiting_on_data",
        "too_big_a_gpu",
        "idle",
        "held_not_started",
    ]
    evidence: dict[str, Any] | str | None = None
    suggestion: str | None = None
    thresholds_version: str | None = None
    plain: str | None = None


class VerdictFeedbackPayload(_Open):
    verdict: Literal[
        "working_well",
        "waiting_on_cpu",
        "waiting_on_data",
        "too_big_a_gpu",
        "idle",
        "held_not_started",
    ]
    detail: str | None = None
    thresholds_version: str | None = None
    agrees: bool
    note: str | None = Field(None, max_length=1000)


class ProgressPayload(_Open):
    done: float = Field(ge=0)
    total: float | None = Field(None, ge=0)
    unit: str | None = None
    eta_s: float | None = Field(None, ge=0)


class CheckpointSavedPayload(_Open):
    path: str
    bytes: int | None = Field(None, ge=0)
    step: int | None = Field(None, ge=0)
    epoch: float | None = Field(None, ge=0)
    verified: bool | None = None
    duration_s: float | None = Field(None, ge=0)


class JobExitPayload(_Open):
    exit_code: int | None
    signal: str | None = None
    wrapped_exit: int | None = None


class JobGuardPayload(_Open):
    guard: Literal["crash_loop", "time_cap", "idle"]
    limit: float | str | None = None
    observed: float | str | None = None
    action: Literal["stopped", "checkpointed_and_stopped"]


class JobRecordPayload(_Open):
    command: list[str] | str | None = None
    image_digest: str | None = None
    env_names: list[str] | None = None
    git_commit: str | None = None
    git_dirty: bool | None = None
    packages_sha256: str | None = None
    record_path: str | None = None


class JobWaitingPayload(_Open):
    reason_code: str | None = None
    plain: str
    since: datetime | None = None

    @field_serializer("since")
    def _ser_since(self, v: datetime | None) -> str | None:
        return format_time(v) if v else None


class AgentActionPayload(_Open):
    command: str
    args: list[str] | None = None
    reason: str | None = None
    agent: str | None = None
    session: str | None = None
    estimate_gpu_h: float | None = Field(None, ge=0)
    result: str | dict[str, Any] | None = None


class AgentApprovalPayload(_Open):
    request_id: int | str
    state: Literal["requested", "approved", "declined", "expired"]
    by: str | None = None
    via: Literal["chat", "system-dialog", "dashboard"] | None = None
    summary: str | None = None


class TransferPayload(_Open):
    transfer_id: str
    route: str | None = None
    src: str | None = None
    dst: str | None = None
    bytes_done: int | None = Field(None, ge=0)
    bytes_total: int | None = Field(None, ge=0)
    files_done: int | None = Field(None, ge=0)
    files_total: int | None = Field(None, ge=0)
    checksum: Literal["pending", "match", "mismatch"] | None = None


class CheckResultPayload(_Open):
    check: str
    status: Literal["pass", "warn", "fail"]
    message: str | None = None
    fix: str | None = None
    evidence: str | None = None
    check_command: str | None = None


class SiteNoticePayload(_Open):
    type: Literal["maintenance", "incident", "info"]
    starts: datetime | None = None
    ends: datetime | None = None
    text: str
    url: str | None = None

    @field_serializer("starts", "ends")
    def _ser_times(self, v: datetime | None) -> str | None:
        return format_time(v) if v else None


class AlertSentPayload(_Open):
    rule: str
    channel: str
    subject: str | None = None
    alert_id: int | None = None
    title: str | None = None
    link: str | None = None
    severity: Literal["info", "warn", "bad"] | None = None


PAYLOAD_MODELS: dict[str, type[BaseModel]] = {
    "job.state": JobStatePayload,
    "job.restart": JobRestartPayload,
    "job.metrics": JobMetricsPayload,
    "job.verdict": JobVerdictPayload,
    "verdict.feedback": VerdictFeedbackPayload,
    "progress": ProgressPayload,
    "checkpoint.saved": CheckpointSavedPayload,
    "job.exit": JobExitPayload,
    "job.guard": JobGuardPayload,
    "job.record": JobRecordPayload,
    "job.waiting": JobWaitingPayload,
    "agent.action": AgentActionPayload,
    "agent.approval": AgentApprovalPayload,
    "transfer.progress": TransferPayload,
    "transfer.done": TransferPayload,
    "check.result": CheckResultPayload,
    "site.notice": SiteNoticePayload,
    "alert.sent": AlertSentPayload,
}
