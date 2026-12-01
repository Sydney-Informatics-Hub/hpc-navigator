"""``hpcnav setup``: one question per run, the institution first, nothing written without --run,
and the same answers twice change nothing."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from hpcnav import agents, domains
from hpcnav.agentfiles import claude_home, codex_home
from hpcnav.cli import cli as main
from hpcnav.institutions import local_dir
from hpcnav.setup import _holds, _set_line
from hpcnav.site import load_site_config, user_sites_dir
from hpcnav.site.pack import PackError, load_pack
from hpcnav.store import Store

from tests.conftest import REPO

setup_cli = importlib.import_module("hpcnav.cli.setup")  # the name hpcnav.cli.setup is the command
_real_doctor = setup_cli._doctor

ANSWERS = [
    "--institution",
    "usyd",
    "--has-access",
    "--answer",
    "project=my-proj",
    "--answer",
    "claim=pvc-my-proj",
    "--answer",
    "workdir=/scratch/my-proj/me",
]


@pytest.fixture(autouse=True)
def no_cluster(monkeypatch: pytest.MonkeyPatch) -> None:
    """Doctor would reach the cluster; the app is whatever the test says."""
    monkeypatch.setattr(
        setup_cli, "_doctor", lambda site: {"stored": True, "worst": "pass", "problems": []}
    )
    monkeypatch.setattr(agents, "detect", lambda *a, **k: agents.AgentInfo(None))


def run(*args: str) -> tuple[int, dict[str, Any]]:
    result = CliRunner().invoke(main, ["setup", *args, "--json"])
    return result.exit_code, json.loads(result.output)


def written(hpcnav_home: Path) -> list[Path]:
    homes = [hpcnav_home, claude_home(), codex_home()]
    return [p for h in homes if h.exists() for p in h.rglob("*") if p.is_file()]


# the questions, in order


def test_it_asks_the_institution_first_and_writes_nothing(hpcnav_home: Path) -> None:
    code, out = run()
    q = out["data"]["question"]
    assert code == 0 and q["id"] == "institution"
    assert [c["value"] for c in q["choices"]] == ["usyd", "none"]
    assert out["data"]["next"] == "hpcnav setup --institution VALUE"
    assert written(hpcnav_home) == []


def test_every_answer_tells_the_agent_whose_answers_these_are() -> None:
    """Setup runs before any agent file is in place, so its output says it (a Codex thread
    answered every question itself from a config it found, 2026-11-02)."""
    _, out = run()
    assert "Ask the researcher" in out["data"]["for_agent"]
    assert "Don't answer it yourself" in out["data"]["for_agent"]
    text = CliRunner().invoke(main, ["setup"]).output
    assert "For an AI agent: Ask the researcher" in text
    _, out = run("--institution", "usyd", "--no-access")
    assert "don't do it for them" in out["data"]["for_agent"]
    _, out = run(*ANSWERS, "--app", "none")
    assert out["data"]["for_agent"].startswith("Tell the researcher")
    _, out = run(*ANSWERS, "--app", "none", "--run")
    assert "signing in" in out["data"]["for_agent"]
    assert "never answer a question yourself" in CliRunner().invoke(main, ["setup", "-h"]).output


def test_one_facility_is_chosen_for_them_then_access_is_asked() -> None:
    code, out = run("--institution", "usyd")
    data = out["data"]
    assert code == 0 and data["answers"]["site"] == "apollo"
    assert data["question"]["id"] == "access" and "DashR" in data["question"]["help"]


def test_without_access_it_gives_the_route_in_and_stops(hpcnav_home: Path) -> None:
    code, out = run("--institution", "usyd", "--no-access")
    assert code == 0 and out["data"]["question"] is None and not out["data"]["done"]
    assert "DashR" in out["data"]["stopped"] and "--has-access" in out["data"]["stopped"]
    assert written(hpcnav_home) == []


def test_then_the_site_s_own_questions_with_defaults_from_earlier_answers() -> None:
    _, out = run("--institution", "usyd", "--has-access")
    assert out["data"]["question"]["id"] == "project"
    _, out = run("--institution", "usyd", "--has-access", "--answer", "project=my-proj")
    q = out["data"]["question"]
    # new projects' claims are exa-pvc-PROJECT, older ones pvc-PROJECT (guide, 2026-11-19): asked
    assert q["id"] == "claim" and "exa-pvc-PROJECT" in q["help"]
    _, out = run(*ANSWERS[:7])
    q = out["data"]["question"]
    assert q["id"] == "workdir" and q["answer_with"] == "--answer workdir=VALUE"
    assert out["data"]["next"].endswith("--answer claim=pvc-my-proj --answer workdir=VALUE")


def test_then_the_app_unless_the_app_says_so_itself() -> None:
    _, out = run(*ANSWERS)
    assert out["data"]["question"]["id"] == "app"
    assert [c["value"] for c in out["data"]["question"]["choices"]] == ["claude", "codex", "none"]


def test_not_listed_offers_the_clusters_directly() -> None:
    _, out = run("--institution", "none")
    q = out["data"]["question"]
    assert q["id"] == "site" and {"value": "apollo"}.items() <= q["choices"][0].items()
    assert q["choices"][0]["label"] == "Apollo, University of Sydney"


def test_an_institution_with_nothing_to_set_up_says_so() -> None:
    local_dir().mkdir(parents=True)
    (local_dir() / "example.md").write_text(
        "---\ninstitution: example\nname: Example University\nupdated: 2026-10-01\n"
        "facilities:\n  - id: hpc\n    name: Example HPC\n    about: A cluster.\n"
        '    source: {tag: docs, url: "https://example.edu"}\n---\n'
    )
    code, out = run("--institution", "example")
    assert code == 0 and "Example HPC" in out["data"]["stopped"]
    assert "--institution none" in out["data"]["stopped"]


@pytest.mark.parametrize(
    ("args", "words"),
    [
        (["--institution", "nowhere"], "no institution page called 'nowhere'"),
        (["--institution", "none", "--site", "nowhere"], "no site called 'nowhere'"),
        ([*ANSWERS[:3], "--answer", "project=Not A Name"], "doesn't look right for project"),
        ([*ANSWERS[:3], "--answer", "colour=blue"], "asks no question called colour"),
        ([*ANSWERS[:3], "--answer", "project"], "--answer takes ID=VALUE"),
    ],
)
def test_wrong_answers_are_refused(args: list[str], words: str) -> None:
    code, out = run(*args)
    assert code == 2 and words in out["errors"][0]


# doing it


def test_without_run_it_only_says_what_it_would_do(hpcnav_home: Path) -> None:
    code, out = run(*ANSWERS, "--app", "claude")
    data = out["data"]
    assert code == 0 and not data["done"] and data["next"].endswith("--app claude --run")
    assert data["defaults_used"] == ["mount"]
    assert data["fields"] == {
        "scheduler.projects": ["my-proj"],
        "storage.claim": "pvc-my-proj",
        "storage.mount": "/scratch/my-proj",
        "storage.workdir": "/scratch/my-proj/me",
    }
    actions = [f["action"] for f in data["files"]]
    assert set(actions) == {"create"} and len(actions) > 3  # config, skill, settings, how-to pages
    assert written(hpcnav_home) == []


def test_run_for_claude_writes_the_config_skill_and_rules(hpcnav_home: Path) -> None:
    settings = claude_home() / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"model": "x", "permissions": {"allow": ["Bash(ls *)"]}}))
    code, out = run(*ANSWERS, "--app", "claude", "--run")
    assert code == 0 and out["data"]["done"]

    path = user_sites_dir() / "apollo.yaml"
    config, _ = load_site_config(path)
    assert config.scheduler.projects == ["my-proj"]
    assert config.storage.workdir == "/scratch/my-proj/me"
    assert "# your own folder under it" in path.read_text()  # the template's comments stay
    assert domains.setting("institution") == "usyd"

    skill = claude_home() / "skills" / "hpcnav-apollo" / "SKILL.md"
    assert skill.read_text().startswith("---\nname: hpcnav-apollo\n")
    merged = json.loads(settings.read_text())
    assert merged["model"] == "x" and merged["permissions"]["allow"][0] == "Bash(ls *)"
    assert "Bash(hpcnav setup *)" in merged["permissions"]["ask"]
    assert "Bash(runai submit *)" in merged["permissions"]["deny"]
    backup = settings.with_name("settings.json.before-hpcnav")
    assert json.loads(backup.read_text())["permissions"]["allow"] == ["Bash(ls *)"]

    with Store() as store:
        [action] = store.events(kind="agent.action")
    assert action.payload["command"] == "hpcnav setup" and "--run" in action.payload["args"]

    # the same again: the institution and access are remembered, and nothing changes
    code, out = run("--app", "claude", "--run")
    assert code == 0 and {f["action"] for f in out["data"]["files"]} == {"unchanged"}


def test_run_for_codex_keeps_the_rest_of_agents_md(hpcnav_home: Path) -> None:
    agents_md = codex_home() / "AGENTS.md"
    agents_md.parent.mkdir(parents=True)
    agents_md.write_text("# My notes\nBe brief.\n")
    for _ in range(2):
        code, _ = run(*ANSWERS, "--app", "codex", "--run")
        assert code == 0
    text = agents_md.read_text()
    assert text.startswith("# My notes\nBe brief.\n\n<!-- hpcnav:begin apollo -->\n")
    assert text.count("<!-- hpcnav:begin apollo -->") == 1 and "hpcnav setup" in text
    assert (codex_home() / "rules" / "hpcnav.rules").read_text().startswith("# HPC Navigator")


def test_an_agents_md_copied_from_agent_files_is_replaced_not_repeated(
    hpcnav_home: Path,
) -> None:
    agents_md = codex_home() / "AGENTS.md"
    agents_md.parent.mkdir(parents=True)
    old = "<!-- Generated by `hpcnav agent-files --site apollo`: edit the site pack. -->\n\nold\n"
    agents_md.write_text(old)
    code, _ = run(*ANSWERS, "--app", "codex", "--run")
    text = agents_md.read_text()
    assert code == 0 and text.startswith("<!-- hpcnav:begin apollo -->\n") and "\nold\n" not in text
    assert agents_md.with_name("AGENTS.md.before-hpcnav").read_text() == old


def test_files_that_aren_t_ours_are_left_alone(hpcnav_home: Path) -> None:
    rules = codex_home() / "rules" / "hpcnav.rules"
    rules.parent.mkdir(parents=True)
    rules.write_text("# someone else's\n")
    code, out = run(*ANSWERS, "--app", "codex", "--run")
    assert code == 1 and any("isn't ours" in w for w in out["warnings"])
    assert rules.read_text() == "# someone else's\n"

    settings = claude_home() / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text("{not json")
    code, out = run(*ANSWERS, "--app", "claude", "--run")
    assert code == 1 and any("can't read it" in w for w in out["warnings"])
    assert settings.read_text() == "{not json"


def test_an_existing_config_keeps_its_values(hpcnav_home: Path) -> None:
    run(*ANSWERS, "--app", "none", "--run")
    path = user_sites_dir() / "apollo.yaml"
    path.write_text(path.read_text().replace("[my-proj]", "[my-proj, other-proj]"))
    code, out = run("--app", "none", "--run")
    assert code == 0 and out["data"]["fields"]["scheduler.projects"] == ["my-proj", "other-proj"]
    assert out["data"]["files"][0]["action"] == "unchanged"
    # an answer given again changes just that field, and keeps the old file beside it
    code, out = run("--app", "none", "--answer", "workdir=/scratch/my-proj/elsewhere", "--run")
    assert code == 0 and out["data"]["files"][0]["note"] == "storage.workdir"
    assert load_site_config(path)[0].storage.workdir == "/scratch/my-proj/elsewhere"
    assert "/scratch/my-proj/me" in path.with_name("apollo.yaml.bak").read_text()


def test_doctor_s_problems_come_back_as_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    problem = {"title": "Signed in", "status": "fail", "message": "expired", "fix": "sign in"}
    monkeypatch.setattr(
        setup_cli, "_doctor", lambda site: {"stored": True, "worst": "fail", "problems": [problem]}
    )
    code, out = run(*ANSWERS, "--app", "none", "--run")
    assert code == 1 and out["warnings"] == ["doctor: Signed in: expired (fix: sign in)"]


def test_a_busy_store_doesn_t_undo_a_finished_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen 2026-11-02: a dashboard left running held the store's lock, and setup ended in a
    traceback after writing everything."""
    monkeypatch.setattr(
        setup_cli, "_doctor", lambda site: {"stored": False, "worst": "pass", "problems": []}
    )
    code, out = run(*ANSWERS, "--app", "none", "--run")
    assert code == 1 and out["data"]["done"]
    assert out["warnings"] == [setup_cli.BUSY]


