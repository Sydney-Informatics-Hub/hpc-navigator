"""The shared adapter contract suite, run against every adapter that ships with hpcnav, and the
fake adapter through both connections it can use (§5A.8)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from hpcnav.adapters.fake.contract import make_harness
from hpcnav.adapters.none import NoneAdapter
from hpcnav.connect import LocalCli, SshConnection
from hpcnav.contract import Harness, run_contract
from hpcnav.site import parse_site_config

from tests.fakes import fake_ssh


def fake_local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    return make_harness(tmp_path)


def fake_over_ssh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    """Same stub, but every command goes through ssh to a 'login node' (a fake ssh)."""
    ssh_bin, ssh_state = tmp_path / "ssh-bin", tmp_path / "ssh-state"
    fake_ssh.install(ssh_bin, ssh_state)
    (ssh_state / "connected").touch()
    # the 'login node' finds the scheduler commands on its own PATH
    monkeypatch.setenv("PATH", f"{ssh_bin}:{tmp_path / 'bin'}:/usr/bin:/bin")
    conn = SshConnection("login.fake", control_dir=tmp_path / "ctl", local=LocalCli())
    h = make_harness(tmp_path, connection=conn, name="fake via ssh")
    assert h.adapter.capabilities.needs_ssh
    return h


def none_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    site = parse_site_config(
        {
            "schema": "hpcnav.site/1",
            "site": "bare",
            "display_name": "No adapter",
            "scheduler": {"type": "none", "connection": "none"},
        }
    )[0]
    return Harness(name="none", adapter=NoneAdapter(site, None), bad_extension={"anything": 1})


HARNESSES: dict[str, Callable[[Path, pytest.MonkeyPatch], Harness]] = {
    "fake-local": fake_local,
    "fake-ssh": fake_over_ssh,
    "none": none_adapter,
}


@pytest.mark.parametrize("name", sorted(HARNESSES))
def test_contract(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    harness = HARNESSES[name](tmp_path, monkeypatch)
    results = run_contract(harness)
    failed = [f"{r.name}: {r.detail}" for r in results if not r.ok]
    assert not failed, "\n".join(failed)
    assert len(results) >= 4


def test_contract_catches_a_wrong_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite itself must fail when an adapter is wrong."""
    from hpcnav.states import State

    harness = fake_local(tmp_path, monkeypatch)
    harness.expected_states["1002"] = State.RUNNING
    failed = {r.name for r in run_contract(harness) if not r.ok}
    assert "list_jobs gives neutral jobs in the expected states" in failed
