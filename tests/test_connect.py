from __future__ import annotations

import stat
from pathlib import Path

import pytest
from hpcnav.connect import (
    CommandNotFound,
    ConnectFirst,
    LocalCli,
    RequestsNotSupported,
    SshConnection,
    open_connection,
)
from hpcnav.site import parse_site_config

from tests.fakes import fake_ssh


def tool(folder: Path, name: str, body: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_text(f"#!/bin/sh\n{body}\n")
    p.chmod(0o755)
    return p


def test_local_cli_finds_commands_in_extra_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool(tmp_path / "vendor" / "bin", "mysched", 'echo "args: $*"')
    monkeypatch.setenv("PATH", "/usr/bin:/bin")  # like an agent app launched from the Dock
    cli = LocalCli([str(tmp_path / "vendor" / "bin")])
    result = cli.run(["mysched", "list", "--json"])
    assert result.ok and result.stdout == "args: list --json\n"
    assert result.argv == ("mysched", "list", "--json")


def test_local_cli_reports_a_missing_command_with_a_fix() -> None:
    with pytest.raises(CommandNotFound) as err:
        LocalCli().run(["no-such-scheduler-cli"])
    assert err.value.fix and "cli_paths" in err.value.fix


def test_local_cli_times_out_without_raising(tmp_path: Path) -> None:
    tool(tmp_path, "slow", "sleep 5")
    result = LocalCli([str(tmp_path)]).run(["slow"], timeout=0.2)
    assert result.timed_out and result.returncode == 124 and not result.ok


def test_local_cli_passes_stdin_and_makes_no_requests(tmp_path: Path) -> None:
    tool(tmp_path, "upper", "tr a-z A-Z")
    assert LocalCli([str(tmp_path)]).run(["upper"], stdin="abc").stdout == "ABC"
    with pytest.raises(RequestsNotSupported):
        LocalCli().request("GET", "/")


@pytest.fixture
def ssh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[SshConnection, Path]:
    bin_dir, state = tmp_path / "bin", tmp_path / "ssh-state"
    fake_ssh.install(bin_dir, state)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    conn = SshConnection(
        "login.example.org", user="jdoe", control_dir=tmp_path / "ctl", local=LocalCli()
    )
    return conn, state


def test_ssh_without_a_connection_says_connect_first(ssh: tuple[SshConnection, Path]) -> None:
    conn, _ = ssh
    with pytest.raises(ConnectFirst) as err:
        conn.run(["squeue", "--me"])
    assert (
        err.value.fix and "ssh -M -f -N" in err.value.fix and "ControlPersist=4h" in err.value.fix
    )
    assert stat.S_IMODE(conn.control_dir.stat().st_mode) == 0o700


def test_ssh_reuses_the_connection_and_quotes_arguments(ssh: tuple[SshConnection, Path]) -> None:
    conn, state = ssh
    (state / "connected").touch()  # the person ran the connect command in their terminal
    result = conn.run(["printf", "%s|", "two words", "it's"])
    assert result.ok and result.stdout == "two words|it's|"
    calls = (state / "calls.jsonl").read_text().splitlines()
    assert any('"BatchMode=yes"' in c for c in calls)  # never prompts


def test_ssh_drop_mid_session_becomes_connect_first(ssh: tuple[SshConnection, Path]) -> None:
    conn, state = ssh
    (state / "connected").touch()
    assert conn.run(["true"]).ok
    (state / "connected").unlink()
    with pytest.raises(ConnectFirst):
        conn.run(["true"])


def test_open_connection_follows_the_site_config() -> None:
    base = {"schema": "hpcnav.site/1", "site": "s", "display_name": "S"}
    local = parse_site_config(base | {"scheduler": {"type": "fake", "connection": "local_cli"}})[0]
    over_ssh = parse_site_config(
        base
        | {
            "scheduler": {
                "type": "fake",
                "connection": "ssh",
                "ssh": {"host": "login", "port": 2222},
            }
        }
    )[0]
    nothing = parse_site_config(base | {"scheduler": {"type": "none", "connection": "none"}})[0]
    assert isinstance(open_connection(local), LocalCli)
    conn = open_connection(over_ssh)
    assert isinstance(conn, SshConnection) and conn.port == 2222
    assert open_connection(nothing) is None
