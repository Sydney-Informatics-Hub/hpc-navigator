"""The agent files come from one site pack and name only commands that exist (§9)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import click
import pytest
from hpcnav.agentfiles import ACT, READ, AgentFiles, build, command_table, write
from hpcnav.cli import cli
from hpcnav.site import load_site_config, site_pack

from tests.conftest import REPO


def apollo_files() -> AgentFiles:
    site, _ = load_site_config(REPO / "sites" / "apollo" / "site.yaml")
    return build(site, site_pack("apollo"), cli)


def existing() -> set[str]:
    return {name for name, _ in command_table(cli)}


def test_files_name_only_commands_that_exist() -> None:
    files = apollo_files()
    known = existing()
    for text in (files.skill, files.agents_md):
        for m in re.finditer(r"`(hpcnav [a-z-]+(?: [a-z-]+)?)", text):
            cmd = m.group(1)
            assert cmd in known or any(
                k.startswith(cmd + " ") or cmd.startswith(k) for k in known
            ), cmd


def test_read_and_act_lists_are_real_or_future_commands() -> None:
    groups = {name.removeprefix("hpcnav ") for name in existing()} | {
        name.removeprefix("hpcnav ").split()[0] for name in existing()
    }
    assert all(c in groups for c in READ), [c for c in READ if c not in groups]
    future = {"approve", "submit", "rerun", "stop", "suspend", "extend", "move", "new-job"}
    # an entry may name a command with an option that makes it act (doctor --storage)
    acts = [c.split(" --")[0] for c in ACT]
    assert all(c in groups or c in future for c in acts), [c for c in acts if c not in groups]
    assert "--storage" in {o for p in cli.commands["doctor"].params for o in p.opts}
    assert not set(READ) & set(ACT)


def test_one_source_two_files() -> None:
    files = apollo_files()
    body = files.skill.split("---\n", 2)[2]
    at = "~/.codex/hpcnav-apollo/"  # Codex's copies of the pages, named by path
    body = body.replace("`howto/", f"`{at}howto/").replace("in `scripts/`", f"in `{at}scripts/`")
    assert body.strip() in files.agents_md
    assert files.skill.startswith("---\nname: hpcnav-apollo\ndescription: ")
    assert len(files.agents_md.encode()) < 32 * 1024  # Codex reads at most 32 KiB of AGENTS.md


def test_settings_shapes() -> None:
    files = apollo_files()
    perms = files.claude_settings["permissions"]
    assert isinstance(perms, dict)
    assert "Bash(hpcnav approve *)" in perms["ask"] and "Bash(hpcnav jobs *)" in perms["allow"]
    assert "Bash(runai * submit *)" in perms["deny"]
    for line in files.codex_rules.splitlines():
        if line.startswith("prefix_rule("):
            m = re.match(
                r'prefix_rule\(pattern=(\[.*\]), decision="(allow|prompt|forbidden)"', line
            )
            assert m, line
            assert json.loads(m.group(1))
    assert 'prefix_rule(pattern=["hpcnav", "approve"], decision="prompt"' in files.codex_rules
    assert '["runai", "training", "standard", "submit"], decision="forbidden"' in files.codex_rules
    assert "\\u00" not in files.codex_rules


def test_the_agent_shows_the_dashboard_itself_without_asking() -> None:
    """The dashboard is how the researcher sees what happens and what the agent does, beside
    the agent's work (the user, 2026-10-29): the agent starts it and opens it in its own pane,
    unasked, so the researcher never has to open anything."""
    files = apollo_files()
    for text in (files.skill, files.agents_md):
        section = text.split("**The dashboard, beside your work.**", 1)[1].split(
            "- **Most commands**", 1
        )[0]
        assert (
            "without being asked" in section and "never leave them to start or open it" in section
        )
        assert "`hpcnav serve --no-open`, as a background process" in section
        assert "say in a few words first what you are starting" in " ".join(section.split())
        assert "browser pane" in section and "http://127.0.0.1:8765/" in section
        assert "`/jobs/SITE/JOB`" in section and "instead of polling" in section
        # a pane the Browser tool opens stays hidden until show_pane (found 2026-10-29)
        flat = " ".join(section.split())
        assert '`show_pane` with `pane: "preview"`' in flat and "stays hidden" in flat
        assert "ask first" not in section  # it used to say so
        assert "Leave its buttons to the researcher" in section  # Approve and Stop stay theirs
        assert "show the dashboard (below)" in text.split("**At the start of a session:**", 1)[1]
    # What the agent doesn't ask in the chat, the app's own permission prompt still covers:
    # `serve` starts check jobs on the cluster, so the recommended settings keep it on "ask".
    perms = files.claude_settings["permissions"]
    assert isinstance(perms, dict)
    assert "Bash(hpcnav serve *)" in perms["ask"] and "Bash(hpcnav serve *)" not in perms["allow"]
    assert 'prefix_rule(pattern=["hpcnav", "serve"], decision="prompt"' in files.codex_rules


def test_the_guide_s_claim_about_options_is_true() -> None:
    """Codex tried `hpcnav serve --site apollo --json` when the guide said every command takes
    both (2026-10-29): `serve` takes neither, and the guide now says so."""
    opts = {o for p in cli.commands["serve"].params for o in (*p.opts, *p.secondary_opts)}
    assert "--json" not in opts and "--site" not in opts
    for text in (apollo_files().skill, apollo_files().agents_md):
        assert "**Every command**" not in text
        assert "a few don't (`hpcnav serve` takes neither)" in text
    assert "--no-open" in opts
    rules = apollo_files().codex_rules.splitlines()
    [serve] = [r for r in rules if r.startswith('prefix_rule(pattern=["hpcnav", "serve"]')]
    assert "starts the dashboard" in serve and "free CPU-only check jobs" in serve
    [approve] = [r for r in rules if r.startswith('prefix_rule(pattern=["hpcnav", "approve"]')]
    assert "changes something: the researcher decides" in approve  # the others are unchanged


def test_committed_agent_settings_are_up_to_date(tmp_path: Path) -> None:
    """agent-settings/ in the repository is generated: regenerate it, don't edit it."""
    paths = write(apollo_files(), tmp_path)
    for p in paths:
        committed = REPO / "agent-settings" / p.relative_to(tmp_path)
        assert committed.exists() and committed.read_text() == p.read_text(), (
            f"{committed} is out of date: run "
            "hpcnav agent-files --site apollo --no-domains --out agent-settings"
        )


