"""Which agent app (if any) ran a command, from the environment it gives commands (§5A.7).

Tried in order: ``--agent``, ``HPCNAV_AGENT``, then each app's own variables. Every entry says
where it came from, like a site-pack fact. A command typed by the researcher records no agent.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class AgentInfo:
    app: str | None
    """e.g. ``claude-code``, ``claude-desktop``, ``codex``; None when a person typed it."""
    session: str | None = None


# (variable, value it must have or None for "set", app name, session variable, source)
KNOWN: list[tuple[str, str | None, str, str | None, str]] = [
    # CLAUDE_CODE_CHILD_SESSION marks commands Claude Code itself runs (not an IDE terminal a
    # person types in, where CLAUDECODE is also set): docs, code.claude.com/docs/en/env-vars.
    # CLAUDE_CODE_ENTRYPOINT is undocumented: "claude-desktop" observed 2026-10-20.
    (
        "CLAUDE_CODE_ENTRYPOINT",
        "claude-desktop",
        "claude-desktop",
        "CLAUDE_CODE_SESSION_ID",
        "observed 2026-10-20 in Claude Desktop's Code tab (undocumented)",
    ),
    (
        "CLAUDE_CODE_CHILD_SESSION",
        "1",
        "claude-code",
        "CLAUDE_CODE_SESSION_ID",
        "docs: code.claude.com/docs/en/env-vars",
    ),
    # Codex: in openai/codex's source (2026-10-20), not documented; check in Codex (spike S-9)
    ("CODEX_THREAD_ID", None, "codex", "CODEX_SESSION_ID", "source: codex-rs/core/src/exec_env.rs"),
    (
        "CODEX_SESSION_ID",
        None,
        "codex",
        "CODEX_SESSION_ID",
        "source: codex-rs/core/src/exec_env.rs",
    ),
    ("CODEX_CI", "1", "codex", None, "source: codex-rs/core/src/unified_exec/process_manager.rs"),
]


def detect(env: Mapping[str, str] | None = None, *, flag: str | None = None) -> AgentInfo:
    env = os.environ if env is None else env
    if flag:
        return AgentInfo(flag)
    if env.get("HPCNAV_AGENT"):
        return AgentInfo(env["HPCNAV_AGENT"], env.get("HPCNAV_AGENT_SESSION"))
    for var, value, app, session_var, _source in KNOWN:
        if var in env and (value is None or env[var] == value):
            return AgentInfo(app, env.get(session_var) if session_var else None)
    generic = env.get("AI_AGENT")  # e.g. "claude-code_2-1-299_agent" (observed 2026-10-20)
    if generic:
        return AgentInfo(generic.split("_")[0] or generic)
    return AgentInfo(None)


def network_blocked_by(env: Mapping[str, str] | None = None) -> str | None:
    """The agent app whose sandbox runs this command with no network, if any. Then a call that
    can't reach the cluster says nothing about the VPN: the command needs to run outside the
    sandbox. Codex sets CODEX_SANDBOX_NETWORK_DISABLED (observed 2026-11-02: in the Codex app's
    CLI binary, beside CODEX_SANDBOX; a Codex thread's sandboxed hpcnav calls were reported as
    "VPN disconnected" while the VPN was up)."""
    env = os.environ if env is None else env
    if env.get("CODEX_SANDBOX_NETWORK_DISABLED", "") not in ("", "0"):
        return "Codex"
    return None
