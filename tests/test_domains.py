"""Domain packs (WP2.8): every bundled pack loads; each researcher turns their own on, which
changes only templates, known errors, tool profiles, progress readers, the glossary and the
agent files; a job within its tool's profile reads "as expected" and raises no efficiency
alert, an inferred profile never applies; progress readers turn a tool's files into progress;
and a pack can't carry approvals, limits or blocked commands."""

from __future__ import annotations

import importlib
import json
import os
import shlex
import shutil
import subprocess
import textwrap
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from hpcnav import alerts, domains, knownerrors, progress
from hpcnav.actions import template_fields
from hpcnav.agentfiles import build
from hpcnav.cli import cli
from hpcnav.cli.read import _groups, _progress
from hpcnav.cluster import open_adapter
from hpcnav.collector import sync_events
from hpcnav.events import format_time, new
from hpcnav.jobs import Job, Resources
from hpcnav.jobspec import load_spec
from hpcnav.queries import SiteView, save_prefs
from hpcnav.readers.dorado import READER as DORADO
from hpcnav.readers.nextflow import READER as NEXTFLOW
from hpcnav.resources import domains_dir
from hpcnav.server import create_app
from hpcnav.site import resolve_sites, site_pack
from hpcnav.site.config import SiteConfig
from hpcnav.states import State
from hpcnav.store import Store
from hpcnav.verdicts import Expected, assess
from hpcnav.yamlio import load_yaml

from tests.conftest import REPO
from tests.test_actions import site
from tests.test_collector import with_storage
from tests.test_read_commands import fake_site
from tests.test_verdicts import NOW, metrics
from tests.test_verdicts_ported import HOST_UTILS

__all__ = ["fake_site", "site"]  # fixtures, used by name below

FIXTURES = REPO / "tests/fixtures/domains"
TRACE = FIXTURES / "execution_trace_2026-10-26_09-00-00.txt"
TOKEN = "test-token"


def run(*args: str) -> Any:
    result = CliRunner().invoke(cli, [*args, "--json"])
    return result.exit_code, json.loads(result.output)


# The packs themselves


def test_every_bundled_pack_loads_and_its_templates_are_valid_specs() -> None:
    names = list(domains.available())
    assert "bioinformatics" in names
    for name in names:
        d = domains.load(name)
        assert d.templates and d.agent_md
        for t in d.templates:
            assert t.text.startswith("#"), f"{t.full_name} explains itself in comments"
        for entry in d.entries():
            assert entry.source.tag in ("docs", "observed", "confirmed", "inferred")


def test_the_committed_schemas_are_the_generated_ones(tmp_path: Path) -> None:
    for path in domains.write_schemas(tmp_path):
        committed = REPO / "schema/domain/v1" / path.name
        assert committed.read_text() == path.read_text(), "run: uv run python -m hpcnav.domains"


def copy_pack(tmp_path: Path) -> Path:
    folder = tmp_path / "bioinformatics"
    shutil.copytree(domains_dir() / "bioinformatics", folder)
    return folder


@pytest.mark.parametrize("extra", ["approvals.yaml", "blocked_commands.yaml", "limits.yaml"])
def test_a_pack_cant_carry_rules_in_its_own_files(tmp_path: Path, extra: str) -> None:
    folder = copy_pack(tmp_path)
    (folder / extra).write_text("max_gpus: 64\n")
    with pytest.raises(domains.DomainError, match="never approvals, limits or blocked"):
        domains.load_domain(folder)


@pytest.mark.parametrize("key", ["approvals", "blocked_commands", "limits"])
def test_a_pack_cant_carry_rules_in_domain_yaml(tmp_path: Path, key: str) -> None:
    folder = copy_pack(tmp_path)
    with (folder / "domain.yaml").open("a") as fh:
        fh.write(f"{key}: {{max_gpus: 64}}\n")
    with pytest.raises(domains.DomainError, match="Extra inputs are not permitted"):
        domains.load_domain(folder)


