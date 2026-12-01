from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from hpcnav.events import (
    PAYLOAD_MODELS,
    EventError,
    check_lines,
    known_kinds,
    new,
    parse,
    uuid7,
    validate_event,
)
from hpcnav.resources import schema_dir

SAMPLES: dict[str, dict[str, Any]] = {
    "job.state": {"from": "waiting", "to": "running", "raw_phase": "Running", "node": "n1"},
    "job.restart": {"count": 3, "pod": "p-0", "exit_code": 1},
    "job.metrics": {"gpu_util_pct": 34.0, "gpu_mem_used_bytes": 17 * 10**9, "origin": "nvml"},
    "job.verdict": {
        "verdict": "waiting_on_cpu",
        "evidence": {"gpu_busy": 34},
        "suggestion": "Add workers",
    },
    "verdict.feedback": {"verdict": "idle", "agrees": False, "note": "it is a CPU step"},
    "progress": {"done": 31, "total": 48, "unit": "samples"},
    "checkpoint.saved": {
        "path": "ckpt/epoch3.pt",
        "bytes": 2254857830,
        "epoch": 3,
        "verified": True,
    },
    "job.exit": {"exit_code": None, "signal": "TERM"},
    "job.guard": {"guard": "crash_loop", "limit": 3, "observed": 3, "action": "stopped"},
    "job.record": {
        "command": ["python", "train.py"],
        "env_names": ["OMP_NUM_THREADS"],
        "git_dirty": False,
    },
    "job.waiting": {
        "reason_code": "Resources",
        "plain": "Waiting for an H200",
        "since": "2026-10-14T09:00:00Z",
    },
    "agent.action": {
        "command": "hpcnav jobs",
        "args": ["--json"],
        "reason": "catch up",
        "agent": "claude-code",
    },
    "agent.approval": {
        "request_id": 42,
        "state": "requested",
        "via": "chat",
        "summary": "4 x H200, 12 GPU-h",
    },
    "transfer.progress": {
        "transfer_id": "t1",
        "route": "globus",
        "bytes_done": 115,
        "bytes_total": 180,
    },
    "transfer.done": {"transfer_id": "t1", "checksum": "match"},
    "check.result": {"check": "vpn", "status": "pass", "message": "control plane resolves"},
    "site.notice": {
        "type": "maintenance",
        "starts": "2026-10-21T08:00:00Z",
        "text": "Maintenance from 08:00",
    },
    "alert.sent": {"rule": "crash_loop", "channel": "in-app"},
}


def test_every_kind_has_a_schema_a_model_and_a_sample() -> None:
    assert known_kinds() == set(PAYLOAD_MODELS) == set(SAMPLES)


@pytest.mark.parametrize("kind", sorted(SAMPLES))
def test_models_match_the_json_schemas(kind: str) -> None:
    """The hand-written models and the JSON Schemas (the contract) name the same fields."""
    schema = json.loads((schema_dir() / "events" / "v1" / "payloads" / f"{kind}.json").read_text())
    model = PAYLOAD_MODELS[kind]
    names = {f.alias or n for n, f in model.model_fields.items()}
    required = {f.alias or n for n, f in model.model_fields.items() if f.is_required()}
    assert names == set(schema["properties"])
    assert required <= set(schema["required"]) | {
        n for n, p in schema["properties"].items() if "null" not in str(p.get("type", ""))
    }
    assert set(schema["required"]) <= required


@pytest.mark.parametrize("kind", sorted(SAMPLES))
def test_new_events_validate_and_round_trip(kind: str) -> None:
    ev = new(
        kind,
        site="apollo",
        source="cli",
        payload=SAMPLES[kind],
        subject={"type": "workload", "name": "esm2", "id": "abc"},
    )
    assert validate_event(ev.to_dict()) == []
    again = parse(ev.to_json())
    assert again.to_dict() == ev.to_dict()


def test_new_refuses_unknown_kinds_and_bad_payloads() -> None:
    with pytest.raises(EventError, match="unknown event kind"):
        new("job.exploded", site="apollo", source="cli", payload={})
    with pytest.raises(EventError, match="invalid progress"):
        new("progress", site="apollo", source="cli", payload={"done": -1})


def test_ids_are_uuid7_and_time_ordered() -> None:
    a, b = uuid7(1_000), uuid7(2_000)
    assert a.version == 7 and a.variant == uuid.RFC_4122
    assert str(a) < str(b)


def test_times_are_utc_with_z() -> None:
    from zoneinfo import ZoneInfo

    t = datetime(2026, 10, 14, 20, 42, 5, tzinfo=ZoneInfo("Australia/Sydney"))
    ev = new("progress", site="apollo", source="cli", payload={"done": 1}, time=t)
    assert ev.to_dict()["time"] == "2026-10-14T09:42:05.000Z"


def test_unknown_fields_are_kept() -> None:
    ev = new("progress", site="apollo", source="cli", payload={"done": 1, "from_the_future": "x"})
    data = ev.to_dict() | {"new_top_level": 1}
    assert validate_event(data) == []
    assert parse(data).to_dict()["new_top_level"] == 1
    assert parse(data).payload["from_the_future"] == "x"


def test_unknown_kinds_pass_only_when_lenient() -> None:
    data = new("progress", site="apollo", source="cli", payload={"done": 1}).to_dict() | {
        "kind": "job.newthing"
    }
    assert validate_event(data, strict_kind=False) == []
    assert any("not a known kind" in e for e in validate_event(data))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schema": "hpcnav.event/2"}, "schema"),
        ({"time": "2026-10-14 09:42:05"}, "time"),
        ({"time": "2026-10-14T09:42:05+10:00"}, "time"),
        ({"source": "mystery"}, "source"),
        ({"severity": "panic"}, "severity"),
        ({"id": "not-a-uuid"}, "id"),
        ({"site": "Apollo Cluster"}, "site"),
    ],
)
def test_envelope_errors(change: dict[str, Any], message: str) -> None:
    data = new("progress", site="apollo", source="cli", payload={"done": 1}).to_dict() | change
    errors = validate_event(data)
    assert errors and any(e.startswith(message) for e in errors)


def test_payload_size_limit() -> None:
    data = new("progress", site="apollo", source="cli", payload={"done": 1}).to_dict()
    data["payload"]["note"] = "x" * 9000
    assert any("8192-byte limit" in e for e in validate_event(data))


def test_adapter_sources_are_accepted() -> None:
    data = new("progress", site="apollo", source="cli", payload={"done": 1}).to_dict()
    assert validate_event(data | {"source": "anyscheduler-adapter"}) == []


def test_check_lines_reports_line_numbers() -> None:
    good = new("progress", site="apollo", source="hpcnav-job", payload={"done": 1}).to_json()
    report = check_lines([good, "", "{not json", json.dumps({"kind": "progress"})])
    assert report.lines == 3 and report.valid == 1
    assert [n for n, _ in report.problems] == [3, 4]
    assert not report.ok


def test_events_written_at_utc_now_by_default() -> None:
    before = datetime.now(UTC)
    ev = new("progress", site="apollo", source="cli", payload={"done": 1})
    assert before <= ev.time <= datetime.now(UTC)
