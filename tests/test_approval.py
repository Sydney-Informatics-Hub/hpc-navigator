"""The approval dialog on Windows and Linux (WP2.2). Windows Hello is a stand-in module here; on
Linux the password box is faked and so is PAM, except in the one test that calls the real PAM
on a Linux machine and closes the box at its first prompt."""

from __future__ import annotations

import getpass
import subprocess
import sys
import types
from collections.abc import Iterator
from typing import Any

import pytest
from hpcnav import approval
from hpcnav.actions import ActionRefused

TEXT = "HPC Navigator: approve request 7 from claude? 2 GPUs for my_run."


def hello(monkeypatch: pytest.MonkeyPatch, available: int, result: int = 0) -> list[str]:
    """Stand in for pywinrt's Windows Hello module; returns the texts the dialog showed."""
    shown: list[str] = []

    class UserConsentVerifier:
        @staticmethod
        async def check_availability_async() -> int:
            return available

        @staticmethod
        async def request_verification_async(message: str) -> int:
            shown.append(message)
            return result

    module = types.ModuleType("winrt.windows.security.credentials.ui")
    module.UserConsentVerifier = UserConsentVerifier  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "winrt.windows.security.credentials.ui", module)
    monkeypatch.setattr("sys.platform", "win32")
    return shown


def test_windows_hello_approves(monkeypatch: pytest.MonkeyPatch) -> None:
    shown = hello(monkeypatch, available=0, result=0)
    assert approval.confirm(TEXT) == "system-dialog"
    assert shown == [TEXT]


def test_windows_hello_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    hello(monkeypatch, available=0, result=6)
    with pytest.raises(ActionRefused, match="not approved: the dialog was cancelled"):
        approval.confirm(TEXT)


def test_windows_hello_not_set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    shown = hello(monkeypatch, available=2)
    with pytest.raises(ActionRefused, match="isn't set up for this account") as exc:
        approval.confirm(TEXT)
    assert exc.value.fix and "PIN" in exc.value.fix and not shown


def test_windows_needs_its_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "winrt.windows.security.credentials.ui", None)
    monkeypatch.setattr("sys.platform", "win32")
    with pytest.raises(ActionRefused, match="pywinrt"):
        approval.confirm(TEXT)


@pytest.fixture
def linux(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[list[str]]]:
    """A Linux desktop with zenity; yields the commands the box ran."""
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/zenity" if name == "zenity" else None
    )
    yield []


def box_answers(
    monkeypatch: pytest.MonkeyPatch, ran: list[list[str]], *answers: str | None
) -> None:
    replies = iter(answers)

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        ran.append(cmd)
        answer = next(replies)
        return subprocess.CompletedProcess(cmd, 1 if answer is None else 0, f"{answer}\n", "")

    monkeypatch.setattr("subprocess.run", fake_run)


def pam_wanting(monkeypatch: pytest.MonkeyPatch, password: str, prompts: int = 1) -> None:
    def fake_pam(user: str, ask: approval.Ask) -> str | None:
        assert user == getpass.getuser()
        said = [ask("Password: ", True) for _ in range(prompts)]
        return None if said[0] == password else "authentication failure"

    monkeypatch.setattr(approval, "_pam_check", fake_pam)


def test_linux_password_approves(linux: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    box_answers(monkeypatch, linux, "right")
    pam_wanting(monkeypatch, "right")
    assert approval.confirm(TEXT) == "system-dialog"
    [cmd] = linux
    assert cmd[:2] == ["/usr/bin/zenity", "--entry"] and "--hide-text" in cmd
    # the request is shown first, with zenity's _ shortcut marker doubled
    assert "--text=HPC Navigator: approve request 7 from claude? 2 GPUs for my__run." in cmd[3]


def test_linux_wrong_password(linux: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    box_answers(monkeypatch, linux, "wrong")
    pam_wanting(monkeypatch, "right")
    with pytest.raises(ActionRefused, match="not approved: authentication failure"):
        approval.confirm(TEXT)


def test_linux_closed_box_stays_closed(
    linux: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    box_answers(monkeypatch, linux, None)
    pam_wanting(monkeypatch, "right", prompts=3)  # as OpenPAM asks again after a closed box
    with pytest.raises(ActionRefused, match="the dialog was closed"):
        approval.confirm(TEXT)
    assert len(linux) == 1


def test_linux_kdialog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/kdialog" if name == "kdialog" else None
    )
    ran: list[list[str]] = []
    box_answers(monkeypatch, ran, "right")
    pam_wanting(monkeypatch, "right")
    approval.confirm(TEXT)
    assert ran[0][:4] == ["/usr/bin/kdialog", "--title", approval.TITLE, "--password"]
    assert ran[0][4].startswith(TEXT)


def test_linux_without_a_screen(linux: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISPLAY")
    with pytest.raises(ActionRefused, match="no screen"):
        approval.confirm(TEXT)


def test_linux_without_a_dialog_program(
    linux: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(ActionRefused, match="zenity or kdialog") as exc:
        approval.confirm(TEXT)
    assert exc.value.fix and "install zenity" in exc.value.fix


@pytest.mark.skipif(sys.platform != "linux", reason="calls the system's PAM; Linux (CI) only")
def test_real_pam_puts_its_prompt_to_the_box() -> None:
    asked: list[tuple[str, bool]] = []

    def close(prompt: str, hidden: bool) -> None:
        asked.append((prompt, hidden))
        return None

    problem = approval._pam_check(getpass.getuser(), close)
    assert problem and asked and asked[0][1] is True
