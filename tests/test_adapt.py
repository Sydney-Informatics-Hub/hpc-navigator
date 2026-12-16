"""Self-adaptation (WP2.7, part 1): noticing a changed cluster, recording it with names removed,
testing a drafted dialect, applying it with one approval, undoing it, and the protected core
nothing adapted can reach. The changed cluster is Run:ai "2.27" as the tests stand it in: the
2.25 recordings with the phase renamed, one state 2.25 never had, and real-looking names."""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from hpcnav import actions, adapt, alerts
from hpcnav.actions import ActionRefused, Context
from hpcnav.actions import adapt as adapt_actions
from hpcnav.adapt.protect import dialect_refusals, file_refusals, words
from hpcnav.adapt.scrub import Scrubber, ScrubRefused, leaks
from hpcnav.adapters.base import Capabilities, Recording
from hpcnav.adapters.runai import RunaiAdapter
from hpcnav.agents import AgentInfo
from hpcnav.connect import LocalCli
from hpcnav.dialects import load_dialect, load_dialects, override_dir
from hpcnav.doctor import run_site
from hpcnav.queries import SiteView
from hpcnav.resources import home
from hpcnav.site import parse_site_config
from hpcnav.site.pack import Pack
from hpcnav.states import State
from hpcnav.store import Store

from tests.conftest import REPO

FIXTURES = REPO / "tests" / "fixtures" / "runai"
DIALECTS = REPO / "packages/hpcnav/src/hpcnav/adapters/runai/dialects"
SCHEMA = REPO / "schema/dialect/v1/dialect.schema.json"
AGENT = AgentInfo("claude-code", "s1")
REAL_USER = "jane.doe@sydney.edu.au"
REAL_PROJECT = "lab-secret-42"
REAL_NODE = "gpu07.apollo.sydney.edu.au"


def yes(text: str) -> Any:
    return "system-dialog"


def changed_cluster(tmp_path: Path) -> Path:
    out = tmp_path / "cluster-2.27"
    shutil.copytree(FIXTURES / "2.25", out)
    (out / "version.txt").write_text("runai-cli/2.27.3 sdk/2.120.0\n")
    for p in out.rglob("*"):
        if p.is_file():
            text = p.read_text().replace("user@example.org", REAL_USER)
            p.write_text(text.replace("test-proj", REAL_PROJECT))
    for name in ("training_list.json", "workspace_list.json"):
        doc = json.loads((out / name).read_text())
        for item in doc["workloads"]:
            item["workloadPhase"] = item.pop("phase")
            if item["name"] == "waiting-1":
                item["workloadPhase"] = "Pausing"
        (out / name).write_text(json.dumps(doc))
    for p in (out / "describe").glob("*.json"):
        data = json.loads(p.read_text())
        general = data["general"]
        general["workloadState"] = "Pausing" if p.stem == "waiting-1" else general.pop("phase")
        general.pop("phase", None)
        if p.stem == "running-1":
            for pod in data["podsInfo"]["pods"]:
                pod["nodeName"] = REAL_NODE
        p.write_text(json.dumps(data))
    return out


def site_config(tmp_path: Path, fixtures: Path, version: str = "2.25") -> Any:
    from hpcnav.adapters.runai import replay_stub

    bin_dir = tmp_path / "bin"
    replay_stub.install_shim(bin_dir, fixtures, tmp_path / "state")
    return parse_site_config(
        {
            "schema": "hpcnav.site/1",
            "site": "apollo",
            "display_name": "Apollo (test)",
            "scheduler": {
                "type": "runai",
                "version": version,
                "connection": "local_cli",
                "cli_paths": [str(bin_dir)],
                "projects": [REAL_PROJECT if "2.27" in fixtures.name else "test-proj"],
                "free_cpu_jobs": True,
            },
            "gpu_types": [{"name": "H200"}],
            "storage": {"workdir_env": "WORKDIR", "mount_env": "MOUNT"},
        }
    )[0]


def opener(cfg: Any) -> RunaiAdapter:
    return RunaiAdapter(cfg, LocalCli(cfg.scheduler.cli_paths))


def context(store: Store, cfg: Any) -> Context:
    return Context(cfg, store, opener, AGENT)


def edit_candidate(path: Path) -> None:
    """What the agent does: the new field names first, the new state added."""
    text = path.read_text()
    text = re.sub(r'(?m)^  list_phase: +"', '  list_phase:      "workloadPhase|', text)
    text = re.sub(r'(?m)^  phase: +"', '  phase:           "general.workloadState|', text)
    text = text.replace("  Preempted: paused\n", "  Preempted: paused\n  Pausing: paused\n")
    path.write_text(text)


