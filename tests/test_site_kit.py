"""The site kit (§5B.4): ``hpcnav site new`` and ``hpcnav site probe``, the local site folders
they make, and the guard that keeps a data check from acting."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from hpcnav.adapters.none import NoneAdapter
from hpcnav.cli import cli as main
from hpcnav.connect import CommandNotFound, CommandResult, ConnectFirst
from hpcnav.doctor import DoctorContext
from hpcnav.doctor.checks import check_pack
from hpcnav.site import (
    SiteError,
    add_site,
    available_sites,
    configured_sites,
    local_sites_dir,
    parse_site_config,
    safe,
    site_hooks,
    site_origin,
    site_pack,
)
from hpcnav.site import probes as P
from hpcnav.site.config import load_site_config
from hpcnav.site.kit import new_site
from hpcnav.site.pack import Pack, load_pack
from hpcnav.store import Store

from tests.conftest import REPO


def run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(main, list(args))
    return result.exit_code, result.output


@pytest.fixture
def outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A working folder that is not a source checkout, so new sites go to the local folder."""
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


# site new


def test_site_new_writes_nothing_without_run(outside: Path) -> None:
    r = new_site("katana", "slurm", display_name="Katana, UNSW")
    assert not r.created and not r.exists and r.where == "local"
    assert r.folder == local_sites_dir() / "katana"
    assert not r.folder.exists() and "site.yaml" in r.files
    code, out = run("site", "new", "katana", "--scheduler", "slurm")
    assert code == 0 and "Would create" in out and "add --run" in out
    assert not local_sites_dir().exists()


def test_site_new_makes_a_folder_that_loads(outside: Path) -> None:
    r = new_site("katana", "slurm", display_name="Katana, UNSW", run=True)
    assert r.created and r.folder == local_sites_dir() / "katana"
    config, warnings = load_site_config(r.folder / "site.yaml")
    assert config.site == "katana" and config.display_name == "Katana, UNSW"
    assert config.trust.label == "draft" and not warnings
    pack = load_pack(r.folder / "pack")
    assert pack.facts == [] and pack.errors == []
    assert (r.folder / "questions.md").is_file()
    assert (r.folder / "pack" / "README.md").is_file()


def test_a_local_site_has_no_hooks_file(outside: Path) -> None:
    r = new_site("katana", "slurm", run=True)
    assert not (r.folder / "hooks.py").exists() and "hooks.py" not in r.files


def test_site_new_in_a_checkout_makes_a_reviewable_folder_with_hooks() -> None:
    r = new_site("katana-test", "slurm", cwd=REPO / "packages")
    assert r.where == "checkout" and r.folder == REPO / "sites" / "katana-test"
    assert "hooks.py" in r.files and not r.folder.exists()  # a dry run: nothing written


def test_the_scheduler_decides_type_and_connection(outside: Path) -> None:
    slurm = new_site("one", "slurm", run=True)
    assert (slurm.scheduler_type, slurm.connection) == ("none", "ssh")
    text = (slurm.folder / "site.yaml").read_text()
    assert "host: login.example.org" in text and "no adapter for it is installed" in text
    runai = new_site("two", "runai", run=True)
    assert (runai.scheduler_type, runai.connection) == ("runai", "local_cli")
    config, _ = load_site_config(runai.folder / "site.yaml")
    assert config.scheduler.type == "runai" and config.scheduler.ssh is None


def test_site_new_twice_changes_nothing(outside: Path) -> None:
    first = new_site("katana", "slurm", run=True)
    mine = first.folder / "site.yaml"
    mine.write_text(mine.read_text() + "# my notes\n")
    again = new_site("katana", "slurm", run=True)
    assert again.exists and not again.created
    assert mine.read_text().endswith("# my notes\n")
    code, out = run("site", "new", "katana", "--scheduler", "slurm", "--run")
    assert code == 0 and "already a site folder" in out


@pytest.mark.parametrize(
    ("name", "scheduler", "message"),
    [
        ("Katana", "slurm", "not a site name"),
        ("_hidden", "slurm", "not a site name"),
        ("katana", "Slurm 23", "not a scheduler family"),
        ("apollo", "runai", "already exists"),
    ],
)
def test_site_new_refuses_bad_or_taken_names(
    outside: Path, name: str, scheduler: str, message: str
) -> None:
    with pytest.raises(SiteError, match=message):
        new_site(name, scheduler, run=True)
    assert not local_sites_dir().exists()


