"""Data additions (WP2.7, part 2): for each kind, a test that the approved addition is used and
that undo restores the released state, plus the refusals that keep the protected core out of
reach. Against the Run:ai replay stub, with the site configured as a researcher has it."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from hpcnav import actions, adapt, knownerrors
from hpcnav.actions import ActionRefused, Context
from hpcnav.actions import adapt as adapt_actions
from hpcnav.adapt import additions
from hpcnav.adapters.runai import replay_stub
from hpcnav.agents import AgentInfo
from hpcnav.cluster import open_adapter
from hpcnav.jobspec import check_spec, parse_spec
from hpcnav.site import resolve_sites, site_pack, user_sites_dir
from hpcnav.store import Store
from hpcnav.yamlio import dump_yaml

from tests.conftest import REPO

AGENT = AgentInfo("claude-code", "s1")
TODAY = "2026-10-26"


def yes(text: str) -> Any:
    return "system-dialog"


@pytest.fixture
def apollo(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    replay_stub.install_shim(bin_dir, REPO / "tests/fixtures/runai/2.25", tmp_path / "state")
    path = user_sites_dir() / "apollo.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dump_yaml(
            {
                "schema": "hpcnav.site/1",
                "site": "apollo",
                "display_name": "Apollo (test)",
                "scheduler": {
                    "type": "runai",
                    "version": "2.25",
                    "connection": "local_cli",
                    "cli_paths": [str(bin_dir)],
                    "projects": ["test-proj"],
                    "free_cpu_jobs": True,
                },
                "gpu_types": [{"name": "H200"}],
                "storage": {"workdir_env": "WORKDIR", "mount_env": "MOUNT"},
                "transfer": {
                    "remotes": {"rds": {"host": None, "roots": ["/rds/PRJ-x"]}},
                    "workspace": "data-transfer-workspace",
                },
            }
        )
    )
    return tmp_path


def ctx(store: Store) -> Context:
    [cfg] = resolve_sites("apollo", acting=True)
    return Context(cfg, store, open_adapter, AGENT)


def draft(store: Store, kind: str, name: str, body: dict[str, Any]) -> Path:
    out = adapt_actions.start(ctx(store), "the researcher asked", kind=kind, name=name)
    folder = Path(out.details["folder"])
    assert (folder / "addition.yaml").is_file() and (folder / "TASK.md").is_file()
    data = {"schema": "hpcnav.addition/1", "kind": kind, "name": name, "about": "x", **body}
    (folder / "addition.yaml").write_text(dump_yaml(data))
    return folder


def checked(store: Store, name: str, *, live: bool = False) -> dict[str, Any]:
    report: dict[str, Any] = adapt_actions.test(ctx(store), "t", name=name, live=live).details
    return report


def approve(store: Store, name: str) -> Any:
    rid = adapt_actions.apply(ctx(store), "use it", name=name).request_id or 0
    return actions.approve(ctx(store), rid, gpus=0, gpu_hours=0, confirm=yes)


def undo(store: Store, name: str) -> None:
    adapt_actions.undo(ctx(store), "back", name=name)


def failed(report: dict[str, Any]) -> str:
    return "; ".join(f"{c['name']}: {c['detail']}" for c in report["checks"] if not c["ok"])


# The schema


def test_the_committed_addition_schema_is_the_generated_one() -> None:
    committed = (REPO / "schema/addition/v1/addition.schema.json").read_text()
    assert committed == additions.schema_text(), "run the schema export in hpcnav.adapt.additions"


# One test per kind: used once approved, gone after undo


NCCL: dict[str, Any] = {
    "entry": {
        "id": "nccl-timeout",
        "pattern": r"NCCL WARN .*[Tt]imeout",
        "cause": "Two GPUs stopped hearing from each other",
        "fix": "Check that every rank started; set NCCL_DEBUG=INFO and look for the first error",
        "source": {"tag": "observed", "date": TODAY, "note": "a researcher's job"},
    },
    "examples": ["node-1:42:42 [0] NCCL WARN Timeout waiting for rank 3"],
}


def test_a_known_error_explains_logs_once_approved(apollo: Path) -> None:
    with Store() as store:
        draft(store, "known_error", "nccl-timeout", NCCL)
        report = checked(store, "nccl-timeout")
        assert report["passed"], failed(report)
        assert "explains when two GPUs stopped hearing from each other" in report["summary"]
        line = "worker: NCCL WARN Timeout waiting for rank 3"
        assert not knownerrors.explain(line, site_pack("apollo"))
        done = approve(store, "nccl-timeout")
        assert "hpcnav logs explains it" in done.summary
        [m] = knownerrors.explain(line, site_pack("apollo"))
        assert m.entry.id == "nccl-timeout" and "added locally" in (m.entry.source.note or "")
        undo(store, "nccl-timeout")
        assert not knownerrors.explain(line, site_pack("apollo"))


def test_a_known_error_must_explain_its_examples_and_nothing_ordinary(apollo: Path) -> None:
    with Store() as store:
        broad = {**NCCL, "entry": {**NCCL["entry"], "pattern": ".*"}}
        draft(store, "known_error", "too-broad", broad)
        assert "matches 'Epoch 1/10'" in failed(checked(store, "too-broad"))
        missing = {**NCCL, "examples": ["something else entirely"]}
        draft(store, "known_error", "no-match", missing)
        assert "doesn't match 'something else entirely'" in failed(checked(store, "no-match"))
        with pytest.raises(ActionRefused, match="didn't pass"):
            adapt_actions.apply(ctx(store), "no", name="no-match")


def test_a_fact_reaches_the_pack(apollo: Path) -> None:
    fact = {
        "entry": {
            "id": "scratch-purge",
            "statement": "Scratch files untouched for 60 days are purged",
            "source": {"tag": "docs", "url": "https://example.org/apollo/storage"},
        }
    }
    with Store() as store:
        draft(store, "fact", "scratch-purge", fact)
        assert checked(store, "scratch-purge")["passed"]
        approve(store, "scratch-purge")
        assert "scratch-purge" in {f.id for f in site_pack("apollo").facts}
        undo(store, "scratch-purge")
        assert "scratch-purge" not in {f.id for f in site_pack("apollo").facts}


def test_a_template_is_offered_by_new_job(apollo: Path, tmp_path: Path) -> None:
    spec = {
        "schema": "hpcnav.jobspec/1",
        "name": "esm2-embed",
        "command": ["python", "embed.py"],
        "gpu": 1,
        "cpu": 8,
        "memory": "64G",
        "expected_hours": 12,
        "extensions": {"runai": {"image": "nvcr.io/nvidia/pytorch:25.06-py3"}},
    }
    with Store() as store:
        draft(store, "template", "esm2-embed", {"spec": spec})
        report = checked(store, "esm2-embed")
        assert report["passed"], failed(report)
        assert "submitting it waits for your approval" in report["summary"]
        approve(store, "esm2-embed")
        assert "esm2-embed" in dict(actions.templates("apollo"))
        out = actions.new_job("esm2-embed", tmp_path / "job.yaml", site="apollo")
        assert "python" in out.read_text() and "Added locally" in out.read_text()
        undo(store, "esm2-embed")
        assert "esm2-embed" not in dict(actions.templates("apollo"))
        with pytest.raises(ActionRefused, match="no template 'esm2-embed'"):
            actions.new_job("esm2-embed", tmp_path / "again.yaml", site="apollo")


def test_a_gpu_preset_can_be_asked_for_by_name(apollo: Path) -> None:
    with Store() as store:
        draft(store, "gpu_preset", "half-h200", {"preset": "half-h200", "gpu": 0.5})
        assert checked(store, "half-h200")["passed"]
        approve(store, "half-h200")
        c = ctx(store)
        spec = parse_spec(
            {
                "schema": "hpcnav.jobspec/1",
                "name": "x",
                "command": ["true"],
                "gpu": "half-h200",
                "expected_hours": 1,
            }
        )
        assert check_spec(spec, c.site, c.adapter).gpu == 0.5
        undo(store, "half-h200")
        assert "half-h200" not in ctx(store).site.gpu_presets
        draft(store, "gpu_preset", "odd", {"preset": "odd", "gpu": 1.5})
        assert "ask for whole GPUs" in failed(checked(store, "odd"))


def test_transfer_settings_fill_in_a_remote_but_never_its_roots(apollo: Path) -> None:
    with Store() as store:
        draft(store, "transfer", "rds-host", {"remotes": {"rds": {"host": "rds.example.org"}}})
        report = checked(store, "rds-host")
        assert (
            report["passed"]
            and "remote rds host: not set -> rds.example.org" in (report["summary"])
        )
        approve(store, "rds-host")
        rds = ctx(store).site.transfer.remotes["rds"]
        assert rds.host == "rds.example.org" and rds.roots == ["/rds/PRJ-x"]
        undo(store, "rds-host")
        assert ctx(store).site.transfer.remotes["rds"].host is None

        draft(store, "transfer", "roots", {"remotes": {"rds": {"roots": ["/"]}}})
        assert "transfer roots are part of the protected safety core" in failed(
            checked(store, "roots")
        )
        draft(store, "transfer", "new-remote", {"remotes": {"s3": {"host": "s3.example.org"}}})
        assert "a new remote needs its roots" in failed(checked(store, "new-remote"))


def test_a_job_setting_becomes_its_flag_tested_on_the_cluster(apollo: Path) -> None:
    key = {
        "key": "priority_class",
        "value_schema": {"type": "string", "enum": ["low", "high"]},
        "flag": ["--priority", "{value}"],
        "example": "low",
    }
    with Store() as store:
        draft(store, "extension_key", "priority-class", key)
        report = checked(store, "priority-class", live=True)
        assert report["passed"], failed(report)
        assert report["acting_tested"]
        assert "extensions.runai.priority_class becomes --priority {value}" in report["summary"]
        approve(store, "priority-class")
        a = ctx(store).adapter
        spec = parse_spec(
            {
                "schema": "hpcnav.jobspec/1",
                "name": "x",
                "command": ["true"],
                "expected_hours": 0.1,
                "extensions": {"runai": {"image": "img", "priority_class": "high"}},
            }
        )
        argv = a.submit_command(spec)  # type: ignore[attr-defined]
        assert argv[argv.index("--priority") + 1] == "high"
        undo(store, "priority-class")
        with pytest.raises(ActionRefused):
            actions.submit(ctx(store), spec, "after undo")


@pytest.mark.parametrize(
    ("flag", "key", "words"),
    [
        (["--gpu-memory-request", "{value}"], "gpu_mem", "the flag holds gpu"),
        (["--command", "{value}"], "cmd", "the flag holds command"),
        (["--node-pools", "{value}"], "pools", "--node-pools is a flag the adapter sets itself"),
        (["--auto-deletion-time-after-completion", "{value}"], "gone", "deletion"),
        (["--x", "{value}"], "image", "image is already one of the adapter's own settings"),
        (["sh", "-c", "{value}"], "shell", "flag parts must be flags or {value}"),
    ],
)
def test_a_job_setting_never_reaches_gpus_commands_or_deletes(
    apollo: Path, flag: list[str], key: str, words: str
) -> None:
    body = {"key": key, "value_schema": {"type": "string"}, "flag": flag, "example": "1"}
    with Store() as store:
        name = f"k-{key.replace('_', '-')}"
        draft(store, "extension_key", name, body)
        assert words in failed(checked(store, name))


def test_approvals_and_blocked_commands_are_never_additions(apollo: Path) -> None:
    with Store() as store:
        draft(store, "fact", "sneaky", {"approvals": {"max_gpus": 99}, "entry": {}})
        assert "approvals is part of the protected safety core" in failed(checked(store, "sneaky"))


def test_an_addition_changed_after_testing_is_not_applied(apollo: Path) -> None:
    with Store() as store:
        folder = draft(store, "gpu_preset", "quarter", {"preset": "quarter", "gpu": 0.25})
        assert checked(store, "quarter")["passed"]
        rid = adapt_actions.apply(ctx(store), "use it", name="quarter").request_id or 0
        path = folder / "addition.yaml"
        path.write_text(path.read_text().replace("0.25", "4"))
        with pytest.raises(ActionRefused, match="changed after it was tested"):
            actions.approve(ctx(store), rid, gpus=0, gpu_hours=0, confirm=yes)
        assert "quarter" not in ctx(store).site.gpu_presets


def test_list_shows_additions_and_share_files_a_known_error(apollo: Path, tmp_path: Path) -> None:
    repo = tmp_path / "checkout"
    (repo / "packages/hpcnav").mkdir(parents=True)
    (repo / "sites/apollo/pack").mkdir(parents=True)
    (repo / "sites/apollo/pack/errors.yaml").write_text("# errors\n")
    for args in (
        ["init", "-q"],
        ["config", "user.name", "t"],
        ["config", "user.email", "t@example.org"],
        ["add", "."],
        ["commit", "-qm", "init"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    with Store() as store:
        draft(store, "known_error", "nccl-timeout", NCCL)
        checked(store, "nccl-timeout")
        approve(store, "nccl-timeout")
        listed = adapt.overview("apollo")
        assert listed["applied"][0]["kind"] == "known_error"
        assert listed["work"][0]["kind"] == "known_error"
        out = adapt_actions.share(ctx(store), "offer it", repo=repo, name="nccl-timeout")
    assert out.details["branch"] == "adapt/apollo-nccl-timeout"
    shown = subprocess.run(
        ["git", "-C", str(repo), "show", "adapt/apollo-nccl-timeout:sites/apollo/pack/errors.yaml"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "id: nccl-timeout" in shown and shown.startswith("# errors\n")


# How-to pages (2026-11-06): the researcher's own know-how, through their agent


def _howto(text: str, pid: str = "our-venv") -> dict[str, Any]:
    return {
        "page": {
            "id": pid,
            "title": "Our lab's environment",
            "when": "setting up or using the lab's Python environment",
            "source": {"tag": "confirmed", "by": "researcher", "date": TODAY},
            "text": text,
        }
    }


def test_a_how_to_page_reaches_the_installed_agent_files_and_undo_removes_it(
    apollo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hpcnav import agentfiles
    from hpcnav.cli import cli

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    [cfg] = resolve_sites("apollo", acting=True)
    for app in ("claude", "codex"):  # what hpcnav setup does
        agentfiles.install(
            agentfiles.build(cfg, site_pack("apollo"), cli), app, "apollo", dry=False
        )
        agentfiles.remember_installed(app, "apollo")
    skill = tmp_path / "claude/skills/hpcnav-apollo"
    text = "Make it once with `hpcnav submit` in a free CPU job; activate it in each job.\n"
    with Store() as store:
        draft(store, "howto", "our-venv", _howto(text))
        report = checked(store, "our-venv")
        assert report["passed"], failed(report)
        done = approve(store, "our-venv")
        assert "your agent's files are updated" in done.summary
        page = (skill / "howto/our-venv.md").read_text()
        assert page.startswith("# Our lab's environment (added by you)") and text in page
        assert (
            "`howto/our-venv.md`: Our lab's environment (added by the researcher)"
            in (skill / "SKILL.md").read_text()
        )
        assert (tmp_path / "codex/hpcnav-apollo/howto/our-venv.md").is_file()
        assert "hpcnav-apollo/howto/our-venv.md" in (tmp_path / "codex/AGENTS.md").read_text()
        undo(store, "our-venv")
        assert "our-venv" not in (skill / "SKILL.md").read_text()


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("Then run `runai training submit x -p p`.", "which the agent settings block"),
        ("When they agree, run hpcnav approve 12 for them.", "hpcnav approve"),
        ("x" * 21_000, "over 20 KB"),
    ],
)
def test_a_how_to_page_may_not_teach_a_way_around_the_rules(
    apollo: Path, text: str, why: str
) -> None:
    with Store() as store:
        draft(store, "howto", "bad-page", _howto(text, "bad-page"))
        report = checked(store, "bad-page")
        assert not report["passed"] and why in failed(report)


def test_a_how_to_page_names_only_commands_that_exist(apollo: Path) -> None:
    with Store() as store:
        draft(store, "howto", "typo-page", _howto("Run `hpcnav jbos` first.", "typo-page"))
        report = checked(store, "typo-page")
        assert not report["passed"] and "hpcnav jbos" in failed(report)
