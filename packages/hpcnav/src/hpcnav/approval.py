"""The system dialog behind every approval (WP2.2, decided 2026-10-20 after spike S-9): the
researcher's fingerprint or account password, asked for by the operating system. A model can't
answer it, a script can't press it, and text in a log can't stand in for it.

macOS: LocalAuthentication's "device owner" policy (Touch ID, or the account password when
there is no sensor or it fails), through PyObjC's LocalAuthentication package, a dependency of
hpcnav on macOS since 2026-10-26 (verified live then).

Windows: Windows Hello (PIN, fingerprint or face) through pywinrt's
``Windows.Security.Credentials.UI``, a dependency of hpcnav on Windows (2026-11-03).

Linux: a password box (zenity, else kdialog) whose answer the system's own login check (PAM,
the ``login`` service) verifies, so the box itself proves nothing: only the account password
does. No root is needed: PAM checks the caller's own password. Decided 2026-11-03 over polkit's
``pkexec``, which asks for an admin password and can't show the request.
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.util
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from typing import Any, Literal

from hpcnav.actions import ActionRefused

DEVICE_OWNER = 2
"""``LAPolicyDeviceOwnerAuthentication``: biometrics, a watch, or the account password."""
TIMEOUT_S = 120
TITLE = "HPC Navigator approval"

Ask = Callable[[str, bool], "str | None"]
"""Put PAM's prompt to the researcher (hidden typing if True); None when they close the box."""


def confirm(text: str) -> Literal["system-dialog"]:
    """Show ``text`` in the system dialog; return once the researcher has said yes."""
    system = sys.platform
    if system == "darwin":
        _macos(text)
    elif system == "win32":
        _windows(text)
    elif system.startswith("linux"):
        _linux(text)
    else:
        raise ActionRefused(
            "approving needs a system dialog (fingerprint or password), and on this system "
            "HPC Navigator has none",
            fix="approve on macOS, Windows or a Linux desktop",
        )
    return "system-dialog"


def _macos(text: str) -> None:
    try:
        import LocalAuthentication  # type: ignore[import-untyped,import-not-found,unused-ignore]
    except ImportError:
        raise ActionRefused(
            "the approval dialog needs PyObjC's LocalAuthentication package, which comes with "
            "HPC Navigator on macOS but is missing here",
            fix="reinstall HPC Navigator (uv tool install --force hpcnav-*.whl), or add it: "
            "uv tool install --with pyobjc-framework-LocalAuthentication hpcnav",
        ) from None
    context = LocalAuthentication.LAContext.alloc().init()
    ok, error = context.canEvaluatePolicy_error_(DEVICE_OWNER, None)
    if not ok:
        raise ActionRefused(f"this Mac can't show the approval dialog: {_words(error)}")
    done = threading.Event()
    answer: dict[str, object] = {}

    def reply(success: bool, err: object) -> None:
        answer["ok"], answer["error"] = bool(success), err
        done.set()

    # The reason is the dialog's text: macOS shows it as "<app> is trying to <reason>."
    context.evaluatePolicy_localizedReason_reply_(DEVICE_OWNER, _reason(text), reply)
    if not done.wait(TIMEOUT_S):
        context.invalidate()
        raise ActionRefused("not approved: nobody answered the dialog within 2 minutes")
    if not answer.get("ok"):
        raise ActionRefused(f"not approved: {_words(answer.get('error'))}")


def _reason(text: str) -> str:
    # macOS words it "... is trying to <reason>", so start with a verb, keep it short
    text = text.removeprefix("HPC Navigator: ")
    return text[0].lower() + text[1:] if text else "approve an HPC Navigator request"


def _words(error: object) -> str:
    if error is None:
        return "no reason given"
    describe = getattr(error, "localizedDescription", None)
    return str(describe() if callable(describe) else error)


# Windows Hello: UserConsentVerifierAvailability and UserConsentVerificationResult, by value
_HELLO_UNAVAILABLE = {
    1: "this computer has no Windows Hello device",
    2: "Windows Hello isn't set up for this account",
    3: "Windows Hello is turned off by policy",
    4: "the Windows Hello device is busy",
}
_HELLO_RESULT = _HELLO_UNAVAILABLE | {
    5: "too many failed tries",
    6: "the dialog was cancelled",
}


def _windows(text: str) -> None:
    try:
        from winrt.windows.security.credentials.ui import (  # type: ignore[import-not-found,unused-ignore]
            UserConsentVerifier,
        )
    except ImportError:
        raise ActionRefused(
            "the approval dialog needs pywinrt's Windows.Security.Credentials.UI package, which "
            "comes with HPC Navigator on Windows but is missing here",
            fix="reinstall HPC Navigator (uv tool install --force hpcnav-*.whl)",
        ) from None

    async def ask() -> tuple[int, int]:
        available = int(await UserConsentVerifier.check_availability_async())
        if available:
            return available, -1
        return 0, int(await UserConsentVerifier.request_verification_async(text))

    try:
        available, result = asyncio.run(asyncio.wait_for(ask(), TIMEOUT_S))
    except TimeoutError:
        raise ActionRefused("not approved: nobody answered the dialog within 2 minutes") from None
    if available:
        raise ActionRefused(
            f"this computer can't show the approval dialog: "
            f"{_HELLO_UNAVAILABLE.get(available, f'Windows Hello is unavailable ({available})')}",
            fix="set up a Windows Hello PIN (Settings, Accounts, Sign-in options), then approve "
            "again",
        )
    if result:
        raise ActionRefused(f"not approved: {_HELLO_RESULT.get(result, f'code {result}')}")