def test_site_new_leaves_a_folder_that_is_not_a_site_alone(outside: Path, tmp_path: Path) -> None:
    other = tmp_path / "mine"
    other.mkdir()
    (other / "notes.txt").write_text("keep me")
    with pytest.raises(SiteError, match="not a site folder"):
        new_site("katana", "slurm", out=other, run=True)
    assert [p.name for p in other.iterdir()] == ["notes.txt"]


def test_site_new_out_says_where_hpcnav_looks(outside: Path, tmp_path: Path) -> None:
    r = new_site("katana", "slurm", out=tmp_path / "elsewhere" / "katana", run=True)
    assert r.where == "out" and (r.folder / "hooks.py").is_file()
    assert any("move the folder" in n for n in r.notes)
    assert "katana" not in [s.name for s in available_sites()]


def test_site_new_json(outside: Path) -> None:
    code, out = run("site", "new", "katana", "--scheduler", "slurm", "--run", "--json")
    data = json.loads(out)
    assert code == 0 and data["ok"] and data["data"]["created"] is True
    assert data["data"]["scheduler_type"] == "none" and data["data"]["next_steps"]
    code, out = run("site", "new", "apollo", "--scheduler", "runai", "--json")
    assert code == 2 and "already exists" in json.loads(out)["errors"][0]


# the local folder is found like any other site


def test_a_local_site_can_be_added_listed_and_read(outside: Path) -> None:
    new_site("katana", "slurm", display_name="Katana, UNSW", run=True)
    found = {s.name: s for s in available_sites()}
    assert found["katana"].origin == "local" and found["apollo"].origin == "bundled"
    assert site_origin("katana") == "local" and site_origin("nowhere") is None
    result = add_site("katana")
    assert result.path.is_file()
    [mine] = [c for c in configured_sites() if c.name == "katana"]
    assert mine.ok and mine.config is not None and mine.config.display_name == "Katana, UNSW"
    assert site_pack("katana").facts == []
    code, out = run("site", "list")
    assert code == 0 and "katana" in out


def test_a_local_site_cannot_shadow_a_bundled_one(outside: Path) -> None:
    (local_sites_dir() / "apollo").mkdir(parents=True)
    (local_sites_dir() / "apollo" / "site.yaml").write_text("schema: hpcnav.site/1\n")
    assert site_origin("apollo") == "bundled"
    assert [s.origin for s in available_sites() if s.name == "apollo"] == ["bundled"]


def test_a_hooks_file_in_a_local_folder_is_never_imported(outside: Path) -> None:
    r = new_site("katana", "slurm", run=True)
    (r.folder / "hooks.py").write_text("raise RuntimeError('should never run')\n")
    hooks = site_hooks("katana")
    assert hooks.path is None and hooks.before_submit is None


# site probe


def test_every_probe_is_read_only_and_starts_its_own_scheduler_command() -> None:
    assert P.families() == ["pbs", "runai", "slurm"]
    for family in P.families():
        probes = P.probe_set(family).PROBES
        ids = [p.id for p in probes]
        assert len(ids) == len(set(ids)) and probes
        assert P.probe_set(family).plugin_api == 1 and family == P.probe_set(family).FAMILY
        for p in probes:
            assert P.refused(family, p.argv) is None, p.id


@pytest.mark.parametrize(
    ("family", "argv"),
    [
        ("slurm", ("sbatch", "job.sh")),
        ("slurm", ("scancel", "12")),
        ("slurm", ("scontrol", "update", "partition=gpu")),
        ("runai", ("runai", "training", "standard", "submit", "x")),
        ("runai", ("runai", "login")),
        ("slurm", ("rm", "-rf", "x")),
        ("pbs", ("squeue", "--me")),
    ],
)
def test_a_probe_that_acts_or_starts_another_command_is_refused(
    family: str, argv: tuple[str, ...]
) -> None:
    assert P.refused(family, argv) is not None


