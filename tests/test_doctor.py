from __future__ import annotations

import json
import shutil
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest
from click.testing import CliRunner
from hpcnav.adapters.runai import replay_stub
from hpcnav.cli import cli, main
from hpcnav.doctor import Check, DoctorContext, trust_label
from hpcnav.doctor.checks import check_pack
from hpcnav.envs import Environment, add_env
from hpcnav.events import new
from hpcnav.site import parse_site_config, user_sites_dir
from hpcnav.site.pack import Pack
from hpcnav.store import Store
from hpcnav.yamlio import dump_yaml, load_yaml

from tests.conftest import REPO

FIXTURES = REPO / "tests" / "fixtures" / "runai" / "2.25"


@pytest.fixture
def apollo(tmp_path: Path) -> Path:
    """Apollo's real site folder, with the Run:ai CLI answered from recorded 2.25 output."""
    bin_dir = tmp_path / "bin"
    replay_stub.install_shim(bin_dir, FIXTURES, tmp_path / "state")
    data = load_yaml((REPO / "sites" / "apollo" / "site.yaml").read_text())
    data["scheduler"]["cli_paths"] = [str(bin_dir)]
    data["scheduler"]["projects"] = ["test-proj"]
    user_sites_dir().mkdir(parents=True)
    path = user_sites_dir() / "apollo.yaml"
    path.write_text(dump_yaml(data))
    return path


