"""The shared contract suite against the Run:ai adapter, once per recorded version folder."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from hpcnav.adapters.runai import RunaiAdapter, replay_stub
from hpcnav.connect import LocalCli
from hpcnav.contract import Harness, run_contract
from hpcnav.jobspec import JobSpec
from hpcnav.site import parse_site_config
from hpcnav.states import State

from tests.conftest import REPO

FIXTURES = REPO / "tests" / "fixtures" / "runai"
NOW = datetime(2026, 10, 14, 9, 0, tzinfo=UTC)

EXPECTED: dict[str, dict[str, State]] = {
    "2.26": {
        "running-1": State.RUNNING,
        "check-done": State.FINISHED,
        "check-stopped": State.STOPPED,
        "demo-ws-real": State.SUSPENDED,
    },
    "2.25": {
        "running-1": State.RUNNING,
        "stuck-start": State.STUCK_STARTING,
        "waiting-1": State.WAITING,
        "crashy": State.RESTARTING,
        "crash-pending": State.RESTARTING,
        "frac-done": State.FINISHED,
        "crashloop": State.FAILED,
        "jupyter-ws": State.SUSPENDED,
        "demo-frac-real": State.FINISHED,
        "demo-gpu-real": State.FINISHED,
        "demo-ws-real": State.SUSPENDED,
    },
    "2.24": {
        "train-long": State.RUNNING,
        "train-baseline": State.FINISHED,
        "train-small": State.FINISHED,
        "train-crashing": State.FAILED,
    },
}
RUNNING = {"2.26": "running-1", "2.25": "running-1", "2.24": "train-long"}
GPU_HOURS = {
    "2.26": {"running-1": 2.0},
    "2.25": {"running-1": 2.0},
    "2.24": {"train-long": 6.0},
}
PROJECT = {"2.26": "test-proj", "2.25": "test-proj", "2.24": "example-project"}


def make_adapter(tmp_path: Path, version: str) -> RunaiAdapter:
    bin_dir = tmp_path / "bin"
    replay_stub.install_shim(bin_dir, FIXTURES / version, tmp_path / "state")
    site = parse_site_config(
        {
            "schema": "hpcnav.site/1",
            "site": "apollo",
            "display_name": "Apollo (fixtures)",
            "scheduler": {
                "type": "runai",
                "version": version,
                "connection": "local_cli",
                "cli_paths": [str(bin_dir)],
                "projects": [PROJECT[version]],
                "free_cpu_jobs": True,
            },
        }
    )[0]
    return RunaiAdapter(site, LocalCli(site.scheduler.cli_paths), now=lambda: NOW)


@pytest.mark.parametrize("version", sorted(EXPECTED))
def test_contract(version: str, tmp_path: Path) -> None:
    harness = Harness(
        name=f"runai {version} fixtures",
        adapter=make_adapter(tmp_path, version),
        expected_states=EXPECTED[version],
        expected_gpu_hours=GPU_HOURS[version],
        running_job=RUNNING[version],
        bad_extension={"image": "x", "not_a_setting": True},
        submit_spec=JobSpec(
            name="contract-check",
            command=["python", "train.py"],
            gpu=1,
            cpu=4,
            memory="16G",
            expected_hours=0.5,
            extensions={"runai": {"image": "nvcr.io/nvidia/pytorch:25.06-py3"}},
        ),
    )
    results = run_contract(harness)
    failed = [f"{r.name}: {r.detail}" for r in results if not r.ok]
    assert not failed, "\n".join(failed)


def test_every_version_folder_has_a_dialect_and_expectations() -> None:
    folders = {p.name for p in FIXTURES.iterdir() if p.is_dir()}
    dialects = {
        p.stem for p in (REPO / "packages/hpcnav/src/hpcnav/adapters/runai/dialects").glob("*.yaml")
    }
    assert folders == set(EXPECTED) == dialects