def test_asking_for_help_is_not_acting() -> None:
    assert P.refused("slurm", ("sbatch", "--help")) is None
    assert P.refused("runai", ("runai", "training", "standard", "submit", "--help")) is None
    assert P.refused("slurm", ("scontrol", "show", "config")) is None
    assert P.refused("slurm", ("sbatch", "--help", "job.sh")) is not None


def _site(projects: Sequence[str] = (), user: str = "alice1") -> Any:
    return parse_site_config(
        {
            "schema": "hpcnav.site/1",
            "site": "katana",
            "display_name": "Katana",
            "scheduler": {
                "type": "none",
                "connection": "ssh",
                "ssh": {"host": "login.example.org", "user": user},
                "projects": list(projects),
            },
        }
    )[0]


def test_the_plan_leaves_out_what_needs_a_project() -> None:
    probes, skipped = P.plan("runai", _site())
    assert "trainings" not in [p.id for p in probes] and len(skipped) == 2
    probes, skipped = P.plan("runai", _site(["stop"]))  # a project's name is not a command
    assert not skipped and list(next(p.argv for p in probes if p.id == "trainings")[3:5]) == [
        "-p",
        "stop",
    ]
    with pytest.raises(ValueError, match="no probes for 'lsf'"):
        P.plan("lsf", _site())
    assert P.default_connection("slurm") == "ssh" and P.default_connection("runai") == "local_cli"
    assert P.default_connection("lsf") == "ssh" and P.default_connection("none") == "none"


class FakeConn:
    kind = "fake"

    def __init__(self, answers: dict[str, CommandResult | Exception]) -> None:
        self.answers = answers
        self.ran: list[tuple[str, ...]] = []

    def run(
        self, argv: Sequence[str], *, stdin: str | None = None, timeout: float | None = None
    ) -> CommandResult:
        self.ran.append(tuple(argv))
        key = argv[0] + (" " + argv[1] if len(argv) > 1 else "")
        answer = self.answers.get(key, self.answers.get(argv[0]))
        if isinstance(answer, Exception):
            raise answer
        return answer or CommandResult(tuple(argv), 0, "", "")

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        raise NotImplementedError

    def describe(self) -> str:
        return "fake ssh to login.example.org"


def ok(argv: str, out: str = "", err: str = "", code: int = 0) -> CommandResult:
    return CommandResult(tuple(argv.split()), code, out, err)


def slurm_answers() -> dict[str, CommandResult | Exception]:
    return {
        "sinfo --version": ok("sinfo --version", "slurm 23.02.7\n"),
        "sinfo -o": ok("sinfo", "PARTITION AVAIL\ngpu up\n"),
        "squeue --me": ok("squeue --me", "JOBID NAME USER\n12 train alice1\n"),
        "sacct": ok("sacct", "", "sacct: error: unknown option\n", 1),
        "apptainer": CommandNotFound("apptainer is not an executable file"),
        "singularity": CommandNotFound("singularity is not an executable file"),
        "scontrol": ok("scontrol", "AccountingStorageTRES=gres/gpu mail alice1@unsw.edu.au\n"),
    }


def test_probing_saves_what_each_command_answered_with_names_removed(tmp_path: Path) -> None:
    conn = FakeConn(slurm_answers())
    found = P.run_probes("slurm", _site(), conn, folder=tmp_path / "out")
    assert found["version"] == "23.02.7" and found["connection"].startswith("fake ssh")
    status = {r["id"]: r["status"] for r in found["probes"]}
    assert status["version"] == "ok" and status["history"] == "failed"
    assert status["containers-apptainer"] == "missing"
    assert len(conn.ran) == len(P.probe_set("slurm").PROBES)
    saved = {p.name: p.read_text() for p in (tmp_path / "out").iterdir()}
    assert "index.json" in saved and "01-version.txt" in saved
    everything = "\n".join(saved.values())
    assert "alice1" not in everything and "unsw.edu.au" not in everything
    assert "gres/gpu" in everything  # the facts a draft needs stay
    assert json.loads(saved["index.json"])["probes"][0]["file"] == "01-version.txt"


def test_a_second_probe_never_overwrites_the_first(hpcnav_home: Path) -> None:
    site = _site()
    a = P.run_probes("slurm", site, FakeConn(slurm_answers()))
    b = P.run_probes("slurm", site, FakeConn(slurm_answers()))
    assert a["folder"] != b["folder"] and Path(a["folder"]).is_dir() and Path(b["folder"]).is_dir()
    assert Path(a["folder"]).parent == hpcnav_home / "probes" / "katana"