def test_doctor_s_results_wait_for_a_locked_store_then_carry_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hpcnav import doctor
    from hpcnav.doctor import Check, Report, SiteReport

    run(*ANSWERS, "--app", "none", "--run")
    report = Report([SiteReport("apollo", "Apollo", "draft", [Check("x", "X", "pass", "fine")])])
    monkeypatch.setattr(doctor, "run_configured", lambda *a, **k: report)
    with Store() as holder:
        holder.db.execute("BEGIN IMMEDIATE")
        result = _real_doctor("apollo")
        holder.db.execute("ROLLBACK")
    assert result == {"stored": False, "worst": "pass", "problems": []}


# the pieces


def test_a_setup_question_may_fill_only_the_researcher_s_own_fields(tmp_path: Path) -> None:
    (tmp_path / "setup.yaml").write_text(
        "- {id: limit, field: approvals.max_gpus, ask: 'How many?', default: '8',\n"
        "   source: {tag: inferred}}\n"
    )
    with pytest.raises(PackError, match=r"setup may not fill 'approvals\.max_gpus'"):
        load_pack(tmp_path)


def test_every_site_s_setup_questions_load() -> None:
    for folder in sorted((REPO / "sites").iterdir()):
        if (folder / "pack").is_dir():
            load_pack(folder / "pack")


def test_a_field_is_set_on_its_own_line_or_not_at_all() -> None:
    text = "a:\n  b: null    # note\n  c:\n    - 1\n"
    edited = _set_line(text, ["a", "b"], ["x"])
    assert edited == "a:\n  b: [x]    # note\n  c:\n    - 1\n"
    assert _set_line(text, ["a", "d"], "x") is None
    assert not _holds(_set_line(text, ["a", "c"], [2]) or "", {"a.c": [2]})  # a block below
