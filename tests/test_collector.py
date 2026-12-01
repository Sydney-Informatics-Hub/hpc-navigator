"""The collector: in-job events on shared storage reach the store, through a local folder or a
throwaway CPU job (the Run:ai replay stub runs the job's wrapper here, standing in for a pod)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from hpcnav import collector
from hpcnav.adapters.base import AdapterError
from hpcnav.adapters.runai import RunaiAdapter, replay_stub
from hpcnav.cli import cli
from hpcnav.cluster import open_adapter
from hpcnav.collector import parse_output, sync_events
from hpcnav.collector.live import Live
from hpcnav.collector.loop import Collector
from hpcnav.connect import LocalCli
from hpcnav.events import new
from hpcnav.queries import SiteView
from hpcnav.server import create_app
from hpcnav.site import resolve_sites, user_sites_dir
from hpcnav.site.config import SiteConfig
from hpcnav.store import Store
from hpcnav.yamlio import dump_yaml, load_yaml

from tests.conftest import REPO
from tests.test_read_commands import fake_site, in_job_events

__all__ = ["fake_site"]

FIXTURES = REPO / "tests/fixtures/runai/2.25"


def write_events(folder: Path, job: str = "esm2-finetune", n: int = 3, part: str = "0-0") -> Path:
    """What hpcnav-job writes without HPCNAV_SITE: events that call their site ``local``."""
    path = folder / job / f"{job}-{part}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for i in range(n):
            ev = new(
                "progress",
                site="local",
                source="hpcnav-job",
                subject={"type": "workload", "name": job},
                payload={"done": i + 1, "total": 10, "unit": "samples"},
            )
            fh.write(json.dumps(ev.to_dict()) + "\n")
    return path


def with_storage(site: str, workdir: Path | None, **storage: Any) -> SiteConfig:
    path = user_sites_dir() / f"{site}.yaml"
    data = load_yaml(path.read_text())
    data["storage"] = {
        "workdir_env": "WORKDIR",
        "events_dir": "$WORKDIR/.hpcnav/events",
        "workdir": str(workdir) if workdir else None,
        **storage,
    }
    data["scheduler"]["free_cpu_jobs"] = True
    path.write_text(dump_yaml(data))
    [cfg] = resolve_sites(site)
    return cfg


@pytest.fixture
def demo(fake_site: Path, tmp_path: Path) -> SiteConfig:
    return with_storage("demo", tmp_path / "pvc")


def events_dir(cfg: SiteConfig) -> Path:
    return Path(collector.events_folder(cfg))


# Through a job (the fake cluster runs the job's script with bash here)


def test_a_job_reads_new_lines_once(demo: SiteConfig) -> None:
    folder = events_dir(demo)
    path = write_events(folder, n=3)
    with Store() as s:
        r = sync_events(demo, s, open_adapter(demo), via="job")
        assert r.ok and r.via == "job" and (r.files, r.added) == (1, 3), r
        # attributed to the site whose storage they came from
        assert {e.site for e in s.events(kind="progress")} == {"demo"}
        assert sync_events(demo, s, open_adapter(demo), via="job").added == 0
        write_events(folder, n=2)
        with path.open("a") as fh:
            fh.write('{"half a line')  # being written: left for next time
        r = sync_events(demo, s, open_adapter(demo), via="job")
        assert (r.added, r.duplicates, r.bad_lines) == (2, 0, 0)
        [(key, read_to, _)] = s.offsets("demo", "pvc:")
        assert key == "pvc:esm2-finetune/esm2-finetune-0-0.jsonl"
        assert read_to == path.stat().st_size - len('{"half a line')
    # the projection sees the latest progress
    with Store() as s:
        [w] = [w for w in s.workloads("demo") if w["job_id"] == "esm2-finetune"]
        assert w["progress"]["done"] == 2


def test_a_missing_folder_is_not_an_error(demo: SiteConfig) -> None:
    with Store() as s:
        r = sync_events(demo, s, open_adapter(demo), via="job")
    assert r.ok and r.missing and r.added == 0


def test_large_backlogs_come_in_several_jobs(
    demo: SiteConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    for i in range(4):
        write_events(events_dir(demo), job=f"job-{i}", n=5)
    monkeypatch.setattr(collector, "LIMIT_BYTES", 2500)
    with Store() as s:
        first = sync_events(demo, s, open_adapter(demo), via="job")
        assert first.ok and first.more and first.added < 20
        total = first.added
        for _ in range(10):
            r = sync_events(demo, s, open_adapter(demo), via="job")
            total += r.added
            if not r.more:
                break
    assert total == 20


def test_a_cut_off_output_keeps_only_complete_lines() -> None:
    text = (
        '@@hpcnav-sync start {"root":"/x","now":1}\n'
        '@@hpcnav-sync file {"path":"a.jsonl","from":0,"to":40,"size":40}\n'
        '{"one":1}\n{"two":'
    )
    parsed = parse_output(text)
    assert parsed["end"] is None
    [f] = parsed["files"]
    assert f["data"] == b'{"one":1}\n{"two":'  # trimmed to b'{"one":1}\n' on ingest


def test_the_mode_follows_the_config(fake_site: Path, tmp_path: Path) -> None:
    [cfg] = resolve_sites("demo")
    assert collector.how(cfg, open_adapter(cfg))[0] == "none"  # free_cpu_jobs not set
    cfg = with_storage("demo", tmp_path / "pvc")
    assert collector.how(cfg, open_adapter(cfg))[0] == "job"
    events_dir(cfg).mkdir(parents=True)
    assert collector.how(cfg, open_adapter(cfg))[0] == "local"
    cfg = with_storage("demo", None)
    mode, why = collector.how(cfg, open_adapter(cfg))
    assert mode == "none" and why and "storage.workdir" in why


def test_a_local_folder_is_read_directly(demo: SiteConfig) -> None:
    write_events(events_dir(demo), n=4)
    with Store() as s:
        r = sync_events(demo, s, open_adapter(demo))
    assert r.ok and r.via == "local" and r.added == 4


# Run:ai: the throwaway check job itself


@pytest.fixture
def apollo(tmp_path: Path) -> tuple[SiteConfig, Path]:
    bin_dir, state = tmp_path / "bin", tmp_path / "state"
    replay_stub.install_shim(bin_dir, FIXTURES, state)
    data = load_yaml((REPO / "sites/apollo/site.yaml").read_text())
    data["scheduler"].update(cli_paths=[str(bin_dir)], projects=["test-proj"])
    data["storage"].update(
        claim="pvc-test-proj", mount=str(tmp_path / "scratch"), workdir=str(tmp_path / "me")
    )
    user_sites_dir().mkdir(parents=True, exist_ok=True)
    (user_sites_dir() / "apollo.yaml").write_text(dump_yaml(data))
    [cfg] = resolve_sites("apollo")
    return cfg, state


def calls(state: Path) -> list[list[str]]:
    return [json.loads(c) for c in (state / "calls.jsonl").read_text().splitlines()]


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(RunaiAdapter, "CHECK_POLL_S", 0.01)


def test_runai_check_job_is_cpu_only_and_removes_itself(apollo: tuple[SiteConfig, Path]) -> None:
    cfg, state = apollo
    adapter = RunaiAdapter(cfg, LocalCli(cfg.scheduler.cli_paths))
    out = adapter.run_throwaway_check('echo "hello $WORKDIR"; exit 4', 60, purpose="sync")
    assert out.exit_code == 4 and out.output.strip().endswith("/me") and not out.timed_out
    assert out.name and out.name.startswith("hpcnav-sync-") and len(out.name) <= 50
    [submit] = [c for c in calls(state) if c[:3] == ["training", "standard", "submit"]]
    flags = submit[: submit.index("--")]
    assert not any("gpu" in f for f in flags)
    assert flags[flags.index("--auto-deletion-time-after-completion") + 1] == "10m"
    assert flags[flags.index("--backoff-limit") + 1] == "1"
    assert f"claimname=pvc-test-proj,path={cfg.storage.mount}" in flags
    wrapper = submit[-1]
    assert "\\" not in wrapper and "'" not in wrapper  # neither survives the way into the pod
    assert "[hpcnav] exit" not in out.output


def test_runai_refuses_a_check_too_big_to_submit(apollo: tuple[SiteConfig, Path]) -> None:
    cfg, state = apollo
    adapter = RunaiAdapter(cfg, LocalCli(cfg.scheduler.cli_paths))
    with pytest.raises(AdapterError, match="10,000"):
        adapter.run_throwaway_check("echo " + "x" * 8000, 60)
    assert not (state / "submitted.json").exists()


def test_runai_sync_end_to_end(apollo: tuple[SiteConfig, Path], tmp_path: Path) -> None:
    cfg, _state = apollo
    write_events(tmp_path / "me" / ".hpcnav" / "events", job="demo-gpu-real", n=3)
    adapter = RunaiAdapter(cfg, LocalCli(cfg.scheduler.cli_paths))
    with Store() as s:
        r = sync_events(cfg, s, adapter, via="job")
        assert r.ok and r.added == 3 and r.job and r.job.startswith("hpcnav-sync-")
        assert (collector.last_sync(s, "apollo") or {})["added"] == 3
        # the finished sync job is listed by Run:ai, but it is HPC Navigator's, not yours:
        # left out of the lists and numbers, and its end doesn't call for another sync
        assert r.job in {j.name for j in adapter.list_jobs()}
        view = SiteView(cfg, s, lambda _cfg: adapter)
        assert r.job not in {v.job.name for v in view.jobs(everything=True)}
        assert view.week(view.jobs(everything=True))["jobs"] == view.week(view.jobs())["jobs"]


def test_own_check_jobs_are_recognised_by_name() -> None:
    from hpcnav.adapters.runai import check_name
    from hpcnav.jobs import is_own_check

    assert is_own_check(check_name("sync")) and is_own_check(check_name("check"))
    assert is_own_check("hpcnav-sync-114041-413239")  # as seen on Apollo
    for yours in ("hpcnav-test-envcheck", "hpcnav-sync-mine", "esm2-finetune", None):
        assert not is_own_check(yours)


# The loop, the API and the command


def test_the_loop_syncs_while_jobs_run(demo: SiteConfig) -> None:
    write_events(events_dir(demo), n=2)
    c = Collector(Live(open_adapter))
    assert c.tick("demo") == 30.0  # the fake cluster has running jobs
    with Store() as s:
        assert len(s.events(kind="progress")) == 2
        assert (collector.last_sync(s, "demo") or {})["via"] == "local"
    write_events(events_dir(demo), n=1)
    c.tick("demo")  # within 10 minutes: no second sync
    with Store() as s:
        assert len(s.events(kind="progress")) == 2


def test_api_sync_and_status(demo: SiteConfig) -> None:
    write_events(events_dir(demo), n=2)
    with TestClient(create_app(csrf_token="t"), base_url="http://127.0.0.1") as c:
        assert c.post("/api/sync").status_code == 403
        r = c.post("/api/sync", headers={"x-hpcnav-csrf": "t"})
        assert r.status_code == 200
        [st] = r.json()["sites"]
        assert st["how"] == "local" and st["ok"] is True and st["added"] == 2
        strip = c.get("/api/home").json()["sites"][0]
        assert strip["event_sync"]["synced_at"] and strip["event_sync"]["how"] == "local"


def test_sync_command(demo: SiteConfig) -> None:
    write_events(events_dir(demo), n=2)
    r = CliRunner().invoke(cli, ["sync", "--json"])
    assert r.exit_code == 0, r.output
    [res] = json.loads(r.output)["data"]
    assert res["added"] == 2 and res["via"] == "local"
    r = CliRunner().invoke(cli, ["sync"])
    assert "0 new events from 1 files" in r.output


def test_the_loop_stores_verdicts_for_lists_and_attention(demo: SiteConfig) -> None:
    in_job_events("esm2-finetune")  # 15 min of samples at 96 % busy
    c = Collector(Live(open_adapter))
    c.tick("demo")
    with Store() as s:
        stored = [e.payload["verdict"] for e in s.events(kind="job.verdict")]
    assert "working_well" in stored
    c.tick("demo")  # unchanged since: not stored again
    with Store() as s:
        assert [e.payload["verdict"] for e in s.events(kind="job.verdict")] == stored
    with TestClient(create_app(csrf_token="t"), base_url="http://127.0.0.1") as client:
        jobs = {j["name"]: j for j in client.get("/api/jobs").json()["jobs"]}
    assert jobs["esm2-finetune"]["verdict"]["verdict"] == "working_well"
