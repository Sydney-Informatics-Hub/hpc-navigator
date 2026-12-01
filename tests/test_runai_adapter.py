from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from hpcnav.adapters.base import AdapterError, NotSupported, SpecRefused
from hpcnav.adapters.runai import RunaiAdapter
from hpcnav.connect import ConnectError, ConnectFirst
from hpcnav.jobs import state_change_events
from hpcnav.jobspec import JobSpec
from hpcnav.knownerrors import explain
from hpcnav.site import site_pack
from hpcnav.states import State

from tests.contract.test_runai_contract import FIXTURES, make_adapter


@pytest.fixture
def runai(tmp_path: Path) -> RunaiAdapter:
    return make_adapter(tmp_path, "2.25")


def test_jobs_read_in_plain_words(runai: RunaiAdapter) -> None:
    jobs = {j.id: j for j in runai.list_jobs()}
    assert jobs["stuck-start"].plain() == "Stuck starting on node node-c, and the GPU is held"
    assert jobs["crashy"].plain() == "Restarting after a crash (attempt 3)"
    assert jobs["waiting-1"].plain() == "Waiting for a free GPU"
    assert jobs["jupyter-ws"].plain() == "Suspended; your files are kept"
    assert jobs["jupyter-ws"].kind == "workspace"
    assert jobs["running-1"].node == "node-b" and jobs["running-1"].user == "user@example.org"


