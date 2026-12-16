"""Commands that act (WP2.1): every rule in hpcnav.actions, then the commands end to end against
the fake Slurm-shaped cluster and the Run:ai replay stub."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hpcnav import actions
from hpcnav.actions import ActionRefused, Context
from hpcnav.adapters.base import AdapterError
from hpcnav.adapters.runai import RunaiAdapter, replay_stub
from hpcnav.agents import AgentInfo
from hpcnav.cluster import open_adapter
from hpcnav.connect import LocalCli
from hpcnav.jobs import is_own_check
from hpcnav.jobspec import CheckedSpec, JobSpec, SpecRefused, check_spec, parse_spec
from hpcnav.site import parse_site_config, resolve_sites, user_sites_dir
from hpcnav.site.config import Approvals
from hpcnav.store import Store
from hpcnav.yamlio import dump_yaml, load_yaml

from tests.conftest import REPO
from tests.test_read_commands import fake_site, run  # noqa: F401  (fixture)

AGENT = AgentInfo("test-agent", "s1")
PERSON = AgentInfo(None)


@pytest.fixture
def site(fake_site: Path, tmp_path: Path) -> Path:  # noqa: F811
    """The demo site, with its storage folders filled in so events and logs have a place."""
    path = user_sites_dir() / "demo.yaml"
    data = load_yaml(path.read_text())
    data["storage"] = {
        "workdir_env": "WORKDIR",
        "workdir": str(tmp_path / "work"),
        "events_dir": "$WORKDIR/.hpcnav/events",
    }
    data["scheduler"]["free_cpu_jobs"] = True
    path.write_text(dump_yaml(data))
    return fake_site


def ctx(store: Store, actor: AgentInfo = AGENT, now: datetime | None = None) -> Context:
    [cfg] = resolve_sites("demo", acting=True)
    if now is None:
        return Context(cfg, store, open_adapter, actor)
    return Context(cfg, store, open_adapter, actor, now=lambda: now)


def spec(**changes: Any) -> JobSpec:
    data: dict[str, Any] = {
        "schema": "hpcnav.jobspec/1",
        "name": "train",
        "command": ["python", "train.py", "--epochs", "1"],
        "gpu": 1,
        "cpu": 4,
        "memory": "16G",
        "expected_hours": 2,
    }
    return parse_spec(data | changes)


def sbatch_calls(state: Path) -> list[list[str]]:
    log = state / "calls.jsonl"
    lines = log.read_text().splitlines() if log.exists() else []
    calls = [json.loads(line)["argv"] for line in lines]
    return [c for c in calls if c and c[0] == "sbatch"]


def stub_jobs(state: Path) -> dict[str, Any]:
    jobs: dict[str, Any] = json.loads((state / "state.json").read_text())["jobs"]
    return jobs


def always_yes(text: str) -> Any:
    always_yes.shown = text  # type: ignore[attr-defined]
    return "system-dialog"


# The rules on their own


def test_approval_limits() -> None:
    limits = Approvals()
    assert actions.needs_approval(1, 8, limits) == []
    assert actions.needs_approval(0.5, 4, limits) == []
    [why] = actions.needs_approval(2, 4, limits)
    assert "2 GPUs" in why and "more than 1 GPU needs approval" in why
    [why] = actions.needs_approval(1, 12, limits)
    assert "12 GPU-hours" in why
    assert len(actions.needs_approval(4, 50, limits)) == 2


def test_unique_names_are_readable_unique_and_never_look_like_our_own_checks() -> None:
    now = datetime(2026, 10, 23, 14, 5, tzinfo=UTC)
    a, b = actions.unique_name("esm2-ft", now), actions.unique_name("esm2-ft", now)
    assert re.fullmatch(r"esm2-ft-1023-1405-[0-9a-f]{4}", a)
    assert re.fullmatch(r"esm2-ft-1023-1405-[0-9a-f]{4}", b)
    assert len(actions.unique_name("x" * 40, now)) <= actions.NAME_MAX
    assert not is_own_check(actions.unique_name("hpcnav-sync", now))


def test_thread_limits_follow_the_cores_asked_for() -> None:
    assert actions.thread_env(None) == {}
    assert actions.thread_env(4)["OMP_NUM_THREADS"] == "4"
    assert actions.thread_env(0.5)["MKL_NUM_THREADS"] == "1"


def test_the_numbers_to_approve_are_the_numbers_shown() -> None:
    request = {"gpus": 2.0, "gpu_hours": 12.04}
    assert actions.hours_text(12.04) == "12"
    assert actions.same_numbers(request, 2, 12)
    assert actions.same_numbers(request, 2, 12.0)
    assert not actions.same_numbers(request, 2, 13)
    assert not actions.same_numbers(request, 1, 12)
    assert actions.hours_text(0.25) == "0.25"


def test_launch_spec_wraps_the_command_and_fills_in_storage(site: Path, tmp_path: Path) -> None:
    with Store() as store:
        c = ctx(store)
        checked = check_spec(spec(env={"HF_HOME": "$WORKDIR/hf"}), c.site, c.adapter)
        launch, warnings = actions.launch_spec(c, checked)
    work = tmp_path / "work"
    assert launch.name.startswith("train-") and launch.name != "train"
    assert launch.command[:3] == ["hpcnav-run", "--expected-hours", "2"]
    assert launch.command[3:5] == ["--log", f"{work}/logs/hpcnav/{launch.name}.log"]
    assert launch.command[5:] == ["--", "python", "train.py", "--epochs", "1"]
    assert launch.env["HPCNAV_EVENTS_DIR"] == f"{work}/.hpcnav/events"
    assert launch.env["HPCNAV_WORKLOAD"] == launch.name
    assert launch.env["HPCNAV_SITE"] == "demo"
    assert launch.env["HF_HOME"] == f"{work}/hf"
    assert launch.env["OMP_NUM_THREADS"] == "4"
    assert warnings == []


def test_launch_spec_says_what_wont_be_recorded(fake_site: Path) -> None:  # noqa: F811
    with Store() as store:
        c = ctx(store)
        checked = check_spec(spec(env={"X": "$SCRATCH/x"}), c.site, c.adapter)
        launch, warnings = actions.launch_spec(c, checked)
    assert "HPCNAV_EVENTS_DIR" not in launch.env and "--log" not in launch.command
    assert any("events_dir uses $HOME" in w for w in warnings)
    assert any("log on shared storage" in w for w in warnings)
    assert any("env X uses $SCRATCH" in w for w in warnings)


def test_idle_minutes_turns_on_the_idle_guard_for_gpu_jobs_only(site: Path) -> None:
    with Store() as store:
        c = ctx(store)

        def launched(s: JobSpec) -> tuple[list[str], list[str]]:
            launch, warnings = actions.launch_spec(c, check_spec(s, c.site, c.adapter))
            return launch.command, warnings

        command, warnings = launched(spec(idle_minutes=30))
        assert command[:5] == ["hpcnav-run", "--expected-hours", "2", "--idle-minutes", "30"]
        assert warnings == []
        command, warnings = launched(spec(gpu=0, idle_minutes=30))
        assert "--idle-minutes" not in command
        assert any("no GPU to watch" in w for w in warnings)
        command, warnings = launched(spec(command=["hpcnav-run", "--", "x"], idle_minutes=30))
        assert command == ["hpcnav-run", "--", "x"]
        assert any("give it --idle-minutes there" in w for w in warnings)
        assert launched(spec())[0][3] != "--idle-minutes"
        summary = actions.preview(c, spec(idle_minutes=30))["summary"]
        assert summary.endswith("; stops early if its GPU is idle for 30 min")
        assert "idle" not in actions.preview(c, spec())["summary"]
        # A fraction's busy figure is the whole GPU's (Apollo, 2026-11-05): watch its processes.
        # The fake cluster has no fractions, so the checked spec is made here
        frac = spec(gpu=0.1, idle_minutes=30)
        launch, _ = actions.launch_spec(c, CheckedSpec(frac, 0.1, 0.2, {}))
        assert launch.command[3:6] == ["--idle-minutes", "30", "--shared-gpu"]
        assert "--shared-gpu" not in launched(spec(idle_minutes=30))[0]
        summary = actions._submit_summary(c, launch, 0.1, 0.2, verb="submit")
        assert "stops early if its processes sit idle for 30 min" in summary


def test_a_rerun_keeps_the_idle_guard(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        first = actions.submit(c, spec(idle_minutes=20), "first")
        actions.rerun(c, first.job or "", "same again", hours=1)
    calls = sbatch_calls(site)
    assert len(calls) == 2
    for call in calls:
        assert "--idle-minutes 20 " in call[call.index("--wrap") + 1]


# Submitting


def test_a_small_job_is_submitted_under_hpcnav_run(site: Path) -> None:
    with Store() as store:
        out = actions.submit(ctx(store), spec(), "first try of the new loss", args=["job.yaml"])
        assert out.status == "done" and out.job_id and out.gpu_hours == 2
        sub = store.submission("demo", out.job_id)
        assert sub is not None and sub["agent"] == "test-agent" and sub["expected_hours"] == 2
        [action] = store.events(kind="agent.action")
    [call] = sbatch_calls(site)
    wrap = call[call.index("--wrap") + 1]
    assert wrap.startswith("hpcnav-run --expected-hours 2 --log ")
    assert wrap.endswith("-- python train.py --epochs 1")
    assert "OMP_NUM_THREADS=4" in call[call.index("--wrap") - 1]
    p = action.payload
    assert p["command"] == "hpcnav submit" and p["reason"] == "first try of the new loss"
    assert p["agent"] == "test-agent" and p["estimate_gpu_h"] == 2
    assert p["result"]["status"] == "submitted" and p["result"]["job_id"] == out.job_id
    assert action.subject is not None and action.subject.name == out.job


def test_a_large_job_waits_and_approving_submits_exactly_what_was_stored(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        out = actions.submit(c, spec(gpu=2, expected_hours=6), "full run")
        assert out.status == "waiting" and out.request_id
        assert out.approve == f"hpcnav approve {out.request_id} --gpus 2 --gpu-hours 12"
        assert "2 GPUs for about 6 h, about 12 GPU-hours" in out.summary
        assert not sbatch_calls(site)
        [waiting] = actions.requests(store)
        assert waiting["id"] == out.request_id and "approve" in waiting
        assert "launch" not in json.dumps(waiting)  # the stored spec stays out of listings

        with pytest.raises(ActionRefused, match="numbers don't match"):
            actions.approve(c, out.request_id, gpus=2, gpu_hours=6, confirm=always_yes)
        assert not sbatch_calls(site)

        done = actions.approve(c, out.request_id, gpus=2, gpu_hours=12, confirm=always_yes)
        assert done.status == "done" and done.job == out.job
        assert "2 GPUs" in always_yes.shown and "test-agent" in always_yes.shown  # type: ignore[attr-defined]
        [call] = sbatch_calls(site)
        assert call[call.index("--job-name") + 1] == out.job
        sub = store.submission("demo", done.job_id or "")
        assert sub is not None and sub["request_id"] == out.request_id
        assert sub["agent"] == "test-agent"  # the requester, so its own stop needs no approval

        with pytest.raises(ActionRefused, match="already approved"):
            actions.approve(c, out.request_id, gpus=2, gpu_hours=12, confirm=always_yes)
        states = [e.payload["state"] for e in store.events(kind="agent.approval")]
        assert states == ["requested", "approved"]
        [approved] = [e for e in store.events(kind="agent.approval") if e.payload.get("via")]
        assert approved.payload["via"] == "system-dialog"


def test_a_cancelled_dialog_leaves_the_request_waiting(site: Path) -> None:
    def cancel(text: str) -> Any:
        raise ActionRefused("not approved: the dialog was cancelled")

    with Store() as store:
        c = ctx(store)
        out = actions.submit(c, spec(gpu=4), "big")
        assert out.request_id
        with pytest.raises(ActionRefused, match="cancelled"):
            actions.approve(c, out.request_id, gpus=4, gpu_hours=8, confirm=cancel)
        assert store.approval(out.request_id)["state"] == "requested"  # type: ignore[index]
    assert not sbatch_calls(site)


def test_declined_and_expired_requests_cannot_be_approved(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        first = actions.submit(c, spec(gpu=2), "a")
        second = actions.submit(c, spec(gpu=2), "b")
        assert first.request_id and second.request_id
        actions.decline(c, first.request_id)
        with pytest.raises(ActionRefused, match="already declined"):
            actions.approve(c, first.request_id, gpus=2, gpu_hours=4, confirm=always_yes)
        later = ctx(store, now=datetime.now(UTC) + timedelta(hours=25))
        with pytest.raises(ActionRefused, match="already expired"):
            actions.approve(later, second.request_id, gpus=2, gpu_hours=4, confirm=always_yes)
        assert actions.requests(store) == []
        assert {r["state"] for r in actions.requests(store, everything=True)} == {
            "declined",
            "expired",
        }
    assert not sbatch_calls(site)


def test_agents_are_rate_limited_and_people_are_not(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        c.site.approvals.max_agent_submissions_per_hour = 3
        for _ in range(3):
            assert actions.submit(c, spec(gpu=0), "sweep").status == "done"
        out = actions.submit(c, spec(gpu=0), "sweep")
        assert out.status == "waiting" and "last hour" in out.why[0]
        person = ctx(store, PERSON)
        person.site.approvals.max_agent_submissions_per_hour = 3
        assert actions.submit(person, spec(gpu=0), "by hand").status == "done"


def test_agents_get_three_gpu_jobs_at_once(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        for _ in range(3):
            assert actions.submit(c, spec(), "one GPU each").status == "done"
        out = actions.submit(c, spec(), "a fourth")
        assert out.status == "waiting" and "3 GPU jobs running or waiting" in out.why[0]
        assert actions.submit(c, spec(gpu=0), "CPU only is fine").status == "done"


def test_bad_specs_and_missing_reasons_are_refused_and_recorded(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        with pytest.raises(ActionRefused, match="reason"):
            actions.submit(c, spec(), "  ")
        with pytest.raises(ActionRefused, match="not_a_setting"):
            actions.submit(c, spec(extensions={"fake": {"not_a_setting": 1}}), "typo")
        with pytest.raises(ActionRefused, match="kept for HPC Navigator"):
            actions.submit(c, spec(name="hpcnav-mine"), "sneaky")
        results = [e.payload["result"]["status"] for e in store.events(kind="agent.action")]
    assert results == ["refused", "refused", "refused"]
    assert not sbatch_calls(site)


# Stopping, extending, re-running


def test_stop_needs_approval_unless_this_agent_submitted_the_job(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        mine = actions.submit(c, spec(gpu=0), "mine")
        assert actions.stop(c, mine.job or "", "wrong data").status == "done"
        assert stub_jobs(site)[mine.job_id or ""]["state"] == "CANCELLED"

        # a job typed by hand, and one another agent app submitted
        other = actions.submit(ctx(store, AgentInfo("codex")), spec(gpu=0), "codex's")
        for job in ("esm2-finetune", other.job or ""):
            out = actions.stop(c, job, "looks stuck")
            assert out.status == "waiting" and out.approve
            assert "stopping someone else's job needs approval" in out.why[0]
        assert stub_jobs(site)["1001"]["state"] == "RUNNING"
        [first, _] = sorted(r["id"] for r in actions.requests(store))
        done = actions.approve(c, first, gpus=1, gpu_hours=0, confirm=always_yes)
        assert done.status == "done" and stub_jobs(site)["1001"]["state"] == "CANCELLED"
        with pytest.raises(ActionRefused, match="isn't running"):
            actions.stop(c, mine.job or "", "again")


def test_extend_moves_the_time_cap_hpcnav_run_reads(site: Path, tmp_path: Path) -> None:
    with Store() as store:
        c = ctx(store)
        job = actions.submit(c, spec(expected_hours=2), "short run")
        out = actions.extend(c, job.job or "", 3, "it needs longer")
        assert out.status == "done" and "time cap is now 6 h" in out.summary
        guard = tmp_path / "work" / ".hpcnav" / "events" / (job.job or "") / "guard"
        assert (guard / "extend_hours").read_text().strip() == "3"
        out = actions.extend(c, job.job or "", 1, "a bit more")
        assert (guard / "extend_hours").read_text().strip() == "4"
        # 1 GPU x (2 expected + 4 + 3 more) = 9 GPU-hours: over the limit of 8
        out = actions.extend(c, job.job or "", 3, "much more")
        assert out.status == "waiting" and out.gpu_hours == 3
        assert (guard / "extend_hours").read_text().strip() == "4"
        actions.approve(c, out.request_id or 0, gpus=1, gpu_hours=3, confirm=always_yes)
        assert (guard / "extend_hours").read_text().strip() == "7"
        with pytest.raises(ActionRefused, match="no time cap"):
            actions.extend(c, "esm2-finetune", 1, "not ours")


def test_rerun_starts_from_the_spec_that_ran(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        first = actions.submit(c, spec(gpu=0), "first")
        again = actions.rerun(c, first.job or "", "same again", hours=1)
        assert again.status == "done" and again.job != first.job
        assert again.job and again.job.startswith("train-")
        [action] = [
            e for e in store.events(kind="agent.action") if e.payload["command"] == "hpcnav rerun"
        ]
        assert action.payload["reason"] == "same again"
        with pytest.raises(ActionRefused, match="no run record"):
            actions.rerun(c, "test-run", "not ours")


def test_new_job_writes_a_valid_starter_spec(tmp_path: Path) -> None:
    names = [n for n, _ in actions.templates()]
    assert {"pytorch-hf", "cpu-check"} <= set(names)
    out = actions.new_job("pytorch-hf", tmp_path / "job.yaml", name="my-model")
    data = load_yaml(out.read_text())
    assert parse_spec(data).name == "my-model"
    with pytest.raises(ActionRefused, match="already exists"):
        actions.new_job("pytorch-hf", out)
    with pytest.raises(ActionRefused, match="no template"):
        actions.new_job("nope", tmp_path / "x.yaml")


# The commands


def test_submit_command_exits_3_while_waiting(site: Path, tmp_path: Path) -> None:
    path = tmp_path / "big.yaml"
    path.write_text(dump_yaml(spec(gpu=2).to_dict()))
    code, out = run("submit", str(path), "--reason", "full run", "--json")
    assert code == 3 and out["waiting"] and out["data"]["request_id"]
    rid = out["data"]["request_id"]
    code, text = run("submit", str(path), "--reason", "full run")
    assert code == 3 and "Only if they say yes, run:" in text and "hpcnav approve" in text
    code, listed = run("approvals", "--json")
    assert code == 0 and [r["id"] for r in listed["data"]][-1] == rid
    code, out = run("decline", str(rid), "--json")
    assert code == 0 and out["data"]["summary"].startswith(f"Declined request {rid}")
    code, text = run("submit", str(path))  # no --reason: a usage error
    assert code == 2 and "Missing option '--reason'" in text


def test_approve_command_refuses_without_a_dialog(
    site: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "big.yaml"
    path.write_text(dump_yaml(spec(gpu=2).to_dict()))
    _, out = run("submit", str(path), "--reason", "full run", "--json")
    rid = out["data"]["request_id"]
    monkeypatch.setattr("sys.platform", "sunos5")
    code, out = run("approve", str(rid), "--gpus", "2", "--gpu-hours", "4", "--json")
    assert code == 2 and "system dialog" in out["errors"][0]
    assert not sbatch_calls(site)


def test_the_macos_dialog_needs_its_package(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    from hpcnav import approval

    real_import = builtins.__import__

    def no_la(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "LocalAuthentication":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr(builtins, "__import__", no_la)
    with pytest.raises(ActionRefused, match="LocalAuthentication") as exc:
        approval.confirm("approve request 1")
    assert exc.value.fix and "pyobjc-framework-LocalAuthentication" in exc.value.fix


def test_new_job_command(tmp_path: Path) -> None:
    code, out = run("new-job", "--json")
    assert code == 0 and {t["template"] for t in out["data"]} >= {"pytorch-hf", "cpu-check"}
    target = tmp_path / "check.yaml"
    code, out = run("new-job", "cpu-check", "--out", str(target), "--json")
    assert code == 0 and target.exists()


# Run:ai


def runai_adapter(tmp_path: Path, **storage: Any) -> RunaiAdapter:
    bin_dir = tmp_path / "bin"
    replay_stub.install_shim(bin_dir, REPO / "tests/fixtures/runai/2.25", tmp_path / "state")
    site = parse_site_config(
        {
            "schema": "hpcnav.site/1",
            "site": "apollo",
            "display_name": "Apollo (fixtures)",
            "scheduler": {
                "type": "runai",
                "version": "2.25",
                "connection": "local_cli",
                "cli_paths": [str(bin_dir)],
                "projects": ["test-proj"],
                "free_cpu_jobs": True,
            },
            "gpu_types": [{"name": "H200"}],
            "storage": {"workdir_env": "WORKDIR", "mount_env": "MOUNT", **storage},
        }
    )[0]
    return RunaiAdapter(site, LocalCli(site.scheduler.cli_paths))


IMAGE = {"runai": {"image": "nvcr.io/nvidia/pytorch:25.06-py3"}}


def test_runai_submit_command(tmp_path: Path) -> None:
    a = runai_adapter(tmp_path, claim="pvc-x", mount="/scratch/x", workdir="/scratch/x/me")
    argv = a.submit_command(spec(name="t-1", extensions=IMAGE, env={"A": "b,c"}))
    head = argv[: argv.index("--command")]
    assert head[:9] == [
        "runai",
        "training",
        "standard",
        "submit",
        "t-1",
        "-p",
        "test-proj",
        "-i",
        IMAGE["runai"]["image"],
    ]
    # Apollo's policy (2026-11-10) takes the user and group only from the sign-in or the image:
    # --run-as-user asked for another source and every submit was refused
    assert "--run-as-user" not in argv and head[head.index("--backoff-limit") + 1] == "1"
    assert head[head.index("--user-group-source") + 1] == "fromIdpToken"  # the guide, 2026-11-19
    assert head[head.index("--gpu-devices-request") + 1] == "1"
    assert head[head.index("--cpu-core-request") + 1] == "4"
    assert head[head.index("--cpu-memory-request") + 1] == "16000M"
    assert "--large-shm" in head  # GPU jobs get it unless the spec says not
    assert head[head.index("--existing-pvc") + 1] == "claimname=pvc-x,path=/scratch/x"
    assert "WORKDIR=/scratch/x/me" in head and "A=b,c" in head
    assert "--auto-deletion-time-after-completion" not in head
    wrapper = argv[-1]
    assert argv[-4:-1] == ["--", "bash", "-c"] and "'" not in wrapper and "\\" not in wrapper

    frac = a.submit_command(spec(name="t-2", gpu=0.25, extensions=IMAGE))
    assert frac[frac.index("--gpu-portion-request") + 1] == "0.25"
    cpu = a.submit_command(spec(name="t-3", gpu=0, extensions=IMAGE))
    assert not [x for x in cpu if x.startswith("--gpu")] and "--large-shm" not in cpu
    with pytest.raises(SpecRefused, match="whole GPUs"):
        a.submit_command(spec(gpu=1.5, extensions=IMAGE))
    with pytest.raises(SpecRefused, match="image"):
        a.submit_command(spec())
    with pytest.raises(SpecRefused, match="has H200"):
        a.submit_command(spec(gpu_type="A100", extensions=IMAGE))
    with pytest.raises(SpecRefused, match="not one of your projects"):
        a.submit_command(spec(extensions={"runai": {**IMAGE["runai"], "project": "theirs"}}))
    big = spec(command=["python", "-c", "x" * 9000], extensions=IMAGE)
    with pytest.raises(SpecRefused, match="at most 10,000 characters"):
        a.submit_command(big)


def test_runai_job_runs_under_the_wrapper_it_carries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pod side, run by the stub with bash: it unpacks hpcnav-run, which writes the log and
    the job's events where HPC Navigator reads them."""
    work = tmp_path / "work"
    a = runai_adapter(tmp_path, workdir=str(work), mount=str(tmp_path))
    monkeypatch.setenv("FAKE_RUNAI_RUN_JOBS", "1")
    events = work / ".hpcnav" / "events"
    launch = spec(
        name="t-run",
        gpu=0,
        extensions=IMAGE,
        env={"HPCNAV_EVENTS_DIR": str(events), "HPCNAV_WORKLOAD": "t-run", "HPCNAV_RUN_BASH": "1"},
        command=[
            "hpcnav-run",
            "--log",
            str(work / "logs" / "t-run.log"),
            "--",
            "bash",
            "-c",
            'echo "it\'s here: $1"',
            "-",
            "a 'quoted' arg",
        ],
    )
    assert a.submit(launch) == "t-run"
    assert "\nit's here: a 'quoted' arg\n" in (work / "logs" / "t-run.log").read_text()
    kinds = [
        json.loads(x)["kind"] for f in events.rglob("*.jsonl") for x in f.read_text().splitlines()
    ]
    assert "job.exit" in kinds
    assert {j.name: j.state.value for j in a.list_jobs()}["t-run"] == "finished"