def test_a_reader_reads_only_inside_the_job_s_folder(tmp_path: Path) -> None:
    folder = copy_pack(tmp_path)
    readers = folder / "readers.yaml"
    readers.write_text(readers.read_text().replace("- trace.txt", "- ../../etc/passwd"))
    with pytest.raises(domains.DomainError, match="inside the job's folder"):
        domains.load_domain(folder)


def test_templates_must_be_listed_with_their_source(tmp_path: Path) -> None:
    folder = copy_pack(tmp_path)
    shutil.copy(folder / "templates/scvi-tools.yaml", folder / "templates/unlisted.yaml")
    with pytest.raises(domains.DomainError, match=r"not in domain\.yaml: unlisted"):
        domains.load_domain(folder)


# The AlphaFold3 templates check their set-up before anything runs


def af3_command(name: str) -> str:
    [t] = [t for t in domains.load("bioinformatics").templates if t.full_name.endswith(name)]
    return str(template_fields(load_yaml(t.text))["command"])


def run_af3(name: str, tmp_path: Path, workdir: Path | None, *present: str) -> tuple[int, str, str]:
    """The template's command in bash, with $WORKDIR set to ``workdir`` holding ``present``
    (names ending in / are folders) and a stub ``python`` and ``/app/alphafold`` in its place."""
    command = af3_command(name)
    assert command.count("cd /app/alphafold && python run_alphafold.py") == 1  # the image needs it
    app, bin_ = tmp_path / "app", tmp_path / "bin"
    app.mkdir()
    bin_.mkdir()
    stub = bin_ / "python"
    stub.write_text('#!/bin/sh\necho "python ran: $@"\n')
    stub.chmod(0o755)
    env = {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "WORKDIR": str(workdir or "")}
    for item in present:
        target = (workdir or tmp_path) / "alphafold3" / item
        if item.endswith("/"):
            target.mkdir(parents=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x")
    command = command.replace("cd /app/alphafold", f"cd {shlex.quote(str(app))}")
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", command],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return done.returncode, done.stdout, done.stderr


AF3_ALIGN = "alphafold3-align"
AF3_PREDICT = "alphafold3-predict"
ALIGN_FILES = ("input.json", "params/af3.bin", "db/")
PREDICT_FILES = ("output/input/input_data.json", "params/af3.bin")


@pytest.mark.parametrize(
    ("name", "files", "needs"),
    [
        (
            AF3_ALIGN,
            ALIGN_FILES,
            {
                "input.json": "Step 3",
                "params/af3.bin": "Step 1",
                "db": "Step 2",
            },
        ),
        (
            AF3_PREDICT,
            PREDICT_FILES,
            {"output/input/input_data.json": "Step 4", "params/af3.bin": "Step 1"},
        ),
    ],
)
def test_af3_templates_name_what_is_missing_and_stop_before_running(
    tmp_path: Path, name: str, files: tuple[str, ...], needs: dict[str, str]
) -> None:
    work = tmp_path / "me"
    work.mkdir()
    code, out, err = run_af3(name, tmp_path, work)  # nothing set up yet
    assert code == 1 and "python ran" not in out
    lines = err.strip().splitlines()
    assert len(lines) == len(needs), err  # all that is missing, in one go
    for line, (path, step) in zip(lines, needs.items(), strict=True):
        assert line.startswith("AlphaFold3 cannot start yet:")
        assert f"{work}/alphafold3/{path}" in line and step in line
    assert "Google DeepMind" in err  # the weights are the researcher's to request

    for gone in files:  # one thing missing at a time: only that one is named
        tmp = tmp_path / f"without-{gone.strip('/').replace('/', '-')}"
        tmp.mkdir()
        folder = tmp / "me"
        folder.mkdir()
        code, out, err = run_af3(name, tmp, folder, *[f for f in files if f != gone])
        assert code == 1 and "python ran" not in out
        [line] = err.strip().splitlines()
        assert f"{folder}/alphafold3/{gone.rstrip('/')}" in line

    done = tmp_path / "ready"
    done.mkdir()
    code, out, err = run_af3(name, done, done / "me", *files)
    assert code == 0 and not err and "python ran: run_alphafold.py --json_path=" in out
    assert f"--model_dir={done}/me/alphafold3/params" in out


def test_af3_templates_say_when_the_work_folder_is_not_set(tmp_path: Path) -> None:
    for name in (AF3_ALIGN, AF3_PREDICT):
        folder = tmp_path / name
        folder.mkdir()
        code, out, err = run_af3(name, folder, None)
        assert code == 1 and "python ran" not in out
        [line] = err.strip().splitlines()  # not "/alphafold3/params/af3.bin is missing"
        assert "WORKDIR is empty" in line and "storage.workdir" in line


def test_af3_set_up_message_is_a_known_error(site: Path, tmp_path: Path) -> None:
    messages = []
    for name in (AF3_ALIGN, AF3_PREDICT):
        folder = tmp_path / name
        folder.mkdir()
        work = folder / "me"
        work.mkdir()
        messages += run_af3(name, folder, work)[2].splitlines()
    assert len(messages) == 5 and not [m for m in messages if knownerrors.explain(m)]  # pack off
    domains.turn_on("bioinformatics")
    for message in messages:
        [m] = knownerrors.explain(message)
        assert m.entry.id == "af3-setup-incomplete"
    [entry] = [e for e in knownerrors.entries() if e.id == "af3-setup-incomplete"]
    assert entry.source.tag == "docs" and "Step 1" in entry.fix and "Google DeepMind" in entry.fix


# Turned on per researcher


def test_on_and_off_change_only_what_the_pack_adds(site: Path) -> None:
    [cfg] = resolve_sites("demo")
    before = build(cfg, site_pack("demo"), cli, domains.on())
    _, out = run("new-job")
    assert not [t for t in out["data"] if t["template"].startswith("bioinformatics/")]
    assert run("domain", "list")[1]["data"][0]["on"] is False

    code, out = run("domain", "on", "bioinformatics")
    assert code == 0 and domains.chosen() == ["bioinformatics"]
    _, out = run("new-job")
    assert "bioinformatics/nextflow-local" in {t["template"] for t in out["data"]}
    line = "FileNotFoundError: [Errno 2] No such file: '/scratch/p/alphafold3/params/af3.bin'"
    [m] = knownerrors.explain(line)
    assert m.entry.id == "af3-weights-missing"
    inferred = "colabfold-msa-server-limit"
    assert not [e for e in knownerrors.entries() if e.id == inferred]
    with_domain = build(cfg, site_pack("demo"), cli, domains.on())
    assert "## Bioinformatics (domain pack)" in with_domain.skill
    assert "`bioinformatics/dorado-basecalling`" in with_domain.agents_md
    # the settings and the site's own pack don't change
    assert with_domain.claude_settings == before.claude_settings
    assert with_domain.codex_rules == before.codex_rules
    assert with_domain.skill.startswith(before.skill.rstrip("\n"))

    code, out = run("domain", "off", "bioinformatics")
    assert code == 0 and domains.chosen() == []
    assert build(cfg, site_pack("demo"), cli, domains.on()) == before
    assert not knownerrors.explain(line)


def test_new_job_writes_a_domain_template(site: Path, tmp_path: Path) -> None:
    out = tmp_path / "run.yaml"
    code, data = run("new-job", "bioinformatics/nextflow-local", "--out", str(out))
    assert code == 2 and "domain on" in data["errors"][0]  # off: not there, and how to get it
    domains.turn_on("bioinformatics")
    code, data = run("new-job", "bioinformatics/nextflow-local", "--out", str(out))
    assert code == 0, data
    spec = load_spec(out)
    assert spec.labels == {"tool": "nextflow"} and spec.gpu == 0


def test_a_site_suggests_domains_but_never_turns_them_on() -> None:
    code, out = run("site", "add", "apollo")
    assert code == 0 and out["data"]["domains_suggested"] == ["bioinformatics"]
    assert domains.chosen() == []
    [row] = [r for r in run("domain", "list")[1]["data"] if r["name"] == "bioinformatics"]
    assert row["suggested"] is True and row["on"] is False


def test_domain_show_says_which_profiles_apply() -> None:
    code, out = run("domain", "show", "bioinformatics")
    assert code == 0
    assert {p["id"] for p in out["data"]["profiles"]} >= {"nextflow", "dorado", "alphafold3"}
    assert not any(p["applied"] for p in out["data"]["profiles"])  # all inferred, for now


# A pack in its own package, a confirmed profile, and the verdicts


LAB = {
    "domain.yaml": """\
        schema: hpcnav.domain/1
        name: protein-lab
        title: Protein lab
        about: Our lab's protein language models.
        owners: [{name: The lab}]
        plugin_api: 1
        """,
    "profiles.yaml": """\
        - id: esm
          tool: ESM fine-tuning
          match: {commands: ['train\\.py']}
          gpu: {busy_pct: {low: 30, high: 60}, fraction_enough: true}
          source: {tag: observed, date: "2026-10-20", platform: "fake 23.11"}
        - id: guessed
          tool: A guessed tool
          match: {commands: ['guess\\.py']}
          gpu: {busy_pct: {low: 0, high: 100}}
          source: {tag: inferred}
        """,
}


@pytest.fixture
def lab_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A group's private pack, installed the way pip would lay it out, with a known_errors
    plugin named after it."""
    sp = tmp_path / "site-packages"
    pkg = sp / "protein_lab"
    (pkg / "domain").mkdir(parents=True)
    for name, text in LAB.items():
        (pkg / "domain" / name).write_text(textwrap.dedent(text))
    (pkg / "__init__.py").write_text(
        "from pathlib import Path\nplugin_api = 1\nDOMAIN_DIR = Path(__file__).parent / 'domain'\n"
        "KNOWN_ERRORS = [{'id': 'lab-weights', 'pattern': 'lab weights missing', "
        "'cause': 'The weights are not on the PVC', 'fix': 'Copy them from RDS', "
        "'source': {'tag': 'confirmed', 'by': 'the lab', 'date': '2026-10-20'}}]\n"
    )
    dist = sp / "protein_lab-0.1.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: protein-lab\nVersion: 0.1\n")
    (dist / "entry_points.txt").write_text(
        "[hpcnav.domains]\nprotein-lab = protein_lab\n\n"
        "[hpcnav.known_errors]\nprotein-lab = protein_lab\n"
    )
    monkeypatch.syspath_prepend(str(sp))
    importlib.invalidate_caches()
    return sp


def test_a_packaged_pack_and_its_known_errors_load_by_name(lab_package: Path) -> None:
    assert domains.available()["protein-lab"] == "protein-lab 0.1"
    assert not knownerrors.explain("lab weights missing")  # not on: not loaded
    domains.turn_on("protein-lab")
    [m] = knownerrors.explain("ERROR: lab weights missing")
    assert m.entry.fix == "Copy them from RDS"


def running(gpu: float = 1) -> Job:
    return Job(
        site="demo",
        id="w1",
        name="esm2",
        state=State.RUNNING,
        started_at=NOW - timedelta(minutes=60),
        resources=Resources(gpu=gpu),
    )


def expected(confirmed: bool = True, low: float = 30, high: float = 60) -> Expected:
    return Expected("esm", "ESM fine-tuning", "protein-lab", (low, high), None, True, confirmed)


def test_within_its_tool_s_profile_a_job_reads_as_expected() -> None:
    plain = assess(running(), metrics(HOST_UTILS), NOW).verdict
    assert plain is not None and plain.name == "too_big_a_gpu"
    v = assess(running(), metrics(HOST_UTILS), NOW, expected=expected()).verdict
    assert v is not None and v.name == "working_well"
    assert v.title == "As expected for ESM fine-tuning"
    assert v.plain == "GPU busy 44 %: as expected for ESM fine-tuning"
    assert v.suggestion == "A GPU fraction is enough for ESM fine-tuning: ask for one next time"
    assert v.evidence["profile"]["applied"] and v.evidence["without_profile"] == "too_big_a_gpu"
    on_fraction = assess(running(0.5), metrics(HOST_UTILS), NOW, expected=expected()).verdict
    assert on_fraction is not None and on_fraction.suggestion is None


def test_an_inferred_or_out_of_range_profile_is_shown_not_applied() -> None:
    for exp, why in (
        (expected(confirmed=False), "inferred"),
        (expected(low=70, high=100), "outside what ESM fine-tuning usually shows"),
    ):
        v = assess(running(), metrics(HOST_UTILS), NOW, expected=exp).verdict
        assert v is not None and v.name == "too_big_a_gpu" and v.title == "Too big a GPU"
        assert not v.evidence["profile"]["applied"] and why in v.evidence["profile"]["why"]


def test_an_idle_gpu_is_never_as_expected() -> None:
    v = assess(running(), metrics([0] * 30), NOW, expected=expected(low=0, high=100)).verdict
    assert v is not None and v.name == "idle" and not v.evidence["profile"]["applied"]


def gpu_samples(store: Store, utils: Sequence[float], name: str = "esm2-finetune") -> None:
    t0 = datetime.now(UTC)
    for i, u in enumerate(reversed(utils)):
        store.add(
            new(
                "job.metrics",
                site="demo",
                source="hpcnav-job",
                subject={"type": "workload", "name": name},
                time=t0 - timedelta(minutes=i),
                payload={
                    "gpu_util_pct": u,
                    "gpu_mem_used_bytes": 17 * 1024**3,
                    "gpu_mem_total_bytes": 141 * 1024**3,
                    "gpu_count": 1,
                    "origin": "nvml",
                },
            )
        )


def submitted(store: Store, launch: dict[str, Any], job_id: str, name: str) -> None:
    store.add_submission(
        {
            "site": "demo",
            "job_id": job_id,
            "name": name,
            "created_at": format_time(datetime.now(UTC)),
            "agent": "claude",
            "session": None,
            "reason": "test",
            "request_id": None,
            "spec": {"launch": launch, "spec": launch},
            "gpus": launch.get("gpu", 0),
            "expected_hours": launch.get("expected_hours", 1),
        }
    )


def low_efficiency(store: Store) -> list[str]:
    [cfg] = resolve_sites("demo")
    view = SiteView(cfg, store, open_adapter)
    view.update_verdicts()
    found, _ = alerts.evaluate(view, advice=True)
    return [c.subject for c in found if c.rule == "low_efficiency"]


def test_a_job_judged_by_its_tool_raises_no_efficiency_alert(site: Path, lab_package: Path) -> None:
    launch = {"name": "esm2-finetune", "command": ["python", "train.py"], "gpu": 1}
    with Store() as store:
        gpu_samples(store, HOST_UTILS)
        submitted(store, launch, "1001", "esm2-finetune")
        assert low_efficiency(store) == ["1001"]
    domains.turn_on("protein-lab")
    with Store() as store:
        assert low_efficiency(store) == []
        [cfg] = resolve_sites("demo")
        [v] = [v for v in SiteView(cfg, store, open_adapter).jobs() if v.job.id == "1001"]
        assert v.to_dict()["verdict"]["title"] == "As expected for ESM fine-tuning"


def test_an_inferred_profile_still_raises_the_alert(site: Path, lab_package: Path) -> None:
    domains.turn_on("protein-lab")
    launch = {"name": "esm2-finetune", "command": ["python", "guess.py"], "gpu": 1}
    with Store() as store:
        gpu_samples(store, HOST_UTILS)
        submitted(store, launch, "1001", "esm2-finetune")
        assert low_efficiency(store) == ["1001"]


# Progress readers


def test_the_nextflow_reader_gives_tasks_done_per_sample() -> None:
    r = NEXTFLOW.read(TRACE.read_text())
    assert r is not None and r.unit == "tasks"
    # a retried task counts once, by its last attempt; a cached one counts as done
    assert (r.done, r.failed) == (6, 1)
    assert [(g.name, g.done, g.failed) for g in r.groups] == [
        ("RAP1_UNINDUCED_REP1", 1, 0),
        ("WT_REP1", 2, 0),
        ("WT_REP2", 2, 1),
    ]
    assert NEXTFLOW.read("not a trace\n") is None


def test_the_dorado_reader_counts_reads_per_barcode() -> None:
    r = DORADO.read((FIXTURES / "sequencing_summary.txt").read_text())
    assert r is not None and r.done == 4 and r.unit == "reads basecalled"
    assert [(g.name, g.done) for g in r.groups] == [
        ("barcode01", 2),
        ("barcode02", 1),
        ("unclassified", 1),
    ]


def nextflow_job(cfg: SiteConfig, store: Store) -> Path:
    """A Nextflow job submitted through HPC Navigator, its trace in its folder."""
    folder = Path(cfg.storage.workdir or "") / "rnaseq"
    (folder / "results/pipeline_info").mkdir(parents=True)
    shutil.copy(TRACE, folder / "results/pipeline_info" / TRACE.name)
    launch = {
        "name": "rnaseq-run",
        "command": ["bash", "-c", "nextflow run nf-core/rnaseq"],
        "workdir": "$WORKDIR/rnaseq",
        "labels": {"tool": "nextflow"},
    }
    submitted(store, launch, "2001", "rnaseq-run")
    return folder


@pytest.mark.parametrize("via", ["local", "job"])
def test_the_event_sync_reads_a_pipeline_s_trace(fake_site: Path, tmp_path: Path, via: str) -> None:
    cfg = with_storage("demo", tmp_path / "pvc")
    Path(cfg.storage.workdir or "", ".hpcnav/events").mkdir(parents=True)
    with Store() as store:
        nextflow_job(cfg, store)
        r = sync_events(cfg, store, open_adapter(cfg), via=via)  # type: ignore[arg-type]
        assert r.ok and r.progress == 0, r  # the domain is off: nothing read
    domains.turn_on("bioinformatics")
    with Store() as store:
        r = sync_events(cfg, store, open_adapter(cfg), via=via)  # type: ignore[arg-type]
        assert r.ok and r.progress == 1, r
        [ev] = store.events(kind="progress", subject_id="2001")
        assert ev.source == progress.SOURCE and ev.payload["tool"] == "Nextflow"
        assert ev.payload["done"] == 6 and len(ev.payload["groups"]) == 3
        again = sync_events(cfg, store, open_adapter(cfg), via=via)  # type: ignore[arg-type]
        assert again.progress == 0  # unchanged: not stored twice
        p = ev.payload
    # as hpcnav status says it, the samples numbered in restricted mode
    assert _progress(p) == "6 tasks, 1 failed"
    assert _groups(p, False) == [
        "  Per sample: RAP1_UNINDUCED_REP1 1, WT_REP1 2, WT_REP2 2 (1 failed)"
    ]
    assert _groups(p, True) == ["  Per sample: sample 1 1, sample 2 2, sample 3 2 (1 failed)"]


def test_restricted_mode_hides_sample_names(site: Path, tmp_path: Path) -> None:
    domains.turn_on("bioinformatics")
    [cfg] = resolve_sites("demo")
    with Store() as store:
        nextflow_job(cfg, store)
        assert progress.sync_local(cfg, store, datetime.now(UTC)) == 1
        p = store.events(kind="progress", subject_id="2001")[-1].payload
        store.add(
            new(
                "progress",
                site="demo",
                source="hpcnav-job",
                subject={"type": "workload", "name": "esm2-finetune", "id": "1001"},
                payload=p,
            )
        )
        save_prefs(store, restricted=True)
    app = create_app(csrf_token=TOKEN, static_dir=tmp_path / "no-pages")
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        job = client.get("/api/jobs/demo/1001").json()["job"]
    assert [g["name"] for g in job["progress"]["groups"]] == ["sample 1", "sample 2", "sample 3"]
    assert "WT_REP1" not in json.dumps(job)


def test_the_newest_matching_file_inside_the_folder_is_read(tmp_path: Path) -> None:
    (tmp_path / "job").mkdir()
    old, new_ = tmp_path / "job/trace-1.txt", tmp_path / "job/trace-2.txt"
    old.write_text("old")
    new_.write_text("new")
    (tmp_path / "secret.txt").write_text("outside")
    (tmp_path / "job/trace-3.txt").symlink_to(tmp_path / "secret.txt")
    import os

    os.utime(old, (1, 1))
    os.utime(new_, (2, 2))
    assert progress.newest_file(str(tmp_path / "job"), ["trace-*.txt"]) == str(new_.resolve())