def test_help_lines_are_whole_sentences() -> None:
    for name, help_ in command_table(cli):
        assert help_ and not help_.endswith(("(e.g.", "e.g.", "...")), name
    assert isinstance(cli, click.Group)


def test_the_schedulers_read_commands_are_allowed_and_its_acting_ones_still_denied() -> None:
    """The guide lets the agent read the scheduler itself (E1, 2026-11-05): its read-only
    commands don't stop to ask; deny rules for the commands that act still win."""
    files = apollo_files()
    perms = files.claude_settings["permissions"]
    assert isinstance(perms, dict)
    assert "Bash(runai * describe *)" in perms["allow"] and "Bash(runai * logs *)" in perms["allow"]
    assert "Bash(runai * delete *)" in perms["deny"]
    assert not [r for r in perms["allow"] if "exec" in r or "submit" in r or "delete" in r]
    assert (
        'prefix_rule(pattern=["runai", "training", "standard", "describe"], decision="allow"'
        in (files.codex_rules)
    )
    assert "Scheduler commands you may run to read a fact yourself" in files.skill


def test_an_inferred_read_command_does_not_become_an_allow_rule() -> None:
    from hpcnav.agentfiles import reads
    from hpcnav.site.pack import Pack

    pack = Pack.model_validate(
        {
            "read_commands": [
                {"id": "a", "pattern": "x read *", "why": "w", "source": {"tag": "inferred"}},
                {
                    "id": "b",
                    "pattern": "x look *",
                    "why": "w",
                    "source": {"tag": "observed", "date": "2026-11-05"},
                },
            ]
        }
    )
    assert [r.pattern for r in reads(pack)] == ["x look *"]


