"""Local plugins (WP2.7, part 3): off until approved, read from their source before anything
runs, loaded only while unchanged, handed read-only copies, and refused when they reach for
HPC Navigator's insides, a shell, a delete or an action."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from hpcnav import actions, localplugins
from hpcnav.actions import ActionRefused
from hpcnav.actions import plugins as plugin_actions
from hpcnav.cli import cli
from hpcnav.doctor import checks as doctor_checks
from hpcnav.store import Store

from tests.test_adapt_additions import apollo, ctx, yes

__all__ = ["apollo"]  # a fixture, used by name below

BUSIEST = '''\
"""Busiest jobs, by GPU-hours."""
import json
import os
plugin_api = 1

def busiest(ctx, args):
    jobs = sorted(ctx.jobs(everything=True), key=lambda j: j["gpu_hours"] or 0)
    n = int(args[0]) if args else 3
    return {"site": ctx.site["name"], "busiest": [j["name"] for j in jobs[-n:]]}

def register(r):
    r.read_command("busiest", busiest, "The jobs with the most GPU-hours")
    r.extension_key(
        family="runai",
        key="priority_class",
        about="Run:ai priority class",
        value_schema={"type": "string", "enum": ["low", "high"]},
        flag=["--priority", "{value}"],
        example="low",
    )
'''


def write(name: str, text: str) -> Path:
    path = localplugins.plugin_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text))
    return path


def enable(store: Store, name: str) -> Any:
    rid = plugin_actions.enable(ctx(store), name, "the researcher asked").request_id or 0
    return actions.approve(ctx(store), rid, gpus=0, gpu_hours=0, confirm=yes)


def local(*args: str) -> Any:
    result = CliRunner().invoke(cli, ["local", *args, "--site", "apollo", "--json"])
    return result.exit_code, json.loads(result.output)


def test_a_plugin_is_read_not_run_before_approval(apollo: Path) -> None:
    write("busiest_jobs", BUSIEST + '\nraise SystemExit("ran too early")\n')
    found = localplugins.inspect("busiest_jobs")
    assert found.about == "Busiest jobs, by GPU-hours."
    assert found.commands == [{"name": "busiest", "help": "The jobs with the most GPU-hours"}]
    assert found.extension_keys[0]["flag"] == ["--priority", "{value}"]
    assert not found.problems


def test_a_plugin_runs_only_once_approved_and_only_unchanged(apollo: Path) -> None:
    path = write("busiest_jobs", BUSIEST)
    code, out = local("busiest")
    assert code == 2 and "no enabled plugin has a command 'busiest'" in out["errors"][0]
    with Store() as store:
        waiting = plugin_actions.enable(ctx(store), "busiest_jobs", "show the busiest jobs")
        assert waiting.waiting and "code that runs as you" in waiting.summary
        assert "read-only commands hpcnav local busiest" in waiting.summary
        assert "job settings priority_class (--priority {value})" in waiting.summary
        assert localplugins.enabled() == []  # nothing before the yes
        done = actions.approve(
            ctx(store), waiting.request_id or 0, gpus=0, gpu_hours=0, confirm=yes
        )
        assert "is enabled" in done.summary
    code, out = local("busiest", "2")
    assert code == 0, out
    result = out["data"][0]["result"]
    assert result["site"] == "apollo" and len(result["busiest"]) == 2
    # its job setting reaches the adapter as data
    with Store() as store:
        assert "priority_class" in ctx(store).adapter.added_keys  # type: ignore[attr-defined]
    # a changed file isn't loaded until approved again
    path.write_text(path.read_text() + "\n# changed\n")
    code, out = local("busiest")
    assert code == 2 and "changed since it was approved" in out["errors"][0]
    with Store() as store:
        assert "priority_class" not in ctx(store).adapter.added_keys  # type: ignore[attr-defined]
    assert [c.status for c in doctor_checks.local_plugins()] == ["warn"]


def test_a_file_changed_between_request_and_approval_is_not_enabled(
    apollo: Path,
) -> None:
    path = write("busiest_jobs", BUSIEST)
    with Store() as store:
        rid = plugin_actions.enable(ctx(store), "busiest_jobs", "x").request_id or 0
        path.write_text(path.read_text().replace("jobs[-n:]", "jobs"))
        with pytest.raises(ActionRefused, match="changed after the request"):
            actions.approve(ctx(store), rid, gpus=0, gpu_hours=0, confirm=yes)
    assert localplugins.enabled() == []


def test_disable_needs_no_approval_and_keeps_the_file(apollo: Path) -> None:
    path = write("busiest_jobs", BUSIEST)
    with Store() as store:
        enable(store, "busiest_jobs")
        out = plugin_actions.disable(ctx(store), "busiest_jobs", "not needed")
    assert "disabled" in out.summary and path.is_file() and localplugins.enabled() == []
    assert local("busiest")[0] == 2


@pytest.mark.parametrize(
    ("source", "problem"),
    [
        ("from hpcnav import actions\n", "imports hpcnav; plugins use only hpcnav.plugin_api"),
        ("import hpcnav.store\n", "imports hpcnav.store"),
        ("import subprocess\n", "imports subprocess"),
        ("import shutil\n", "imports shutil"),
        ("import os\nos.system('runai training delete x')\n", "uses .system"),
        ("import os\nos.remove('/tmp/x')\n", "uses .remove"),
        ("from pathlib import Path\nPath('x').unlink()\n", "uses .unlink"),
        ("from pathlib import Path\nPath('x').write_text('y')\n", "uses .write_text"),
        ("open('x', 'w')\n", "open() for writing"),
        ("eval('1')\n", "calls eval()"),
        ("__import__('subprocess')\n", "calls __import__()"),
        ("import sys\nsys.modules['hpcnav.actions'] = None\n", "uses .modules"),
    ],
)
def test_reaching_for_insides_shells_or_deletes_is_refused(
    apollo: Path,
    source: str,
    problem: str,
) -> None:
    write("bad", source + BUSIEST)
    found = localplugins.inspect("bad")
    assert any(problem in p for p in found.problems), found.problems
    with Store() as store, pytest.raises(ActionRefused, match="can't be enabled"):
        plugin_actions.enable(ctx(store), "bad", "x")


def test_everyday_python_is_fine(apollo: Path) -> None:
    write(
        "tidy",
        '''\
        """Tidy names."""
        import re
        plugin_api = 1
        def tidy(ctx, args):
            names = [j["name"].replace("-", " ") for j in ctx.jobs()]
            names.sort()
            if names:
                names.remove(names[0])
            with open("/etc/hostname") as fh:
                fh.read()
            return {"names": names}
        def register(r):
            r.read_command("tidy_names", tidy)
        ''',
    )
    assert localplugins.inspect("tidy").problems == []


@pytest.mark.parametrize(
    ("register", "problem"),
    [
        ('r.read_command("submit_all", f)', "named like an action"),
        ('r.read_command("purge_old", f)', "named like an action"),
        ('r.read_command("jobs", f)', "already an hpcnav command"),
        ("r.read_command(NAME, f)", "must be written as a literal"),
        (
            'r.extension_key(family="runai", key="k", about="a", value_schema={"type": "string"}, '
            'flag=["--gpu-memory", "{value}"], example="1")',
            "the flag holds gpu",
        ),
        (
            'r.extension_key(family="slurm", key="k", about="a", value_schema={"type": "string"}, '
            'flag=["--x", "{value}"], example="1")',
            "not this site's scheduler",
        ),
    ],
)
def test_what_a_plugin_may_add(apollo: Path, register: str, problem: str) -> None:
    write(
        "adds",
        f'"""x"""\nplugin_api = 1\nNAME = "x"\ndef f(ctx, a):\n    return {{}}\n'
        f"def register(r):\n    {register}\n",
    )
    taken = {c for c in cli.commands}
    with Store() as store, pytest.raises(ActionRefused) as refused:
        plugin_actions.enable(ctx(store), "adds", "x", taken=taken)
    assert problem in str(refused.value)


def test_a_command_gets_copies_not_the_adapter(apollo: Path) -> None:
    write(
        "peek",
        '''\
        """Peek."""
        plugin_api = 1
        def peek(ctx, args):
            ctx.jobs()[0]["name"] = "changed"
            return {"attrs": sorted(a for a in dir(ctx) if not a.startswith("__")),
                    "first": ctx.jobs()[0]["name"]}
        def register(r):
            r.read_command("peek", peek)
        ''',
    )
    with Store() as store:
        enable(store, "peek")
    code, out = local("peek")
    result = out["data"][0]["result"]
    assert code == 0 and result["first"] != "changed"
    assert [a for a in result["attrs"] if not a.startswith("_")] == ["job", "jobs", "logs", "site"]


def test_list_shows_plugins_without_running_them(apollo: Path) -> None:
    write("busiest_jobs", BUSIEST + '\nraise SystemExit("ran")\n')
    result = CliRunner().invoke(cli, ["plugins", "list", "--json"])
    [row] = json.loads(result.output)["data"]
    assert row["name"] == "busiest_jobs" and row["enabled"] is False
    assert row["commands"] == ["busiest"] and row["problems"] == []
