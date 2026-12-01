import json
import os

from hpcnav_job._events import uuid7
from hpcnav_job.identity import detect
from hpcnav_job.reporter import Reporter


def read(path: "str | None") -> "list[dict]":  # type: ignore[type-arg]
    assert path
    with open(path) as fh:
        return [json.loads(line) for line in fh]


def test_pod_name_gives_the_workload(job_env) -> None:  # type: ignore[no-untyped-def]
    ident = detect()
    assert (ident.workload, ident.part, ident.part_key, ident.site) == (
        "esm2-finetune",
        "esm2-finetune-0-1",
        "pod",
        "testsite",
    )
    assert str(ident.events_file()).endswith(
        os.path.join("events", "esm2-finetune", "esm2-finetune-0-1.jsonl")
    )


def test_scheduler_variables_and_explicit_ones() -> None:
    slurm = detect(
        {"SLURM_JOB_ID": "4242", "SLURM_JOB_NAME": "dorado", "SLURM_STEP_ID": "0", "HOSTNAME": "n1"}
    )
    assert (slurm.workload, slurm.job_id, slurm.part, slurm.part_key) == (
        "dorado",
        "4242",
        "4242.0",
        "step",
    )
    mine = detect(
        {
            "HPCNAV_WORKLOAD": "w",
            "HPCNAV_PART": "p",
            "HOSTNAME": "x-0-0",
            "HPCNAV_SITE": "Bad Site!",
        }
    )
    assert (mine.workload, mine.part, mine.site, mine.events_dir) == ("w", "p", "local", None)


def test_uuid7_shape() -> None:
    u = uuid7(1_700_000_000_000)
    assert len(u) == 36 and u[14] == "7" and u[19] in "89ab"
    assert uuid7(1) < uuid7(2)


def test_progress_is_rate_limited_but_the_last_one_always_goes(job_env) -> None:  # type: ignore[no-untyped-def]
    t = [1000.0]
    r = Reporter(clock=lambda: t[0])
    assert r.progress(1, 48)
    t[0] += 10
    assert not r.progress(2, 48)
    t[0] += 25
    assert r.progress(10, 48, unit="samples")
    t[0] += 1
    assert r.progress(48, 48)
    events = read(r.path)
    assert [e["payload"]["done"] for e in events] == [1, 10, 48]
    assert events[1]["payload"]["eta_s"] == round(35 / 10 * 38, 1)
    assert events[0]["subject"] == {
        "type": "workload",
        "name": "esm2-finetune",
        "pod": "esm2-finetune-0-1",
    }
    assert events[0]["source"] == "hpcnav-job" and events[0]["project"] == "lab"


def test_reporting_never_raises(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    monkeypatch.setenv("HPCNAV_EVENTS_DIR", str(blocker))
    r = Reporter()
    assert r.emit("progress", {"done": 1}) is False
    assert r.emit("progress", {"done": 2}) is False
    assert capsys.readouterr().err.count("cannot write events") == 1


def test_without_an_events_dir_nothing_is_written(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("HPCNAV_EVENTS_DIR", raising=False)
    assert Reporter().emit("progress", {"done": 1}) is False


def test_oversized_payloads_are_refused(job_env) -> None:  # type: ignore[no-untyped-def]
    r = Reporter()
    assert r.emit("progress", {"done": 1, "note": "x" * 9000}) is False