def _page(folder: Path, pid: str, *, title: str = "A page", tag: str = "observed") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    source = "{tag: inferred}" if tag == "inferred" else "{tag: observed, date: 2026-11-06}"
    (folder / f"{pid}.md").write_text(
        f"---\nid: {pid}\ntitle: {title}\nwhen: a task needs it\nsource: {source}\n---\n"
        f"Use `hpcnav jobs` first.\n"
    )


def test_how_to_pages_are_listed_and_bundled_beside_the_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """General pages and scripts (agent-guide/), the site's (pack/howto/), bundled for both
    apps; the instructions list each with when to read it, by the path the app sees."""
    import hpcnav.agentfiles as af
    from hpcnav.site.pack import load_pack

    guide = tmp_path / "agent-guide"
    guide.mkdir()
    (guide / "generic.md").write_text((af._guide_dir() / "generic.md").read_text())
    _page(guide / "howto", "general-one")
    (guide / "scripts").mkdir()
    (guide / "scripts" / "measure.py").write_text("print(1)\n")
    _page(tmp_path / "pack" / "howto", "site-one")
    _page(tmp_path / "pack" / "howto", "maybe-later", tag="inferred")
    monkeypatch.setattr(af, "_guide_dir", lambda: guide)
    site, _ = load_site_config(REPO / "sites" / "apollo" / "site.yaml")
    files = build(site, load_pack(tmp_path / "pack"), cli)
    assert set(files.files) == {
        "howto/general-one.md",
        "howto/site-one.md",
        "scripts/measure.py",
    }
    assert "- `howto/site-one.md`: A page. When: a task needs it." in files.skill
    assert "- `~/.codex/hpcnav-apollo/howto/general-one.md`: " in files.agents_md
    assert "Not yet confirmed, so not bundled: maybe-later." in files.skill
    assert files.files["howto/site-one.md"].startswith("# A page\n\nRead when: a task needs it.")
    written = write(files, tmp_path / "out")
    assert tmp_path / "out/codex/hpcnav-apollo/scripts/measure.py" in written


def test_how_to_pages_install_beside_each_apps_instructions(tmp_path: Path) -> None:
    from hpcnav.agentfiles import install_claude, install_codex

    files = apollo_files()
    files = AgentFiles(
        files.skill_name,
        files.skill,
        files.agents_md + "\n- `~/.codex/hpcnav-apollo/howto/x.md`\n",
        files.claude_settings,
        files.codex_rules,
        {"howto/x.md": "# X\n"},
    )
    install_claude(files, tmp_path / "claude", dry=False)
    assert (tmp_path / "claude/skills/hpcnav-apollo/howto/x.md").read_text() == "# X\n"
    home = tmp_path / "codex"
    install_codex(files, "apollo", home, dry=False)
    assert (home / "hpcnav-apollo" / "howto" / "x.md").is_file()
    agents = (home / "AGENTS.md").read_text()
    assert f"`{home}/hpcnav-apollo/howto/x.md`" in agents and "~/.codex/hpcnav" not in agents


def test_every_how_to_page_names_only_commands_that_exist() -> None:
    files = apollo_files()
    known = existing()
    for name, text in files.files.items():
        if name.startswith("howto/"):
            for m in re.finditer(r"`(hpcnav [a-z-]+(?: [a-z-]+)?)", text):
                cmd = m.group(1)
                assert cmd in known or any(k.startswith(cmd + " ") for k in known), (name, cmd)


def test_codex_agents_md_stays_within_what_codex_reads() -> None:
    from hpcnav.agentfiles import CODEX_LIMIT

    assert len(apollo_files().agents_md.encode()) < CODEX_LIMIT
