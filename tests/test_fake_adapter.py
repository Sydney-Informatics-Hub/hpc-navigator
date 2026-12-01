"""Fake-adapter behaviour beyond the contract: plain words, submit arguments, version handling."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hpcnav.adapters.base import NotSupported, SpecRefused
from hpcnav.adapters.fake import FakeAdapter
from hpcnav.adapters.fake.contract import make_harness
from hpcnav.jobs import state_change_events
from hpcnav.jobspec import JobSpec
from hpcnav.states import State


@pytest.fixture
def fake(tmp_path: Path) -> FakeAdapter:
    adapter = make_harness(tmp_path).adapter
    assert isinstance(adapter, FakeAdapter)
    return adapter


def calls(tmp_path: Path) -> list[list[str]]:
    return [
        json.loads(line)["argv"]
        for line in (tmp_path / "state" / "calls.jsonl").read_text().splitlines()
    ]


def test_jobs_read_in_plain_words(fake: FakeAdapter) -> None:
    jobs = {j.id: j for j in fake.list_jobs()}
    assert jobs["1002"].plain() == "Waiting for an H200: none is free right now"
    assert jobs["1005"].plain() == "Stuck starting on node node-03, and the GPU is held"
    assert jobs["1006"].plain() == "Restarting after a crash (attempt 3)"
    assert jobs["1007"].plain() == "Paused: another job took the GPU"
    assert jobs["1009"].plain() == "Stopped with an error: it reached its time limit"
    assert jobs["1004"].plain() == "Stopped with an error: exit code 1"


def test_state_changes_become_events(fake: FakeAdapter) -> None:
    job = {j.id: j for j in fake.list_jobs()}["1006"]
    kinds = [e.kind for e in state_change_events(None, job, source=fake.source)]
    assert kinds == ["job.state", "job.restart"]
    assert state_change_events(job, job, source=fake.source) == []


def test_version_is_detected_and_newer_versions_warn(fake: FakeAdapter, tmp_path: Path) -> None:
    assert fake.version() == "23.11.4" and fake.version_warning is None
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    state["version"] = "24.05.1"
    (tmp_path / "state" / "state.json").write_text(json.dumps(state))
    assert fake.version() == "24.05.1"
    assert fake.version_warning == "no dialect for version 24.05.1; using the 23.11 dialect"


def test_submit_builds_the_command_from_the_neutral_spec(fake: FakeAdapter, tmp_path: Path) -> None:
    spec = JobSpec(
        name="esm2",
        command=["python", "train.py", "--lr", "1e-4"],
        gpu=2,
        gpu_type="h200",
        cpu=8,
        memory="64G",
        expected_hours=4,
        env={"HF_HOME": "/data/hf"},
        extensions={"fake": {"partition": "big"}},
    )
    job_id = fake.submit(spec)
    argv = calls(tmp_path)[-1]
    assert argv[0] == "sbatch" and "--parsable" in argv
    assert "--gres=gpu:h200:2" in argv
    assert argv[argv.index("--time") + 1] == "360"  # 1.5 x expected hours, in minutes
    assert argv[argv.index("--signal") + 1] == "B:TERM@300"  # SIGTERM 5 min before the limit
    assert argv[argv.index("--partition") + 1] == "big"
    assert argv[argv.index("--mem") + 1] == "64000M"
    assert argv[argv.index("--wrap") + 1] == "python train.py --lr 1e-4"
    assert {j.id: j for j in fake.list_jobs()}[job_id].state is State.WAITING


def test_fractions_are_refused_where_the_site_has_none(fake: FakeAdapter) -> None:
    with pytest.raises(SpecRefused, match="no GPU fractions"):
        fake.submit(JobSpec(name="frac", command=["true"], gpu=0.5, expected_hours=1))


def test_gpu_sample(fake: FakeAdapter) -> None:
    sample = fake.sample_gpu("1001")
    assert sample.gpu_util_pct == 34 and sample.gpu_count == 1 and sample.origin == "nvidia-smi"
    assert sample.gpu_mem_used_bytes == 17000 * 2**20


def test_logs_are_untrusted(fake: FakeAdapter) -> None:
    text = fake.logs("1001", tail=1)
    assert text.text == "loss 0.42\n" and text.untrusted and text.truncated
    assert "epoch 3/10" in fake.logs("1001").text


def test_describe_lists_parts_and_times(fake: FakeAdapter) -> None:
    detail = fake.describe("1003")
    assert detail.job.state is State.FINISHED and detail.job.gpu_hours == 3.0
    assert [p.name for p in detail.parts] == ["1003.batch"]
    assert [e.reason for e in detail.events] == ["Submitted", "Started", "Ended"]


def test_throwaway_check_and_storage(fake: FakeAdapter, tmp_path: Path) -> None:
    result = fake.run_throwaway_check("echo hello; exit 3", timeout=10)
    assert (result.exit_code, result.output.strip()) == (3, "hello")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "f").write_bytes(b"x" * 10_000)
    [usage] = fake.storage_usage([str(tmp_path / "data")])
    assert usage.used_bytes and usage.used_bytes >= 8192 and usage.free_bytes and usage.total_bytes


def test_operations_need_a_connection(fake: FakeAdapter) -> None:
    fake.connection = None
    with pytest.raises(NotSupported, match="no connection"):
        fake.list_jobs()