def test_runai_job_makes_its_work_folder_if_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new template's workdir usually doesn't exist yet: the pod side makes it."""
    work = tmp_path / "work"
    a = runai_adapter(tmp_path, workdir=str(work), mount=str(tmp_path))
    monkeypatch.setenv("FAKE_RUNAI_RUN_JOBS", "1")
    launch = spec(
        name="t-new",
        gpu=0,
        extensions=IMAGE,
        workdir="$WORKDIR/new-run/here",
        command=["bash", "-c", "pwd > where.txt"],
    )
    assert a.submit(launch) == "t-new"
    assert (work / "new-run/here/where.txt").read_text().strip().endswith("new-run/here")


def test_runai_stop_suspends_and_keeps_the_workload(tmp_path: Path) -> None:
    a = runai_adapter(tmp_path)
    a.submit(spec(name="t-stop", extensions=IMAGE))
    assert a.stop("t-stop").value == "suspended"
    calls = [json.loads(x) for x in (tmp_path / "state" / "calls.jsonl").read_text().splitlines()]
    assert calls[-1][:4] == ["training", "standard", "suspend", "t-stop"]
    assert not [c for c in calls if "delete" in c]
    assert {j.name: j for j in a.list_jobs()}["t-stop"].state.value == "stopped"


def test_runai_stop_waits_while_the_workload_is_being_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run:ai 2.26 refuses a suspend for the first seconds after a submit (2026-12-16): where the
    dialect knows that answer the stop tries again, and it gives up with Run:ai's own words."""
    monkeypatch.setattr(RunaiAdapter, "STOP_RETRY_S", 0)
    monkeypatch.setenv("FAKE_RUNAI_CREATING_SUSPENDS", "3")

    def suspends() -> int:
        calls = (tmp_path / "state" / "calls.jsonl").read_text().splitlines()
        return sum(json.loads(x)[:3] == ["training", "standard", "suspend"] for x in calls)

    a = runai_adapter(tmp_path)
    a.submit(spec(name="t-unknown", extensions=IMAGE))
    with pytest.raises(AdapterError, match="not permitted for Creating workloads"):
        a.stop("t-unknown")  # the 2.25 dialect has no such pattern: no second try
    assert suspends() == 1

    monkeypatch.setitem(a.dialect.errors, "stop_too_soon", "suspend request is not permitted for")
    a.submit(spec(name="t-early", extensions=IMAGE))
    assert a.stop("t-early").value == "suspended" and suspends() == 1 + 4

    monkeypatch.setenv("FAKE_RUNAI_CREATING_SUSPENDS", "99")
    a.submit(spec(name="t-stuck", extensions=IMAGE))
    with pytest.raises(AdapterError, match="not permitted for Creating workloads"):
        a.stop("t-stuck")
    assert suspends() == 5 + RunaiAdapter.STOP_RETRIES + 1