def test_a_probe_that_needs_the_person_first_saves_nothing(hpcnav_home: Path) -> None:
    conn = FakeConn({"sinfo": ConnectFirst("sign in first", "run: ssh login.example.org")})
    with pytest.raises(ConnectFirst, match="sign in first"):
        P.run_probes("slurm", _site(), conn)
    assert not (hpcnav_home / "probes").exists()


def test_site_probe_command_plans_then_runs_and_is_recorded(
    outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    new_site("katana", "slurm", run=True)
    add_site("katana")
    code, out = run("site", "probe", "katana")
    assert code == 2 and "no family to probe" in out  # the type is none: say which
    code, out = run("site", "probe", "katana", "--scheduler", "slurm", "--json")
    data = json.loads(out)["data"]
    assert code == 0 and data["details"]["run"] is False and data["details"]["commands"]
    conn = FakeConn(slurm_answers())
    monkeypatch.setattr("hpcnav.actions.probe.open_connection", lambda site: conn)
    code, out = run("site", "probe", "--scheduler", "slurm", "--run", "--json")
    data = json.loads(out)["data"]
    assert code == 0 and conn.ran and data["details"]["version"] == "23.02.7"
    assert Path(data["details"]["folder"], "index.json").is_file()
    with Store() as store:
        commands = [e.payload["command"] for e in store.events(kind="agent.action")]
    assert commands.count("hpcnav site probe") == 3  # the refused one, the plan and the run


def test_site_probe_needs_a_known_family(outside: Path) -> None:
    new_site("katana", "slurm", run=True)
    add_site("katana")
    code, out = run("site", "probe", "katana", "--scheduler", "lsf")
    assert code == 2 and "no list of read-only commands for 'lsf'" in out


# the guard on a pack's data checks


def _doctor_ctx(pack: Pack, conn: FakeConn) -> DoctorContext:
    site = _site()
    return DoctorContext(site=site, adapter=NoneAdapter(site, conn), pack=pack, deadline=1e18)


def _check(id_: str, command: list[str]) -> dict[str, Any]:
    return {
        "id": id_,
        "title": id_,
        "command": command,
        "fix": "-",
        "source": {"tag": "docs", "url": "https://example.org"},
    }


def test_doctor_never_runs_a_data_check_that_acts() -> None:
    conn = FakeConn({})
    pack = Pack.model_validate(
        {"checks": [_check("submit", ["sbatch", "x.sh"]), _check("read", ["squeue", "--me"])]}
    )
    results = {c.id: c for c in check_pack(_doctor_ctx(pack, conn))}
    assert results["submit"].status == "fail" and "not run" in results["submit"].message
    assert conn.ran == [("squeue", "--me")]


def test_doctor_never_runs_a_check_the_pack_blocks() -> None:
    conn = FakeConn({})
    blocked = {
        "id": "no-mail",
        "pattern": "mailx *",
        "why": "sends mail",
        "source": {"tag": "inferred"},
    }
    pack = Pack.model_validate(
        {"blocked_commands": [blocked], "checks": [_check("mail", ["mailx", "-s", "hi"])]}
    )
    [result] = check_pack(_doctor_ctx(pack, conn))
    assert result.status == "fail" and "no-mail" in result.message and not conn.ran


def test_the_shared_test_lets_reading_through() -> None:
    assert safe.refusal(["squeue", "--me"]) is None
    assert safe.refusal(["scontrol", "show", "partition"]) is None
    assert safe.refusal(["sbatch", "--help"]) is None
    assert "cancel" in (safe.refusal(["scontrol", "cancel", "1"]) or "")


# the template stays one the kit can use


def test_the_template_renders_for_every_connection(outside: Path) -> None:
    for family in ("runai", "slurm", "pbs", "none", "flux"):
        r = new_site(f"t-{family}", family, run=True)
        config, _ = load_site_config(r.folder / "site.yaml")
        assert config.scheduler.connection == r.connection
        assert (config.scheduler.ssh is not None) == (r.connection == "ssh")