def pulling_since(tmp_path: Path, minutes: int, *, then: str | None = None) -> RunaiAdapter:
    """``stuck-start`` (bound at 08:50, now 09:00) with an image download begun ``minutes``
    before now, and perhaps a later event ``then``."""
    from datetime import timedelta

    from hpcnav.adapters.runai import replay_stub

    from tests.contract.test_runai_contract import NOW

    copy = tmp_path / "pull-fixtures"
    shutil.copytree(FIXTURES / "2.25", copy)
    path = copy / "describe" / "stuck-start.json"
    data = json.loads(path.read_text())
    at = (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["events"].append({"createdAt": at, "reason": "Pulling", "message": "Pulling image"})
    if then:
        data["events"].append({"createdAt": at, "reason": then, "message": "..."})
    path.write_text(json.dumps(data))
    adapter = make_adapter(tmp_path / "a", "2.25")
    replay_stub.install_shim(tmp_path / "a" / "bin", copy, tmp_path / "a" / "state")
    return adapter


def test_a_job_downloading_its_image_is_starting_not_stuck(tmp_path: Path) -> None:
    job = pulling_since(tmp_path, 9).describe("stuck-start").job
    assert job.state is State.STARTING
    assert job.plain() == "Starting: downloading its container image"


def test_an_image_download_past_its_limit_is_stuck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = pulling_since(tmp_path, 9)
    monkeypatch.setattr("hpcnav.adapters.runai.IMAGE_PULL_S", 5 * 60)
    assert adapter.describe("stuck-start").job.state is State.STUCK_STARTING


def test_after_the_download_the_usual_limit_applies(tmp_path: Path) -> None:
    job = pulling_since(tmp_path, 9, then="Pulled").describe("stuck-start").job
    assert job.state is State.STUCK_STARTING


def test_real_capture_fraction_matches_the_guides_ledger(runai: RunaiAdapter) -> None:
    detail = runai.describe("frac-done")
    job = detail.job
    assert job.state is State.FINISHED and job.restarts == 2
    assert job.resources.gpu == pytest.approx(0.1)
    # gpu_ledger.py on the same capture: window Bound 05:17:43 -> Completed 05:18:09, 26 s
    assert job.gpu_hours == pytest.approx(0.1 * 26 / 3600, abs=1e-6)
    assert job.extra["gpu_hours_whole"] == pytest.approx(26 / 3600, abs=1e-6)
    assert [p.raw_state for p in detail.parts] == ["Error", "Error", "Succeeded"]


def test_real_capture_crash_loop(runai: RunaiAdapter) -> None:
    job = runai.describe("crashloop").job
    assert job.state is State.FAILED and job.restarts == 6
    assert (
        job.plain()
        == "Stopped with an error: it kept failing until Run:ai stopped re-creating it (7 attempts)"
    )
    assert job.gpu_hours == 0.0  # CPU-only
    kinds = [e.kind for e in state_change_events(None, job, source=runai.source)]
    assert kinds == ["job.state", "job.restart"]


def test_vpn_down_and_expired_sign_in_become_clear_errors(
    runai: RunaiAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_RUNAI_FAIL", "dns")
    with pytest.raises(ConnectError) as err:
        runai.list_jobs()
    assert "VPN" in str(err.value) and err.value.fix and "VPN" in err.value.fix
    monkeypatch.setenv("FAKE_RUNAI_FAIL", "auth")
    with pytest.raises(ConnectFirst) as err2:
        runai.version()
    assert err2.value.fix and "runai login" in err2.value.fix


def test_inside_codex_s_sandbox_no_network_is_not_blamed_on_the_vpn(
    runai: RunaiAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex runs a command it hasn't been allowed outside its sandbox with no network; seen
    2026-11-02 as "the VPN looks disconnected" while the VPN was up."""
    monkeypatch.setenv("FAKE_RUNAI_FAIL", "dns")
    monkeypatch.setenv("CODEX_SANDBOX_NETWORK_DISABLED", "1")
    with pytest.raises(ConnectError) as err:
        runai.list_jobs()
    assert "Codex's sandbox" in str(err.value) and "VPN may well be connected" in str(err.value)
    assert err.value.fix and "outside Codex's sandbox" in err.value.fix


def test_logs_retry_the_not_ready_race(
    runai: RunaiAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RunaiAdapter, "LOG_RETRY_S", 0.0)
    monkeypatch.setenv("FAKE_RUNAI_LOGS_NOT_READY", "2")
    text = runai.logs("running-1", tail=2)
    assert text.untrusted and text.text.splitlines() == [
        "epoch 1 step 200 loss 0.74",
        "epoch 1 step 300 loss 0.66",
    ]
    with pytest.raises(AdapterError, match="not found"):
        runai.logs("frac-done")


def test_logs_give_up_after_six_retries(
    runai: RunaiAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RunaiAdapter, "LOG_RETRY_S", 0.0)
    monkeypatch.setenv("FAKE_RUNAI_LOGS_NOT_READY", "99")
    with pytest.raises(AdapterError, match="not ready to stream"):
        runai.logs("running-1")


def test_gpu_sample(runai: RunaiAdapter) -> None:
    s = runai.sample_gpu("running-1")
    assert (s.gpu_util_pct, s.gpu_count, s.power_w) == (34.0, 1, 201.5)


def test_version_picks_a_dialect_and_warns_for_newer(runai: RunaiAdapter, tmp_path: Path) -> None:
    assert runai.version() == "2.25.28" and runai.version_warning is None
    newer = tmp_path / "newer"
    shutil.copytree(FIXTURES / "2.25", newer)
    (newer / "version.txt").write_text("Version: 2.26.1\n")
    adapter = make_adapter(tmp_path / "n", "2.25")
    from hpcnav.adapters.runai import replay_stub

    replay_stub.install_shim(tmp_path / "n" / "bin", newer, tmp_path / "n" / "state")
    assert adapter.version() == "2.26.1"
    assert adapter.version_warning == "no dialect for version 2.26.1; using the 2.25 dialect"


def test_projects_must_be_configured(runai: RunaiAdapter) -> None:
    runai.site.scheduler.projects = []
    with pytest.raises(AdapterError, match=r"scheduler\.projects"):
        runai.list_jobs()


def test_acting_is_on_from_2_25(runai: RunaiAdapter, tmp_path: Path) -> None:
    """Submit and stop are in 2.25's dialect (flags from its CLI help); 2.24 stays read-only."""
    caps = runai.capabilities
    assert caps.can_submit and caps.can_stop and caps.supports_fractions
    with pytest.raises(SpecRefused, match="gpus"):
        runai.validate_extension({"image": "x", "gpus": 2})
    older = make_adapter(tmp_path / "older", "2.24")
    assert not older.capabilities.can_submit and not older.capabilities.can_stop
    with pytest.raises(NotSupported):
        older.submit(JobSpec(name="x", command=["true"], expected_hours=1))


def test_apollo_error_table_explains_logs() -> None:
    log = (
        "step 3\nRuntimeError: CUDA out of memory. Tried to allocate 2 GiB\n"
        "RunaiJob has reached the specified backoff limit\n"
    )
    found = [m.entry.id for m in explain(log, site_pack("apollo"))]
    assert found == ["backoff-limit", "cuda-out-of-memory"]


def test_only_your_own_workloads_are_listed(runai: RunaiAdapter) -> None:
    names = {j.name for j in runai.list_jobs()}
    assert "someone-elses-training" not in names and "someone-elses-workspace" not in names
    runai.only_mine = False
    assert "someone-elses-training" in {j.name for j in runai.list_jobs()}


def test_real_2_25_capture_with_events_after_the_end(runai: RunaiAdapter) -> None:
    """Recorded 2026-10-20 from a researcher's own job: pods null once ended, and an idle-timeout
    warning hours after Completed."""
    job = runai.describe("demo-frac-real").job
    assert job.state is State.FINISHED and job.restarts == 0
    assert job.reason == "Completed"
    assert job.ended_at is not None and job.ended_at.isoformat().startswith("2026-09-29T01:33:04")
    # held from Bound 01:30:17 to Completed 01:33:04 = 167 s, at 0.1 GPU (Run:ai ran it 24 s;
    # the rest was the image pull, during which the GPU was held too)
    assert job.gpu_hours == pytest.approx(0.1 * 167 / 3600, abs=1e-6)
    gpu = runai.describe("demo-gpu-real").job
    assert gpu.gpu_hours == pytest.approx(3044 / 3600, abs=1e-6)  # Run:ai's running time: 3031 s
    ws = runai.describe("demo-ws-real").job
    assert ws.kind == "workspace" and ws.state is State.SUSPENDED


def test_list_gives_the_end_time_and_owner(runai: RunaiAdapter) -> None:
    job = {j.id: j for j in runai.list_jobs()}["demo-gpu-real"]
    assert job.user == "user@example.org" and job.ended_at is not None


def test_a_crashing_job_between_re_creations_is_restarting_not_waiting(runai: RunaiAdapter) -> None:
    """Seen live 2026-10-20: while Run:ai re-creates a crashed pod, the job reads Pending."""
    job = runai.describe("crash-pending").job
    assert job.state is State.RESTARTING and job.plain() == "Restarting after a crash (attempt 3)"
    assert job.waiting_plain is None


def test_project_usage_reads_the_quota_and_what_is_in_use(runai: RunaiAdapter) -> None:
    [u] = runai.project_usage()  # only the configured project, not other-proj
    assert u.project == "test-proj" and u.gpu_quota == 8 and u.shared is True
    # summed over node pools: CPU from millicores, memory from MB; not the project-level
    # quotaStatus, which disagreed with the workloads live
    assert u.gpu_in_use == 2.5 and u.cpu_cores_in_use == 6.5
    assert u.memory_bytes_in_use == 48_000_000_000
    by_period = {a.period: a for a in u.averages}
    assert by_period["7d"].gpu_allocated == 1.6 and by_period["7d"].gpu_busy_pct == 42.5
    assert by_period["24h"].gpu_busy_pct is None  # absent in the answer, as seen live


def test_project_usage_needs_2_25(tmp_path: Path) -> None:
    adapter = make_adapter(tmp_path, "2.24")
    assert not adapter.capabilities.can_read_quota
    with pytest.raises(NotSupported):
        adapter.project_usage()