def test_the_packed_wrapper_is_the_real_one_without_comments() -> None:
    import base64
    import gzip

    from hpcnav.adapters.runai import _packed_wrapper

    text = gzip.decompress(base64.b64decode(_packed_wrapper())).decode()
    assert text.startswith("#!/usr/bin/env bash\n") and "\n#" not in text
    # The job's own command shares Run:ai's 10,000 characters; the idle guard (2026-11-05) made
    # the wrapper about 6,200 and its samples (2026-11-10) about 6,500, with indentation stripped
    assert len(_packed_wrapper()) < 6500
    check = subprocess.run(["bash", "-n"], input=text, text=True, capture_output=True)
    assert check.returncode == 0, check.stderr
    assert os.environ.get("HPCNAV_RUN_BASH") is None


def test_a_refusal_keeps_run_ais_whole_message() -> None:
    """Run:ai names the field a policy objects to after its first line (2026-11-10)."""
    from hpcnav.adapters.runai import _error_text
    from hpcnav.connect import CommandResult

    said = (
        "Error: failed to submit standard training. The workload request does not comply with "
        "the policy set by the administrator\nField: security.uidGidSource, Details: the value "
        "of this field must be one of: fromIdpToken, fromTheImage\n"
    )
    text = _error_text(CommandResult(("runai",), 1, "", said))
    assert text.startswith("Error: failed to submit") and "Field: security.uidGidSource" in text
    assert _error_text(CommandResult(("runai",), 7, "", "")) == "exit code 7"