def _linux(text: str) -> None:
    import pwd

    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        raise ActionRefused(
            "approving needs the approval dialog, and this Linux session has no screen to show "
            "it on",
            fix="approve from a desktop session on the computer you work at",
        )
    box = _password_box(text)
    closed = False

    def ask(prompt: str, hidden: bool) -> str | None:
        # PAM may ask again after a closed box (OpenPAM asks three times): it stays closed
        nonlocal closed
        answer = None if closed else box(prompt, hidden)
        closed = answer is None
        return answer

    problem = _pam_check(pwd.getpwuid(os.getuid()).pw_name, ask)
    if closed:
        raise ActionRefused("not approved: the dialog was closed or timed out")
    if problem:
        raise ActionRefused(f"not approved: {problem}")


def _password_box(text: str) -> Ask:
    zenity, kdialog = shutil.which("zenity"), shutil.which("kdialog")
    if not (zenity or kdialog):
        raise ActionRefused(
            "the approval dialog needs zenity or kdialog, and this computer has neither",
            fix="install zenity (GNOME and most desktops) or kdialog (KDE), then approve again",
        )
    first = True

    def box(prompt: str, hidden: bool) -> str | None:
        nonlocal first
        body = f"{text}\n\n{prompt.strip() or 'Password:'}" if first else prompt
        first = False
        if zenity:
            # zenity reads backslash escapes and _ as a keyboard shortcut in this text
            body = body.replace("\\", "\\\\").replace("_", "__")
            cmd = [zenity, "--entry", f"--title={TITLE}", f"--text={body}"]
            cmd += [f"--timeout={TIMEOUT_S}", *(["--hide-text"] if hidden else [])]
        else:
            cmd = [str(kdialog), "--title", TITLE, "--password" if hidden else "--inputbox", body]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S + 5)
        except subprocess.TimeoutExpired:
            return None
        return done.stdout.removesuffix("\n") if done.returncode == 0 else None

    return box


# PAM through ctypes: the structures and values every PAM (Linux-PAM, OpenPAM) shares
_ECHO_OFF, _ECHO_ON = 1, 2
_SUCCESS, _BUF_ERR, _CONV_ERR = 0, 5, 19


class _Message(ctypes.Structure):
    _fields_ = [("msg_style", ctypes.c_int), ("msg", ctypes.c_char_p)]


class _Response(ctypes.Structure):
    _fields_ = [("resp", ctypes.c_void_p), ("resp_retcode", ctypes.c_int)]


_CONV = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(ctypes.POINTER(_Message)),
    ctypes.POINTER(ctypes.POINTER(_Response)),
    ctypes.c_void_p,
)


class _Conv(ctypes.Structure):
    _fields_ = [("conv", _CONV), ("appdata_ptr", ctypes.c_void_p)]


def _pam_check(user: str, ask: Ask, service: str = "login") -> str | None:
    """Check ``user``'s password with PAM, putting each of its prompts to ``ask``. None when it
    is right, else PAM's words for what went wrong."""
    found = ctypes.util.find_library("pam")
    if not found:
        return "this computer has no PAM library to check the password"
    pam, libc = ctypes.CDLL(found), ctypes.CDLL(ctypes.util.find_library("c"))
    libc.calloc.restype, libc.calloc.argtypes = ctypes.c_void_p, [ctypes.c_size_t] * 2
    libc.strdup.restype, libc.strdup.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
    libc.free.argtypes = [ctypes.c_void_p]
    pam.pam_start.argtypes = [
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.POINTER(_Conv),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    pam.pam_authenticate.argtypes = [ctypes.c_void_p, ctypes.c_int]
    pam.pam_end.argtypes = [ctypes.c_void_p, ctypes.c_int]
    pam.pam_strerror.argtypes, pam.pam_strerror.restype = (
        [ctypes.c_void_p, ctypes.c_int],
        ctypes.c_char_p,
    )

    def conversation(n: int, messages: Any, responses: Any, _data: Any) -> int:
        # PAM frees the replies, so they come from calloc and strdup
        replies = libc.calloc(n, ctypes.sizeof(_Response))
        if not replies:
            return _BUF_ERR
        out = ctypes.cast(replies, ctypes.POINTER(_Response))
        try:
            for i in range(n):
                m = messages[i].contents
                if m.msg_style in (_ECHO_OFF, _ECHO_ON):
                    said = (m.msg or b"").decode(errors="replace")
                    answer = ask(said, m.msg_style == _ECHO_OFF)
                    if answer is None:
                        raise LookupError
                    out[i].resp = libc.strdup(answer.encode())
        except Exception:
            for i in range(n):
                libc.free(out[i].resp)
            libc.free(replies)
            return _CONV_ERR
        responses[0] = out
        return _SUCCESS

    callback = _CONV(conversation)
    conv = _Conv(callback, None)  # both kept alive until pam_end
    handle = ctypes.c_void_p()
    code = pam.pam_start(service.encode(), user.encode(), ctypes.byref(conv), ctypes.byref(handle))
    if code != _SUCCESS:
        return f"PAM couldn't start ({code})"
    code = pam.pam_authenticate(handle, 0)
    words = (pam.pam_strerror(handle, code) or b"").decode(errors="replace")
    pam.pam_end(handle, code)
    return None if code == _SUCCESS else words.lower() or f"PAM said no ({code})"