def doctor(*args: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    result = CliRunner().invoke(cli, ["doctor", "--json", *args])
    return result.exit_code, json.loads(result.output)["data"]


def by_id(data: dict) -> dict[str, dict]:  # type: ignore[type-arg]
    return {c["id"]: c for c in data["sites"][0]["checks"]}


def test_all_pass_and_results_are_stored(apollo: Path) -> None:
    code, data = doctor()
    checks = by_id(data)
    assert code == 0, checks
    assert checks["access"]["message"] == "signed in as user@example.org; project test-proj visible"
    assert checks["storage"]["status"] == "pass" and checks["leftover-jobs"]["status"] == "pass"
    assert checks["trust"]["message"].startswith("draft")
    with Store() as s:
        assert {e.payload["check"] for e in s.events(kind="check.result")} >= {
            "access",
            "storage",
            "trust",
        }


def test_vpn_down_fails_once_with_the_fix_and_skips_the_rest(
    apollo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_RUNAI_FAIL", "dns")
    code, data = doctor()
    checks = by_id(data)
    assert code == 2
    assert checks["scheduler-version"]["status"] == "fail"
    assert "VPN" in checks["scheduler-version"]["fix"]
    assert "storage" not in checks and data["sites"][0]["skipped"]


def test_expired_sign_in(apollo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_RUNAI_FAIL", "auth")
    code, data = doctor()
    failed = [c for c in data["sites"][0]["checks"] if c["status"] == "fail"]
    assert code == 2 and "runai login" in failed[0]["fix"]


def test_missing_cli(apollo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = load_yaml(apollo.read_text())
    data["scheduler"]["cli_paths"] = []
    apollo.write_text(dump_yaml(data))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(apollo.parent))  # no ~/.runai/bin, no ~/.local/bin
    code, result = doctor()
    check = by_id(result)["scheduler-cli"]
    assert code == 2 and "cli_paths" in check["fix"]


def test_unknown_project(apollo: Path) -> None:
    data = load_yaml(apollo.read_text())
    data["scheduler"]["projects"] = ["not-mine"]
    apollo.write_text(dump_yaml(data))
    code, result = doctor()
    assert code == 2 and "not-mine is not among your projects" in by_id(result)["access"]["message"]


def test_newer_version_warns(apollo: Path, tmp_path: Path) -> None:
    newer = tmp_path / "newer"
    shutil.copytree(FIXTURES, newer)
    (newer / "version.txt").write_text("runai-cli/2.26.3 sdk/2.120.0\n")
    replay_stub.install_shim(
        Path(load_yaml(apollo.read_text())["scheduler"]["cli_paths"][0]), newer, tmp_path / "s2"
    )
    code, data = doctor()
    check = by_id(data)["scheduler-version"]
    assert code == 1 and check["status"] == "warn" and "using the 2.25 dialect" in check["message"]


def test_environments_never_checked_then_checked(apollo: Path) -> None:
    add_env("apollo", Environment("esm", "$WORKDIR/venvs/esm/bin/python"))
    code, data = doctor("--no-record")
    env = by_id(data)["env:esm"]
    assert code == 1 and env["status"] == "warn"
    assert (
        env["fix"] == "in a free CPU job, run: hpcnav-run -- '$WORKDIR/venvs/esm/bin/python' "
        "-m hpcnav_job.envcheck --name esm --driver 580.173.02"
    )
    with Store() as s:
        s.add(
            new(
                "check.result",
                site="apollo",
                source="hpcnav-job",
                subject={"type": "check", "name": "env:esm"},
                payload={
                    "check": "env:esm",
                    "status": "fail",
                    "message": "compat-library: fail",
                    "fix": "remove it from LD_LIBRARY_PATH",
                },
            )
        )
    code, data = doctor("--no-record")
    env = by_id(data)["env:esm"]
    assert code == 2 and env["status"] == "fail" and env["fix"] == "remove it from LD_LIBRARY_PATH"


def test_command_alias(
    apollo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["apollo", "doctor", "--json", "--no-record"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out)["data"]["sites"][0]["site"] == "apollo"
    # a command without --site runs as it is under the alias
    monkeypatch.setattr(sys, "argv", ["apollo", "site", "list", "--json"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out)["data"]["configured"][0]["site"] == "apollo"


def test_no_site_configured() -> None:
    result = CliRunner().invoke(cli, ["doctor"])
    assert result.exit_code == 2 and "fix: hpcnav setup" in result.output


def test_trust_label_stale() -> None:
    base = {
        "schema": "hpcnav.site/1",
        "site": "x",
        "display_name": "X",
        "scheduler": {"type": "none", "connection": "none"},
    }
    v = {
        "label": "verified",
        "verified": {"date": "2026-09-01", "by": "a person", "platform": "Run:ai 2.25"},
    }
    site = parse_site_config(base | {"trust": v})[0]
    assert trust_label(site, "2.25.28", date(2026, 10, 20))[0] == "verified"
    assert trust_label(site, "2.26.1", date(2026, 10, 20))[0] == "stale"
    assert trust_label(site, "2.25.28", date(2027, 6, 1))[0] == "stale"
    assert trust_label(parse_site_config(base)[0], None)[0] == "draft"


def test_pack_checks_written_as_data(tmp_path: Path) -> None:
    from hpcnav.adapters.none import NoneAdapter
    from hpcnav.connect import LocalCli

    site = parse_site_config(
        {
            "schema": "hpcnav.site/1",
            "site": "x",
            "display_name": "X",
            "scheduler": {"type": "none", "connection": "local_cli", "projects": ["p1"]},
        }
    )[0]
    pack = Pack.model_validate(
        {
            "checks": [
                {
                    "id": "echo-project",
                    "title": "Echo",
                    "command": ["echo", "{project}"],
                    "expect": {"stdout_contains": "p1"},
                    "fix": "never needed",
                    "source": {"tag": "inferred"},
                },
                {
                    "id": "false",
                    "title": "Fails",
                    "command": ["false"],
                    "fix": "do the thing",
                    "source": {"tag": "observed", "date": "2026-10-20"},
                },
                {
                    "id": "true",
                    "title": "Works",
                    "command": ["true"],
                    "fix": "-",
                    "source": {"tag": "docs", "url": "https://example.org"},
                },
            ]
        }
    )
    ctx = DoctorContext(site=site, adapter=NoneAdapter(site, LocalCli()), pack=pack, deadline=1e18)
    results = {c.id: c for c in check_pack(ctx)}
    assert set(results) == {"false", "true"}  # the inferred one never runs
    assert results["false"].status == "fail" and results["false"].fix == "do the thing"
    assert results["true"] == Check("true", "Works", "pass", "as expected")


def _apollo_hooks() -> ModuleType:
    import importlib.util

    spec = importlib.util.spec_from_file_location("apollo_hooks", REPO / "sites/apollo/hooks.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(
    ("ok", "stdout", "claim", "status"),
    [
        (True, " Claim Name    Run:ai Managed\n──────────\n pvc-x         No\n", "pvc-x", "pass"),
        (True, "NAME     STATUS   CAPACITY\npvc-x    Bound    10Ti\n", "pvc-x", "pass"),
        (True, "NAME     STATUS\npvc-x    Bound\n", None, "pass"),
        (True, " Claim Name\n──────\n pvc-y   No\n", "pvc-x", "fail"),
        (True, "", "pvc-x", "fail"),
        (True, "Claims: (in a layout nobody has seen)", None, "warn"),
        (False, "", "pvc-x", "warn"),
    ],
)
def test_storage_check_says_couldnt_confirm_rather_than_missing(
    ok: bool, stdout: str, claim: str | None, status: str
) -> None:
    """E1 (2026-11-05): an unfamiliar `pvc list` layout read as "no PVC visible" and misled an
    agent; now the claim is looked for by name, and an unknown layout is "couldn't confirm"."""
    from types import SimpleNamespace

    result = SimpleNamespace(ok=ok, stdout=stdout, stderr="" if ok else "Error: timeout")
    adapter = SimpleNamespace(connection=SimpleNamespace(run=lambda argv, timeout: result))
    c = _apollo_hooks()._storage_check(adapter, "proj", claim, 10)
    assert c.status == status and c.check == "runai pvc list -p proj" and c.evidence