def test_a_researchers_command_still_fits_beside_the_wrapper() -> None:
    """Run:ai rejects a command over 10,000 characters (HPC Navigator stops at COMMAND_LIMIT):
    with the wrapper's samples (2026-11-10) a 1,500-character command still fits."""
    from hpcnav.adapters.runai import COMMAND_LIMIT, _job_wrapper

    guarded = [
        "hpcnav-run",
        "--log",
        "/scratch/rds-lab-rw/jdoe/logs/esm2-finetune.log",
        "--done-marker",
        "/scratch/rds-lab-rw/jdoe/esm2/run/DONE",
        "--expected-hours",
        "4",
        "--idle-minutes",
        "30",
        "--shared-gpu",
        "--",
    ]
    long_command = ["python", "train.py", "--config", "x" * 1500]
    assert (
        len(_job_wrapper(guarded + long_command, "/scratch/rds-lab-rw/jdoe/esm2")) < COMMAND_LIMIT
    )


def test_the_most_a_job_can_hold_counts_start_up_and_stopping(site: Path) -> None:
    """The 2026-10-26 GPU test held its slice 5 min 7 s for a 4.5-min cap: the summary's
    maximum must count start-up, the time cap's check interval and the grace after TERM."""
    assert actions.duration_text(0.05) == "3 min" and actions.duration_text(0.075) == "4.5 min"
    assert actions.duration_text(6) == "6 h" and actions.duration_text(1.25) == "1.25 h"
    small = spec(gpu=0.1, expected_hours=0.05, env={"HPCNAV_RUN_CHECK_S": "15"})
    held = actions.held_at_most(small)
    assert held == pytest.approx(0.075 + (360 + 15 + 120) / 3600)
    assert held * 60 > 5 + 7 / 60  # more than what the live test held
    assert actions.held_at_most(spec(expected_hours=2)) == pytest.approx(3 + 540 / 3600)
    with Store() as store:  # the fake cluster has no fractions: the summary on its own
        summary = actions._submit_summary(ctx(store), small, 0.1, 0.005, verb="submit")
    assert summary.endswith(
        "0.1 of a GPU for about 3 min, about 0.01 GPU-hours; at most 0.02 (0.21 if charged as "
        "whole GPUs), counting start-up and stopping after the time cap at 4.5 min"
    )