# The dialect schema and the move of acting off for unknown versions


def test_bundled_dialects_fit_the_schema_and_the_schema_knows_every_state_and_flag() -> None:
    from hpcnav.yamlio import load_yaml
    from jsonschema import Draft202012Validator

    schema = json.loads(SCHEMA.read_text())
    for p in REPO.glob("packages/hpcnav/src/hpcnav/adapters/*/dialects/*.yaml"):
        assert not list(Draft202012Validator(schema).iter_errors(load_yaml(p.read_text()))), p
    props = schema["properties"]
    assert set(props["states"]["additionalProperties"]["enum"]) == {s.value for s in State}
    assert set(props["capabilities"]["propertyNames"]["enum"]) == Capabilities.names()


def test_a_version_without_a_dialect_reads_on_but_does_not_act(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    a = opener(cfg)
    before = a.capabilities.can_submit
    assert a.version() == "2.27.3" and before
    assert a.version_warning == "no dialect for version 2.27.3; using the 2.26 dialect"
    assert not a.capabilities.can_submit and not a.capabilities.can_stop
    assert a.capabilities.can_list
    with Store() as store, pytest.raises(ActionRefused) as refused:
        actions.submit(context(store, cfg), adapt_actions._test_spec(), "try")
    assert "submitting jobs is off at Apollo (test)" in str(refused.value)
    assert refused.value.fix and "hpcnav adapt start" in refused.value.fix


# Noticing


def test_drift_is_noticed_named_and_kept_for_one_alert(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    a = opener(cfg)
    a.version()
    a.list_jobs()
    found = a.drift.take()
    assert found["version"] == {"detected": "2.27.3", "nearest": "2.26"}
    assert {"list_phase", "phase"} <= set(found["fields"])
    assert "workloadPhase" in found["fields"]["list_phase"]
    assert a.drift.take()["fields"] == {}  # taken
    with Store() as store:
        d = adapt.note(store, "apollo", found)
        title = adapt.drift_title(d, "Apollo")
        assert title.startswith("Apollo changed: the scheduler is now version 2.27.3")
        assert "fields not found in the scheduler's output (list_phase, phase)" in title
        view = SiteView(cfg, store, opener)
        candidates, _ = alerts.evaluate(view, advice=True)
        [c] = [c for c in candidates if c.rule == "cluster_changed"]
        assert c.link == "/status#changes-apollo" and "hpcnav adapt start" in c.title
        # a later check that finds a dialect for the version clears that part
        adapt.note(store, "apollo", {"version": None, "version_checked": True})
        assert "version" not in adapt.current(store, "apollo")


def test_no_false_alarm_reading_2_24_with_2_25_and_back(tmp_path: Path) -> None:
    d24, d25 = (load_dialect(DIALECTS / f"{v}.yaml") for v in ("2.24", "2.25"))
    for version, other in (("2.24", d25), ("2.25", d24)):
        cfg = site_config(tmp_path / version, FIXTURES / version, version)
        cfg.scheduler.projects[:] = ["example-project" if version == "2.24" else "test-proj"]
        a = opener(cfg)
        a.use_dialects([dataclasses.replace(other, name=version, versions=a.dialect.versions)])
        for job in a.list_jobs():
            a.describe(job.id)
        found = a.drift.take()
        assert not found["fields"] and not found["states"] and not found["errors"], version


def test_doctor_says_what_changed_and_how_to_adapt(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    report = run_site(cfg, adapter=opener(cfg), adapter_error=None, pack=Pack())
    by_id = {c.id: c for c in report.checks}
    assert by_id["scheduler-version"].status == "warn"
    assert "submitting and stopping are off" in by_id["scheduler-version"].message
    assert by_id["cluster-changes"].status == "warn"
    assert "list_phase" in by_id["cluster-changes"].message
    assert by_id["cluster-changes"].fix == adapt.ASK
    assert report.drift and report.drift["version"]["detected"] == "2.27.3"


# Recording with names removed


def test_scrubbing_keeps_one_placeholder_per_name_and_refuses_leaks() -> None:
    s = Scrubber({"workload": ["esm2-sample-17"], "project": [REAL_PROJECT]}, me=REAL_USER)
    data = {
        "name": "esm2-sample-17",
        "project": REAL_PROJECT,
        "submittedBy": REAL_USER,
        "pods": [{"name": "esm2-sample-17-0-0", "nodeName": REAL_NODE, "podIP": "172.16.4.9"}],
        "env": [{"name": "HF_TOKEN", "value": "hf_abcdefghijklmnopqrstuvwx"}],
        "message": f"pulled from registry.{REAL_NODE} by bob@uni.example.edu at 192.168.1.2",
        "command": "x" * 5000,
    }
    out = json.loads(s.json_text(json.dumps(data)))
    assert out["name"] == "job-1" and out["project"] == "proj-1"
    assert out["submittedBy"] == "user@example.org"
    assert out["pods"][0] == {"name": "job-1-0-0", "nodeName": "node-1", "podIP": "10.0.0.1"}
    assert out["env"][0]["value"] == "<redacted>"
    assert out["command"] == "<5000 characters left out>"
    text = json.dumps(out)
    assert not leaks(text) and "sydney" not in text and "bob" not in text
    assert s.path("describe/esm2-sample-17.json") == "describe/job-1.json"
    assert leaks(f"contact {REAL_USER}") == ["an email outside example domains"]
    rec = Recording(files={"x.txt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0"})
    adapt.record_into(rec, home() / "r", {})
    assert (home() / "r" / "x.txt").read_text() == "<token>"


def test_a_recording_that_would_still_hold_a_name_is_not_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Scrubber, "text", lambda self, value: value)
    folder = home() / "r2"
    with pytest.raises(ScrubRefused, match="an email outside example domains"):
        adapt.record_into(Recording(files={"a.txt": f"mail {REAL_USER}"}), folder, {})
    assert not folder.exists()


def test_site_record_removes_names_and_still_replays(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    with Store() as store:
        data = adapt_actions.record(context(store, cfg))
    folder = Path(data["recordings"])
    assert folder == override_dir("apollo").parents[2] / "adapt/apollo/2.27/recordings"
    assert data["projects"] == ["proj-1"] and data["version"] == "2.27.3"
    every = "".join(p.read_text() for p in folder.rglob("*") if p.is_file())
    for real in (REAL_USER, REAL_PROJECT, REAL_NODE, "colleague@example.org", "running-1"):
        assert real not in every, real
    assert not leaks(every)
    assert (folder / "describe").is_dir() and len(list((folder / "describe").glob("*"))) == 8
    assert not [p for p in folder.rglob("logs*")]  # no logs: they can hold research data


# The protected core


def test_protected_keys_are_refused_anywhere_in_a_file() -> None:
    assert file_refusals({"approvals": {"max_gpus": 99}}) == [
        "approvals: approvals is part of the protected safety core"
    ]
    assert file_refusals({"transfer": {"remotes": {"rds": {"roots": ["/"]}}}}) == [
        "transfer.remotes.rds.roots: transfer roots are part of the protected safety core"
    ]
    assert file_refusals({"x": [{"blocked_commands": []}]})
    assert file_refusals({"read_commands": [{"pattern": "runai *"}]})  # can't widen allow rules
    assert not file_refusals({"fields": {"roots": "a.b"}, "states": {}})


def test_a_dialect_may_change_spelling_but_never_what_a_command_does() -> None:
    d25 = load_dialect(DIALECTS / "2.25.yaml")
    d24 = load_dialect(DIALECTS / "2.24.yaml")
    acting = RunaiAdapter.acting_commands

    def with_commands(**changes: list[str]) -> Any:
        return dataclasses.replace(d25, commands={**d25.commands, **changes})

    renamed = with_commands(list_trainings=["runai", "workload", "list", "-p", "{project}"])
    assert dialect_refusals(renamed, d25, acting) == []
    assert (
        "nothing in HPC Navigator deletes"
        in dialect_refusals(
            with_commands(list_trainings=["runai", "training", "delete", "{job}"]), d25, acting
        )[0]
    )
    assert (
        "must still say 'submit'"
        in dialect_refusals(with_commands(submit=["runai", "training", "list"]), d25, acting)[0]
    )
    assert (
        "gains suspend"
        in dialect_refusals(
            with_commands(describe_training=["runai", "training", "suspend", "{job}"]), d25, acting
        )[0]
    )
    assert (
        "gains resume"
        in dialect_refusals(with_commands(submit=[*d25.commands["submit"], "resume"]), d25, acting)[
            0
        ]
    )
    assert dialect_refusals(with_commands(purge_all=["runai", "purge"]), d25, acting)
    on = dataclasses.replace(d24, capabilities={**d24.capabilities, "can_submit": True})
    assert "turning on a new way to act" in dialect_refusals(on, d24, acting)[0]
    assert words(["--auto-deletion-time-after-completion", "{job}"]) == {
        "auto",
        "deletion",
        "time",
        "after",
        "completion",
    }


# The round trip: start, draft, test, apply with one approval, undo


def test_adapt_round_trip(tmp_path: Path) -> None:
    cluster = changed_cluster(tmp_path)
    cfg = site_config(tmp_path, cluster)
    with Store() as store:
        ctx = context(store, cfg)
        started = adapt_actions.start(ctx, "Apollo moved to 2.27")
        folder = Path(started.details["folder"])
        found = started.details["differences"]
        assert any("2.27.3" in w for w in found["noticed"])
        assert {"list_phase", "phase"} <= set(found["fields_not_found"])
        candidate = folder / "candidate.yaml"
        assert 'name: "2.27"' in candidate.read_text()
        assert (folder / "TASK.md").read_text().startswith("# Adapt HPC Navigator to Apollo")

        # untouched, the candidate reads too little and can't be applied
        first = adapt_actions.test(context(store, cfg), "first try")
        assert not first.details["passed"]
        with pytest.raises(ActionRefused, match="didn't pass"):
            adapt_actions.apply(context(store, cfg), "too early")

        edit_candidate(candidate)
        tested = adapt_actions.test(context(store, cfg), "fields renamed")
        report = tested.details
        assert report["passed"], report["checks"]
        assert report["acting_tested"] and "tested with a free CPU-only job" in tested.summary
        assert any("field list_phase" in c for c in report["changes"])
        assert any(c.startswith("state Pausing added") for c in report["changes"])
        names = [s["name"] for s in store.submissions(site="apollo")]
        assert any(n.startswith("adapt-check-") for n in names)

        waiting = adapt_actions.apply(context(store, cfg), "use it")
        assert waiting.waiting and waiting.gpus == 0 and waiting.gpu_hours == 0
        assert waiting.summary.startswith("apply as a local override: Dialect 2.27 for Apollo")
        assert not override_dir("apollo").exists()  # nothing changes before the yes

        done = actions.approve(
            context(store, cfg), waiting.request_id or 0, gpus=0, gpu_hours=0, confirm=yes
        )
        assert done.status == "done" and "adapted 2.27 dialect" in done.summary
        assert adapt.current(store, "apollo") == {}

        a = opener(cfg)
        a.version()
        assert a.dialect.name == "2.27" and a.adapted_locally and a.version_warning is None
        assert a.capabilities.can_submit
        states = {j.name: j.state for j in a.list_jobs()}
        assert State.PAUSED in states.values() and State.UNKNOWN not in states.values()
        assert adapt.overview("apollo")["applied"][0]["name"] == "2.27"

        undone = adapt_actions.undo(context(store, cfg), "back to the release")
        assert "back to the released dialects" in undone.summary
        b = opener(cfg)
        b.version()
        assert b.dialect.origin == "bundled" and b.version_warning
        assert list((override_dir("apollo").parent / "undone").glob("*-2.27.yaml"))


def test_a_name_that_is_not_a_version_takes_the_detected_versions(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    with Store() as store:
        started = adapt_actions.start(context(store, cfg), "a check", name="check-dec")
        text = (Path(started.details["folder"]) / "candidate.yaml").read_text()
        assert 'name: "check-dec"' in text and 'versions: ">=2.27,<2.28"' in text


def test_a_candidate_changed_after_testing_is_not_applied(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    with Store() as store:
        folder = Path(adapt_actions.start(context(store, cfg), "go").details["folder"])
        edit_candidate(folder / "candidate.yaml")
        assert adapt_actions.test(context(store, cfg), "t", live=False).details["passed"]
        waiting = adapt_actions.apply(context(store, cfg), "use it")
        with (folder / "candidate.yaml").open("a") as fh:
            fh.write("\n# a late change\n")
        with pytest.raises(ActionRefused, match="changed after it was tested"):
            actions.approve(
                context(store, cfg), waiting.request_id or 0, gpus=0, gpu_hours=0, confirm=yes
            )
        assert not override_dir("apollo").exists()


def test_untested_acting_is_installed_off(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    with Store() as store:
        folder = Path(adapt_actions.start(context(store, cfg), "go").details["folder"])
        edit_candidate(folder / "candidate.yaml")
        report = adapt_actions.test(context(store, cfg), "t", live=False).details
        assert report["passed"] and not report["acting_tested"]
        assert "submitting and stopping (skipped: --no-live)" in report["untested"]
        rid = adapt_actions.apply(context(store, cfg), "use it").request_id or 0
        actions.approve(context(store, cfg), rid, gpus=0, gpu_hours=0, confirm=yes)
    a = opener(cfg)
    a.version()
    assert a.adapted_locally and not a.capabilities.can_submit and a.capabilities.can_list
    assert "weren't tested" in (override_dir("apollo") / "2.27.yaml").read_text()


def test_a_candidate_touching_the_protected_core_fails_its_test(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    with Store() as store:
        folder = Path(adapt_actions.start(context(store, cfg), "go").details["folder"])
        path = folder / "candidate.yaml"
        edit_candidate(path)
        path.write_text(
            path.read_text().replace(
                "suspend_training:   [runai, training, standard, suspend,",
                "suspend_training:   [runai, training, delete,",
            )
        )
        report = adapt_actions.test(context(store, cfg), "t").details
    assert not report["passed"]
    [core] = [c for c in report["checks"] if c["name"].startswith("leaves the protected")]
    assert not core["ok"] and "nothing in HPC Navigator deletes" in core["detail"]
    assert not any(c["name"].startswith("submit and stop") for c in report["checks"])


def test_share_writes_a_branch_and_pushes_nothing(tmp_path: Path) -> None:
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    repo = tmp_path / "checkout"
    (repo / "packages" / "hpcnav").mkdir(parents=True)
    (repo / "README.md").write_text("x\n")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.org"], check=True)
    with Store() as store:
        folder = Path(adapt_actions.start(context(store, cfg), "go").details["folder"])
        edit_candidate(folder / "candidate.yaml")
        adapt_actions.test(context(store, cfg), "t", live=False)
        out = adapt_actions.share(context(store, cfg), "offer it", repo=repo)
    assert out.details["branch"] == "adapt/apollo-runai-2.27"
    files = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "-r", "--name-only", "adapt/apollo-runai-2.27"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert "packages/hpcnav/src/hpcnav/adapters/runai/dialects/2.27.yaml" in files
    assert not [f for f in files if "fixtures" in f or "recordings" in f]  # they stay local
    remotes = subprocess.run(["git", "-C", str(repo), "remote"], capture_output=True, text=True)
    assert remotes.stdout == ""
    assert (
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True
        ).stdout.count("\n")
        == 1
    )


def test_local_dialects_load_first_and_a_broken_one_is_left_out(tmp_path: Path) -> None:
    folder = override_dir("apollo")
    folder.mkdir(parents=True)
    (folder / "2.25.yaml").write_text(
        (DIALECTS / "2.25.yaml")
        .read_text()
        .replace("Pending: waiting", "Pending: waiting\n  Held: waiting")
    )
    (folder / "2.28.yaml").write_text("name: [broken\n")
    ds = load_dialects(DIALECTS, overrides=folder)
    assert [d.name for d in ds] == ["2.24", "2.25", "2.26"]
    assert ds[1].origin == "local" and "Held" in ds[1].states


def test_the_live_job_waits_for_the_stop_to_settle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run:ai reads Stopping for about 20 s after a suspend (2026-10-26): the test waits, and
    fails if the candidate didn't know a phase it met on the way."""
    monkeypatch.setenv("FAKE_RUNAI_STOPPING_READS", "2")
    monkeypatch.setattr(adapt_actions, "LIVE_FIND_WAIT_S", 0)
    cfg = site_config(tmp_path, changed_cluster(tmp_path))
    with Store() as store:
        folder = Path(adapt_actions.start(context(store, cfg), "go").details["folder"])
        path = folder / "candidate.yaml"
        edit_candidate(path)
        assert "  Stopping: stopped" in path.read_text()
        report = adapt_actions.test(context(store, cfg), "settles").details
        assert report["passed"] and report["acting_tested"], report["checks"]
        assert "stopped (stopped after" in report["checks"][-1]["detail"]

        path.write_text(re.sub(r"(?m)^  Stopping: stopped.*\n", "", path.read_text()))
        report = adapt_actions.test(context(store, cfg), "no Stopping").details
        live = report["checks"][-1]
        assert not report["passed"] and not live["ok"]
        assert "on the way it read Stopping, which the candidate doesn't map" in live["detail"]
        # the installed 2.25 dialect knows Stopping, so it raises no "cluster changed"
        assert "Stopping" not in adapt.current(store, "apollo").get("states", {})
