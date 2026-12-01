"""A contract-suite harness for the fake adapter: a seeded stub holding one job per state."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from hpcnav.adapters.fake import FakeAdapter, slurm_stub
from hpcnav.connect import Connection, LocalCli
from hpcnav.contract import Harness
from hpcnav.jobspec import JobSpec
from hpcnav.site.config import SiteConfig, parse_site_config
from hpcnav.states import State

NOW = 1_760_000_000  # a fixed clock: 2025-10-09T08:53:20Z
H = 3600

SEED = [
    dict(
        job_id=1001,
        name="esm2-finetune",
        state="RUNNING",
        submit=NOW - 3 * H,
        start=NOW - 2 * H,
        nodes="node-01",
        gpus=1,
        gpu_type="h200",
        log="epoch 3/10\nloss 0.42\n",
        gpu_sample={"util": 34, "mem_used_mib": 17000, "mem_total_mib": 144000, "power_w": 200},
    ),
    dict(
        job_id=1002,
        name="alphafold-batch",
        state="PENDING",
        reason="Resources",
        submit=NOW - 600,
        gpus=1,
        gpu_type="h200",
    ),
    dict(
        job_id=1003,
        name="dorado-basecall",
        state="COMPLETED",
        submit=NOW - 5 * H,
        start=NOW - 4 * H,
        end=NOW - int(2.5 * H),
        nodes="node-02",
        gpus=2,
        exit_code=0,
    ),
    dict(
        job_id=1004,
        name="test-run",
        state="FAILED",
        submit=NOW - H,
        start=NOW - 3000,
        end=NOW - 2900,
        nodes="node-01",
        gpus=1,
        exit_code=1,
    ),
    dict(
        job_id=1005,
        name="stuck-start",
        state="CONFIGURING",
        submit=NOW - 900,
        start=NOW - 660,
        nodes="node-03",
        gpus=1,
    ),
    dict(
        job_id=1006,
        name="crashy",
        state="RUNNING",
        submit=NOW - H,
        start=NOW - 300,
        nodes="node-01",
        gpus=1,
        restarts=2,
    ),
    dict(
        job_id=1007,
        name="preempted",
        state="PREEMPTED",
        submit=NOW - 2 * H,
        start=NOW - H,
        end=NOW - 1800,
        nodes="node-02",
        gpus=1,
    ),
    dict(job_id=1008, name="cancelled", state="CANCELLED", submit=NOW - H, end=NOW - 3000),
    dict(
        job_id=1009,
        name="too-long",
        state="TIMEOUT",
        submit=NOW - 4 * H,
        start=NOW - 3 * H,
        end=NOW - H,
        nodes="node-01",
        gpus=1,
        exit_code=0,
    ),
]

EXPECTED = {
    "1001": State.RUNNING, "1002": State.WAITING, "1003": State.FINISHED, "1004": State.FAILED,
    "1005": State.STUCK_STARTING, "1006": State.RESTARTING, "1007": State.PAUSED,
    "1008": State.STOPPED, "1009": State.FAILED,
}  # fmt: skip


def site_config(
    name: str = "fake-demo",
    *,
    connection: str = "local_cli",
    bin_dir: Path | None = None,
    ssh_host: str | None = None,
) -> SiteConfig:
    data: dict[str, object] = {
        "schema": "hpcnav.site/1",
        "site": name,
        "display_name": "Fake cluster (demo)",
        "scheduler": {
            "type": "fake",
            "version": "23.11",
            "connection": connection,
            "cli_paths": [str(bin_dir)] if bin_dir else [],
            "free_cpu_jobs": True,
            **({"ssh": {"host": ssh_host}} if ssh_host else {}),
        },
        "gpu_types": [{"name": "H200", "memory_gb": 141}],
        "gpu_presets": {"one-gpu": 1},
    }
    return parse_site_config(data)[0]


def make_harness(
    workdir: Path, *, connection: Connection | None = None, name: str = "fake via local_cli"
) -> Harness:
    """Seed a stub in ``workdir`` and return a harness. Pass ``connection`` to test another way
    of reaching it (the tests use a fake ``ssh``); by default commands run locally."""
    state = workdir / "state"
    bin_dir = slurm_stub.install_shims(workdir / "bin", state)
    slurm_stub.seed(state, SEED, now=NOW, gpu_limits={"demo-lab": 4})
    site = site_config(
        bin_dir=bin_dir,
        connection=connection.kind if connection else "local_cli",
        ssh_host="login.fake" if connection is not None and connection.kind == "ssh" else None,
    )
    conn = connection or LocalCli(site.scheduler.cli_paths)
    adapter = FakeAdapter(site, conn, now=lambda: datetime.fromtimestamp(NOW, UTC))
    return Harness(
        name=name,
        adapter=adapter,
        expected_states=EXPECTED,
        expected_gpu_hours={"1001": 2.0, "1003": 3.0},
        running_job="1001",
        submit_spec=JobSpec(
            name="contract-check",
            command=["python", "train.py", "--epochs", "1"],
            gpu=1,
            cpu=4,
            memory="16G",
            expected_hours=0.5,
        ),
        bad_extension={"partition": "gpu", "not_a_setting": True},
    )