def test_extend_says_minutes_under_an_hour(site: Path) -> None:
    with Store() as store:
        c = ctx(store)
        job = actions.submit(c, spec(gpu=0, expected_hours=0.05), "short")
        out = actions.extend(c, job.job or "", 0.1, "a little longer")
    assert "time cap is now 10.5 min (1.5 x 3 min expected, plus 6 min)" in out.summary


@pytest.fixture
def apollo_cli(tmp_path: Path) -> Path:
    import shutil

    from hpcnav.site import user_sites_dir

    fixtures = tmp_path / "fixtures"
    shutil.copytree(REPO / "tests/fixtures/runai/2.25", fixtures)
    theirs = json.loads((fixtures / "describe/running-1.json").read_text())
    theirs["general"].update(name="someone-elses-training", submittedBy="colleague@example.org")
    (fixtures / "describe/someone-elses-training.json").write_text(json.dumps(theirs))
    bin_dir = tmp_path / "bin"
    replay_stub.install_shim(bin_dir, fixtures, tmp_path / "state")
    data = load_yaml((REPO / "sites/apollo/site.yaml").read_text())
    data["scheduler"].update(cli_paths=[str(bin_dir)], projects=["test-proj"])
    user_sites_dir().mkdir(parents=True, exist_ok=True)
    (user_sites_dir() / "apollo.yaml").write_text(dump_yaml(data))
    return tmp_path / "state"


