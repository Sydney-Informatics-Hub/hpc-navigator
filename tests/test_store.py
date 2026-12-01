from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hpcnav.events import new
from hpcnav.store import Store, rebuild_from_jsonl

T0 = datetime(2026, 10, 14, 9, 0, tzinfo=UTC)
JOB = {"type": "workload", "name": "esm2-finetune", "id": "w-1"}


def ev(
    kind: str,
    payload: dict[str, Any],
    minutes: int,
    *,
    site: str = "apollo",
    subject: dict[str, Any] | None = None,
) -> Any:
    return new(
        kind,
        site=site,
        source="hpcnav-job",
        payload=payload,
        subject=subject or JOB,
        project="lab",
        user="jdoe",
        time=T0 + timedelta(minutes=minutes),
    )


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "hpcnav.db")


def test_schema_is_migrated(store: Store) -> None:
    assert store.schema_version == 5
    assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_add_is_idempotent_on_id(store: Store) -> None:
    e = ev("progress", {"done": 1}, 0)
    assert store.add(e) is True
    assert store.add(e) is False
    assert store.count_events() == 1


def test_events_are_append_only(store: Store) -> None:
    store.add(ev("progress", {"done": 1}, 0))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.db.execute("UPDATE events SET kind = 'x'")


def test_projection_keeps_the_latest_of_each(store: Store) -> None:
    store.add_many(
        [
            ev("job.state", {"from": None, "to": "waiting", "plain": "Waiting for a GPU"}, 0),
            ev("job.state", {"from": "waiting", "to": "running", "node": "n1"}, 5),
            ev("progress", {"done": 31, "total": 48, "unit": "samples"}, 30),
            ev(
                "progress", {"done": 10, "total": 48, "unit": "samples"}, 10
            ),  # arrives late, is older
            ev("checkpoint.saved", {"path": "ckpt/e3.pt", "verified": True}, 25),
            ev("job.restart", {"count": 2}, 20),
            ev("job.restart", {"count": 1}, 15),
        ]
    )
    [w] = store.workloads()
    assert (w["site"], w["job_id"], w["name"], w["state"], w["node"]) == (
        "apollo",
        "w-1",
        "esm2-finetune",
        "running",
        "n1",
    )
    assert w["progress"]["done"] == 31
    assert w["checkpoint"]["path"] == "ckpt/e3.pt"
    assert w["restarts"] == 2
    assert w["first_seen"] < w["last_event"]


def test_older_state_does_not_override_newer(store: Store) -> None:
    store.add(ev("job.state", {"to": "finished"}, 60))
    store.add(ev("job.state", {"to": "running"}, 5))
    assert store.workloads()[0]["state"] == "finished"


def test_same_job_id_at_two_sites_stays_apart(store: Store) -> None:
    store.add(ev("job.state", {"to": "running"}, 0, site="apollo"))
    store.add(ev("job.state", {"to": "waiting"}, 0, site="gadi"))
    assert {(w["site"], w["state"]) for w in store.workloads()} == {
        ("apollo", "running"),
        ("gadi", "waiting"),
    }
    assert len(store.workloads(site="gadi")) == 1


def test_rebuild_recomputes_workloads(store: Store) -> None:
    store.add_many([ev("job.state", {"to": "running"}, 0), ev("progress", {"done": 3}, 1)])
    before = store.workloads()
    store.db.execute("DELETE FROM workloads")
    assert store.rebuild() == 2
    assert store.workloads() == before


def test_query_filters(store: Store) -> None:
    store.add_many(
        [
            ev("job.state", {"to": "running"}, 0),
            ev("progress", {"done": 3}, 10),
            ev("progress", {"done": 5}, 20),
        ]
    )
    assert [e.payload["done"] for e in store.events(kind="progress")] == [3, 5]
    assert len(store.events(since=T0 + timedelta(minutes=10))) == 2
    assert len(store.events(subject_id="w-1", limit=1)) == 1


def write_jsonl(path: Path, events: list[Any], *, partial: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for e in events:
            fh.write(e.to_json() + "\n")
        fh.write(partial)


def test_ingest_reads_only_new_complete_lines(store: Store, tmp_path: Path) -> None:
    f = tmp_path / "events" / "esm2" / "pod-0.jsonl"
    e1, e2, e3 = (
        ev("progress", {"done": 1}, 0),
        ev("progress", {"done": 2}, 1),
        ev("progress", {"done": 3}, 2),
    )
    half = e3.to_json()[:20]
    write_jsonl(f, [e1, e2], partial=half)
    r = store.ingest_jsonl(f, site="apollo")
    assert (r.added, r.bad_lines) == (2, 0)
    # the writer finishes the line
    with f.open("a") as fh:
        fh.write(e3.to_json()[20:] + "\n")
    r = store.ingest_jsonl(f, site="apollo")
    assert (r.added, r.duplicates, r.bad_lines) == (1, 0, 0)
    assert store.ingest_jsonl(f, site="apollo").added == 0


def test_ingest_skips_bad_lines_and_survives_truncation(store: Store, tmp_path: Path) -> None:
    f = tmp_path / "e.jsonl"
    good = ev("progress", {"done": 1}, 0)
    f.write_text(good.to_json() + "\n{broken\n" + json.dumps({"kind": "progress"}) + "\n")
    r = store.ingest_jsonl(f, site="apollo")
    assert (r.added, r.bad_lines) == (1, 2)
    f.write_text(good.to_json() + "\n")  # merged into a shorter file
    r = store.ingest_jsonl(f, site="apollo")
    assert (r.added, r.duplicates) == (0, 1)


def test_ingest_keeps_kinds_from_newer_writers(store: Store, tmp_path: Path) -> None:
    data = ev("progress", {"done": 1}, 0).to_dict() | {"kind": "job.newthing"}
    f = tmp_path / "e.jsonl"
    f.write_text(json.dumps(data) + "\n")
    assert store.ingest_jsonl(f, site="apollo").added == 1


def test_store_rebuilds_from_jsonl(tmp_path: Path) -> None:
    folder = tmp_path / "events"
    write_jsonl(
        folder / "a" / "pod-0.jsonl",
        [ev("job.state", {"to": "running"}, 0), ev("progress", {"done": 4}, 1)],
    )
    write_jsonl(
        folder / "b" / "pod-0.jsonl",
        [ev("job.state", {"to": "finished"}, 0, subject={"type": "workload", "id": "w-2"})],
    )
    db = tmp_path / "hpcnav.db"
    with Store(db) as s:
        s.set_setting("advice", "off")
    path, results = rebuild_from_jsonl(folder, db)
    assert path == db and len(results) == 2
    assert (tmp_path / "hpcnav.db.bak").exists()
    with Store(db) as s:
        assert s.count_events() == 3
        assert {w["job_id"]: w["state"] for w in s.workloads()} == {
            "w-1": "running",
            "w-2": "finished",
        }
        # incremental ingest afterwards continues from the saved offsets
        assert s.ingest_dir(folder, site="apollo")[0].added == 0


def test_settings(store: Store) -> None:
    assert store.get_setting("advice", "on") == "on"
    store.set_setting("advice", "off")
    store.set_setting("advice", {"mode": "record-only"})
    assert store.get_setting("advice") == {"mode": "record-only"}
