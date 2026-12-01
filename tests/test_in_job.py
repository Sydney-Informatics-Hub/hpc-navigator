"""hpcnav-run and hpcnav-job end to end, over both paths (Python and bash), with every event
they write checked against schema/events/v1 (the writers' contract test, §9)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from hpcnav.events import validate_event

from tests.conftest import REPO

WRAPPER = REPO / "wrappers" / "hpcnav-run"
TRAIN = textwrap.dedent(
    """
    import sys, time, hpcnav_job
    ckpt = hpcnav_job.Checkpointer(sys.argv[1], reporter=hpcnav_job.default_reporter())
    _, _, step = ckpt.latest_valid()
    step = step or 0
    stop = hpcnav_job.graceful_stop()
    print("ready", flush=True)
    while True:
        step += 1
        time.sleep(0.05)
        hpcnav_job.progress(step, 10_000, unit="steps")
        if stop:
            ckpt.save_bytes(b"state at %d" % step, step)
            print("saved", step, flush=True)
            stop.exit()
    """
)


@pytest.fixture(params=["python", "bash"])
def mode(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def env(tmp_path: Path, mode: str) -> Iterator[dict[str, str]]:
    e = {k: v for k, v in os.environ.items() if not k.startswith(("HPCNAV_", "SLURM_", "PBS_"))}
    e.update(
        HPCNAV_EVENTS_DIR=str(tmp_path / "events"),
        HPCNAV_SITE="apollo",
        HPCNAV_PROJECT="lab",
        HPCNAV_USER="jdoe",
        HOSTNAME="esm2-0-0",
        HPCNAV_PYTHON=sys.executable,
        PATH=f"{Path(sys.executable).parent}:/usr/bin:/bin",
    )
    if mode == "bash":
        e["HPCNAV_RUN_BASH"] = "1"
    yield e


def run(env: dict[str, str], *args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/bash", str(WRAPPER), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def events(tmp_path: Path) -> list[dict[str, Any]]:
    out = []
    for f in sorted((tmp_path / "events").rglob("*.jsonl")):
        for line in f.read_text().splitlines():
            ev = json.loads(line)
            assert validate_event(ev) == [], (f, line)
            out.append(ev)
    return sorted(out, key=lambda e: e["time"])


def kinds(tmp_path: Path) -> list[str]:
    return [e["kind"] for e in events(tmp_path)]


def test_clean_run_logs_marks_done_and_records(
    tmp_path: Path, env: dict[str, str], mode: str
) -> None:
    log, marker = tmp_path / "logs" / "run.log", tmp_path / "run" / "DONE"
    r = run(
        env,
        "--log",
        str(log),
        "--done-marker",
        str(marker),
        "--",
        "sh",
        "-c",
        "echo hello from the job",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "hello from the job" in log.read_text() and "[hpcnav-run]" in log.read_text()
    assert marker.exists()
    expected = ["job.record", "job.exit"] if mode == "python" else ["job.exit"]
    assert kinds(tmp_path) == expected
    exit_event = events(tmp_path)[-1]
    assert exit_event["subject"]["name"] == "esm2" and exit_event["payload"]["wrapped_exit"] == 0
    again = run(env, "--done-marker", str(marker), "--", "sh", "-c", "echo should not run")
    assert (
        again.returncode == 0
        and "should not run" not in again.stdout
        and "nothing to do" in again.stdout
    )


def test_a_crash_exits_0_unless_asked(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(env, "--", "sh", "-c", "echo boom; exit 3")
    assert r.returncode == 0 and "the real code is 3" in r.stdout
    assert run(env, "--exit", "real", "--", "sh", "-c", "exit 3").returncode == 3
    exits = [e["payload"] for e in events(tmp_path) if e["kind"] == "job.exit"]
    assert [(p["exit_code"], p["wrapped_exit"]) for p in exits] == [(3, 0), (3, 3)]


def test_crash_loop_guard_stops_after_three_failed_starts(
    tmp_path: Path, env: dict[str, str]
) -> None:
    codes = [
        run(env, "--exit", "real", "--", "sh", "-c", "echo attempt; exit 1").returncode
        for _ in range(4)
    ]
    assert codes == [1, 1, 1, 0]
    [guard] = [e for e in events(tmp_path) if e["kind"] == "job.guard"]
    assert guard["payload"] == {
        "guard": "crash_loop",
        "limit": 3,
        "observed": 3,
        "action": "stopped",
    }
    assert guard["severity"] == "warning"


def test_time_cap_stops_the_job_and_lets_it_save(tmp_path: Path, env: dict[str, str]) -> None:
    started = time.monotonic()
    # 0.0004 h x 1.5 = about 2 s
    r = run(
        env,
        "--expected-hours",
        "0.0004",
        "--check-every",
        "0.2",
        "--grace",
        "10",
        "--",
        sys.executable,
        "-c",
        TRAIN,
        str(tmp_path / "ckpt"),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert time.monotonic() - started < 30
    assert "time_cap guard fired" in r.stdout and "saved" in r.stdout
    if env.get("HPCNAV_RUN_BASH"):
        assert "(cap 2 s)" in r.stdout  # seconds under a minute, not "cap 0 min"
    guard = next(e for e in events(tmp_path) if e["kind"] == "job.guard")
    assert guard["payload"]["guard"] == "time_cap"
    assert guard["payload"]["action"] == "checkpointed_and_stopped"
    assert "checkpoint.saved" in kinds(tmp_path)


def test_extension_moves_the_time_cap(tmp_path: Path, env: dict[str, str]) -> None:
    guard_dir = tmp_path / "events" / "esm2" / "guard"
    guard_dir.mkdir(parents=True)
    (guard_dir / "extend_hours").write_text("1\n")
    r = run(
        env,
        "--expected-hours",
        "0.0002",
        "--check-every",
        "0.2",
        "--",
        "sh",
        "-c",
        "sleep 2; echo finished",
    )
    assert r.returncode == 0 and "finished" in r.stdout and "guard fired" not in r.stdout


def test_sigterm_saves_a_checkpoint_and_exits_143(tmp_path: Path, env: dict[str, str]) -> None:
    proc = subprocess.Popen(
        ["/bin/bash", str(WRAPPER), "--", sys.executable, "-c", TRAIN, str(tmp_path / "ckpt")],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert proc.stdout is not None
    deadline = time.monotonic() + 30
    for line in proc.stdout:
        if "ready" in line or time.monotonic() > deadline:
            break
    time.sleep(0.5)
    proc.send_signal(signal.SIGTERM)
    out = proc.communicate(timeout=30)[0]
    assert proc.returncode == 143, out
    assert "TERM received" in out and "saved" in out
    saved = [e for e in events(tmp_path) if e["kind"] == "checkpoint.saved"]
    assert len(saved) == 1 and saved[0]["payload"]["verified"] is True
    final = [e for e in events(tmp_path) if e["kind"] == "job.exit"][-1]
    assert final["payload"]["signal"] == "TERM" and final["payload"]["wrapped_exit"] == 143
    # an interruption does not count towards the crash-loop guard
    attempts = (tmp_path / "events" / "esm2" / "guard" / "attempts").read_text()
    assert "sig-TERM" in attempts


def fake_nvidia_smi(tmp_path: Path, env: dict[str, str], busy: int) -> None:
    """An nvidia-smi that reports one GPU at ``busy`` %, first on PATH (NVML isn't there)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    smi = bin_dir / "nvidia-smi"
    smi.write_text(f"#!/bin/sh\necho '{busy}, 1000, 14378, 400'\n")
    smi.chmod(0o755)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["HPCNAV_RUN_IDLE_AFTER_S"] = "0"


IDLE = ("--idle-minutes", "0.01", "--check-every", "0.2", "--grace", "10")


def test_the_idle_guard_stops_a_job_whose_gpu_is_idle(tmp_path: Path, env: dict[str, str]) -> None:
    """Both paths, the bash one included: Apollo's images have no hpcnav_job (2026-11-05)."""
    fake_nvidia_smi(tmp_path, env, busy=0)
    r = run(env, *IDLE, "--", sys.executable, "-c", TRAIN, str(tmp_path / "ckpt"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "idle guard fired" in r.stdout and "saved" in r.stdout
    guard = next(e for e in events(tmp_path) if e["kind"] == "job.guard")
    assert guard["payload"]["guard"] == "idle"
    assert guard["payload"]["action"] == "checkpointed_and_stopped"


def test_the_idle_guard_leaves_a_busy_gpu_alone(tmp_path: Path, env: dict[str, str]) -> None:
    fake_nvidia_smi(tmp_path, env, busy=90)
    r = run(env, *IDLE, "--", "sleep", "2")
    assert r.returncode == 0 and "guard fired" not in r.stdout, r.stdout + r.stderr
    assert "job.guard" not in kinds(tmp_path)


def test_on_a_shared_gpu_the_idle_guard_watches_the_jobs_processes(
    tmp_path: Path, env: dict[str, str]
) -> None:
    """A fraction's nvidia-smi shows the whole GPU, busy with other jobs: the job's own CPU
    decides. Without /proc (macOS) the guard says it is off rather than guess."""
    fake_nvidia_smi(tmp_path, env, busy=100)
    if not Path("/proc/self/stat").exists():
        r = run(env, *IDLE, "--shared-gpu", "--", "sleep", "1")
        assert r.returncode == 0 and "idle guard is off" in r.stdout + r.stderr
        return
    r = run(env, *IDLE, "--shared-gpu", "--", sys.executable, "-c", TRAIN, str(tmp_path / "ckpt"))
    assert r.returncode == 0, r.stdout + r.stderr
    # TRAIN mostly sleeps (well under 5 % of a core), so it reads as idle
    assert "idle guard fired" in r.stdout and "saved" in r.stdout
    spin = "import time\nt = time.time()\nwhile time.time() - t < 3: pass"
    busy = run(env, *IDLE, "--shared-gpu", "--", sys.executable, "-c", spin)
    assert "guard fired" not in busy.stdout


def test_gpu_samples_become_job_metrics_on_both_paths(
    tmp_path: Path, env: dict[str, str], mode: str
) -> None:
    """Apollo's images have no hpcnav_job (2026-11-05), so the bash wrapper samples too, into
    the same event: nvidia-smi's figures and, where /proc is, the CPU of the job's processes."""
    fake_nvidia_smi(tmp_path, env, busy=40)
    env["HPCNAV_RUN_CHECK_S"] = "1"
    spin = "import time\nt = time.time()\nwhile time.time() - t < 3.5: pass"
    r = run(env, "--", sys.executable, "-c", spin)
    assert r.returncode == 0, r.stdout + r.stderr
    samples = [e for e in events(tmp_path) if e["kind"] == "job.metrics"]  # schema-checked
    assert samples, r.stdout + r.stderr
    p = samples[-1]["payload"]
    assert (p["gpu_util_pct"], p["gpu_count"], p["power_w"], p["origin"]) == (
        40.0,
        1,
        400.0,
        "nvidia-smi",
    )
    assert p["gpu_mem_used_bytes"] == 1000 * 2**20 and p["gpu_mem_total_bytes"] == 14378 * 2**20
    assert p["window_s"] <= 2
    if mode == "bash":
        assert {e["source"] for e in samples} == {"hpcnav-run"}
    with_cpu = [e["payload"] for e in samples if "cpu_top_pct" in e["payload"]]
    if not Path("/proc/self/stat").exists():
        assert not with_cpu  # macOS: no CPU fields, and the job is unaffected
        return
    assert with_cpu
    busiest = max(with_cpu, key=lambda q: q["cpu_top_pct"][0])
    assert busiest["cpu_top_pct"][0] >= 50 and busiest["cpu_cores_used"] >= 0.5
    assert all(len(q["cpu_top_pct"]) <= 8 for q in with_cpu)
    assert "python" not in json.dumps(with_cpu)  # numbers only, no command names


def test_no_gpu_means_no_samples_and_nothing_said(tmp_path: Path, env: dict[str, str]) -> None:
    env["HPCNAV_RUN_CHECK_S"] = "0.2"
    r = run(env, "--", "sleep", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "job.metrics" not in kinds(tmp_path)
    assert "nvidia" not in (r.stdout + r.stderr).lower()


def test_nvidia_smi_failing_mid_run_leaves_the_job_alone(
    tmp_path: Path, env: dict[str, str]
) -> None:
    """The sampler never stops or changes the job: after two good readings nvidia-smi fails."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    smi = bin_dir / "nvidia-smi"
    count = tmp_path / "smi-calls"
    smi.write_text(
        "#!/bin/sh\n"
        f"n=$(cat {count} 2>/dev/null || echo 0); echo $((n + 1)) > {count}\n"
        'if [ "$n" -ge 2 ]; then echo "NVIDIA-SMI has failed" >&2; exit 9; fi\n'
        "echo '40, 1000, 14378, 400'\n"
    )
    smi.chmod(0o755)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["HPCNAV_RUN_CHECK_S"] = "0.5"
    log = tmp_path / "logs" / "run.log"
    script = "sleep 3; echo finished; exit 3"
    r = run(env, "--log", str(log), "--exit", "real", "--", "sh", "-c", script)
    assert r.returncode == 3, r.stdout + r.stderr
    assert "finished" in log.read_text() and "NVIDIA-SMI" not in log.read_text()
    assert int(count.read_text()) > 3  # it kept trying, quietly
    final = [e for e in events(tmp_path) if e["kind"] == "job.exit"][-1]
    assert final["payload"]["exit_code"] == 3


def test_without_an_events_dir_the_job_still_runs(tmp_path: Path, env: dict[str, str]) -> None:
    del env["HPCNAV_EVENTS_DIR"]
    r = run(env, "--", "sh", "-c", "echo plain")
    assert r.returncode == 0 and "plain" in r.stdout


def test_envcheck_events_are_valid(tmp_path: Path) -> None:
    compat = tmp_path / "compat"
    compat.mkdir()
    (compat / "libcuda.so.550.54.15").write_text("")
    env = {
        "HPCNAV_EVENTS_DIR": str(tmp_path / "events"),
        "HPCNAV_SITE": "apollo",
        "HOSTNAME": "envcheck-0-0",
        "PATH": "/usr/bin:/bin",
        "LD_LIBRARY_PATH": str(compat),
    }
    r = subprocess.run(
        [sys.executable, "-m", "hpcnav_job.envcheck", "--name", "esm", "--driver", "580.82.07"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 2, r.stderr
    [ev] = events(tmp_path)
    assert ev["payload"]["status"] == "fail" and "LD_LIBRARY_PATH" in ev["payload"]["fix"]