def test_the_researchers_own_job_stops_without_approval_where_stop_keeps_it(
    apollo_cli: Path,
) -> None:
    """Run:ai's stop is a suspend: the researcher's own job, typed in by them, stops when they
    ask; a colleague's still needs approval (E1, 2026-11-05)."""
    code, out = run("stop", "running-1", "--reason", "the researcher asked", "--json")
    assert code == 0 and out["data"]["status"] == "done"
    code, out = run("stop", "someone-elses-training", "--reason", "looks stuck", "--json")
    assert code == 3 and "someone else's job needs approval" in out["data"]["why"][0]
    calls = [json.loads(x) for x in (apollo_cli / "calls.jsonl").read_text().splitlines()]
    suspended = [c[3] for c in calls if c[:3] == ["training", "standard", "suspend"]]
    assert suspended == ["running-1"]


SHELL_TOP = """top - 10:00:00 up 3 days,  0 users,  load average: 1.02, 1.01, 1.00
Tasks:   3 total,   1 running,   2 sleeping,   0 stopped,   0 zombie

    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND
      8 1000      20   0   30.1g   9.2g 512.0m R  99.0   0.4  41:07.33 python3
      1 1000      20   0    6572   4120   3504 S   0.0   0.0   0:00.14 bash
     31 1000      20   0    4680   1332   1148 S   0.0   0.0   0:00.00 tee
"""


def _calls(state: Path) -> list[list[str]]:
    return [json.loads(x) for x in (state / "calls.jsonl").read_text().splitlines()]


def test_a_stop_that_would_not_reach_the_program_waits_for_a_choice(apollo_cli: Path) -> None:
    """Apollo quirk sigterm-to-bash (E4 S2, 2026-11-06): with bash as PID 1, a stop's SIGTERM
    never reaches the program, so its save never runs. Nothing is stopped until the caller
    chooses --let-it-save or --now."""
    (apollo_cli.parent / "fixtures/exec/running-1.top.txt").write_text(SHELL_TOP)
    code, out = run("stop", "running-1", "--reason", "the researcher asked", "--json")
    assert code != 0 and not out["ok"]
    text = json.dumps(out)
    assert "first process is bash" in text and "python3 (PID 8)" in text
    assert "--let-it-save" in text and "--now" in text
    assert not [c for c in _calls(apollo_cli) if c[:3] == ["training", "standard", "suspend"]]


def test_let_it_save_signals_the_program_waits_then_stops(
    apollo_cli: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (apollo_cli.parent / "fixtures/exec/running-1.top.txt").write_text(SHELL_TOP)
    monkeypatch.setenv("HPCNAV_STOP_POLL_S", "0.01")
    code, out = run("stop", "running-1", "--let-it-save", "--reason", "save, then stop", "--json")
    assert code == 0 and out["data"]["status"] == "done", out
    assert "python3 got SIGTERM and exited" in out["data"]["summary"]
    sig = out["data"]["details"]["let_it_save"]["signalled"]
    assert sig == {"pid": "8", "program": "python3", "signal": "TERM"}
    calls = _calls(apollo_cli)
    kill = next(i for i, c in enumerate(calls) if "kill" in c)
    suspend = next(i for i, c in enumerate(calls) if c[:3] == ["training", "standard", "suspend"])
    assert calls[kill][-2:] == ["-TERM", "8"] and kill < suspend


def test_let_it_save_stops_nothing_if_the_program_ignores_sigterm(
    apollo_cli: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixtures = apollo_cli.parent / "fixtures/exec"
    (fixtures / "running-1.top.txt").write_text(SHELL_TOP)
    (fixtures / "running-1.ignore_term").write_text("")
    monkeypatch.setenv("HPCNAV_STOP_POLL_S", "0.01")
    monkeypatch.setenv("HPCNAV_STOP_SAVE_WAIT_S", "0.05")
    code, out = run("stop", "running-1", "--let-it-save", "--reason", "save, then stop", "--json")
    assert code != 0 and "still running" in json.dumps(out)
    assert not [c for c in _calls(apollo_cli) if c[:3] == ["training", "standard", "suspend"]]


def test_now_stops_without_looking_and_says_so(apollo_cli: Path) -> None:
    (apollo_cli.parent / "fixtures/exec/running-1.top.txt").write_text(SHELL_TOP)
    code, out = run("stop", "running-1", "--now", "--reason", "stop it now", "--json")
    assert code == 0 and out["data"]["status"] == "done", out
    assert "no chance to save" in out["data"]["summary"]
    assert not [c for c in _calls(apollo_cli) if c[:3] == ["training", "standard", "exec"]]


def test_a_program_that_is_the_first_process_stops_at_once(apollo_cli: Path) -> None:
    """With the program as PID 1 (exec'd, or under hpcnav-run) the stop's SIGTERM reaches it."""
    top = SHELL_TOP.replace("      8 1000", "      1 1000", 1).replace(
        "      1 1000      20   0    6572", "      9 1000      20   0    6572", 1
    )
    (apollo_cli.parent / "fixtures/exec/running-1.top.txt").write_text(top)
    code, out = run("stop", "running-1", "--reason", "the researcher asked", "--json")
    assert code == 0 and out["data"]["status"] == "done", out
    assert "let_it_save" not in out["data"]["details"]
