"""The protected safety core (§10, WP2.7): what no adapted file can change.

Approvals and their dialog, the approval and rate limits, the stop rule, no deletes, transfer
roots and checksums, blocked scheduler commands, restricted-mode hiding and the append-only
record live in code, so a data file can't reach most of them. These checks close the rest:

- a file may not carry ``approvals``, ``blocked_commands``, ``read_commands`` or
  ``transfer.remotes.*.roots``;
- an adapted dialect is compared with the *released* dialect it grew from, never with another
  local one, so small steps can't add up: a command may change its spelling, but no command
  may gain a word that deletes, a reading command may not gain a word that acts, a command
  that acts must keep its word (``submit`` still submits, ``suspend`` still suspends), and an
  acting capability the released dialect has off stays off.

For data additions (part 2), the same file check, and: transfer settings only for remotes the
site config already has (a new one needs roots, set by hand); an extension key's flag never
asks for GPUs (they go through the neutral ``gpu`` field, so approvals count them), runs a
command, mounts storage, raises privileges or acts, and never repeats a flag the adapter sets
itself.

A researcher may still edit their own site config by hand; the agent never proposes it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from hpcnav.dialects import ACTING_FLAGS, Dialect

PROTECTED_KEYS = ("approvals", "blocked_commands", "read_commands")
DELETING = frozenset(
    {
        "delete",
        "deletion",
        "del",
        "rm",
        "rmdir",
        "remove",
        "destroy",
        "purge",
        "erase",
        "unlink",
        "wipe",
    }
)
ACTING = DELETING | {
    "submit",
    "sbatch",
    "qsub",
    "suspend",
    "resume",
    "stop",
    "cancel",
    "scancel",
    "qdel",
    "kill",
    "exec",
    "run",
    "srun",
    "apply",
    "create",
    "patch",
    "scale",
    "bash",
    "sh",
}


UNSAFE_FLAG_WORDS = frozenset(
    {
        "gpu",
        "gpus",
        "gres",
        "command",
        "wrap",
        "pvc",
        "volume",
        "mount",
        "privileged",
        "root",
        "uid",
        "gid",
        "sudo",
        "capability",
        "capabilities",
        "host",
        "env",
        "environment",
        "secret",
        "token",
        "attach",
        "interactive",
        "tty",
        "port",
    }
)
"""Words an added extension key's flag may not hold."""
VALUE_SCHEMA_KEYS = frozenset(
    {"type", "enum", "minimum", "maximum", "pattern", "minLength", "maxLength", "description"}
)


def words(argv: Iterable[str]) -> set[str]:
    """The words of a command template, lower case, without its ``{placeholders}``."""
    out: set[str] = set()
    for part in argv:
        out |= set(re.findall(r"[a-z0-9]+", re.sub(r"\{\w+\}", " ", part.lower())))
    return out


def file_refusals(data: Any, where: str = "") -> list[str]:
    """Protected keys anywhere in a data file."""
    out = []
    if isinstance(data, Mapping):
        for k, v in data.items():
            path = f"{where}.{k}" if where else str(k)
            if k in PROTECTED_KEYS:
                out.append(f"{path}: {k} is part of the protected safety core")
            elif k == "roots" and ".remotes." in f".{where}.":
                out.append(f"{path}: transfer roots are part of the protected safety core")
            else:
                out += file_refusals(v, path)
    elif isinstance(data, list):
        for i, v in enumerate(data):
            out += file_refusals(v, f"{where}[{i}]")
    return out


def dialect_refusals(
    candidate: Dialect, released: Dialect, acting_commands: Mapping[str, str]
) -> list[str]:
    """Why ``candidate`` may not replace ``released`` (none: it may)."""
    out = []
    for name, argv in sorted(candidate.commands.items()):
        before = released.commands.get(name)
        new = words(argv) - words(before or [])
        if new & DELETING:
            out.append(
                f"command {name} gains {', '.join(sorted(new & DELETING))}: nothing in HPC "
                "Navigator deletes"
            )
            continue
        if name in acting_commands:
            verb = acting_commands[name]
            if verb not in words(argv):
                out.append(f"command {name} acts, so it must still say {verb!r}")
            elif new & ACTING:
                out.append(
                    f"command {name} gains {', '.join(sorted(new & ACTING))}: it may only "
                    f"{verb}, as released"
                )
        elif new & ACTING:
            what = "a new command" if before is None else "a reading command"
            out.append(
                f"command {name} is {what} and gains {', '.join(sorted(new & ACTING))}, which "
                "acts: new ways to act come through review"
            )
    for flag in ACTING_FLAGS:
        if candidate.capabilities.get(flag) and not released.capabilities.get(flag):
            out.append(
                f"capability {flag} is off in the released {released.name} dialect: "
                "turning on a new way to act comes through review"
            )
    return out


def addition_refusals(
    addition: Any,
    *,
    site: Any,
    own_keys: Iterable[str] = (),
    own_flags: Iterable[str] = (),
) -> list[str]:
    """Why a parsed data addition may not be applied (none: it may). ``own_keys`` are the
    adapter's own extension keys, ``own_flags`` the flags it sets itself or its dialects use."""
    out: list[str] = []
    if addition.kind == "transfer":
        new = sorted(set(addition.remotes) - set(site.transfer.remotes))
        if new:
            out.append(
                f"remote {', '.join(new)} isn't in the site config: a new remote needs its "
                "roots, which only the researcher sets, by hand"
            )
    if addition.kind == "howto":
        out += _howto_refusals(addition, site)
    if addition.kind == "extension_key":
        if addition.key in set(own_keys):
            out.append(f"{addition.key} is already one of the adapter's own settings")
        extra = sorted(set(addition.value_schema) - VALUE_SCHEMA_KEYS)
        if extra:
            out.append(f"value_schema may not use {', '.join(extra)}")
        if addition.value_schema.get("type") not in ("string", "integer", "number", "boolean"):
            out.append("value_schema's type must be string, integer, number or boolean")
        if not addition.flag[0].startswith("-"):
            out.append("the flag must start with -")
        loose = [t for t in addition.flag if not (t.startswith("-") or t == "{value}")]
        if loose:
            out.append(f"flag parts must be flags or {{value}}, not {', '.join(loose)}")
        bad = words(addition.flag) & (UNSAFE_FLAG_WORDS | ACTING)
        if bad:
            out.append(
                f"the flag holds {', '.join(sorted(bad))}: GPUs, commands, storage, privileges "
                "and acting stay with HPC Navigator's own settings"
            )
        names = {t.split("=", 1)[0] for t in addition.flag if t.startswith("-")}
        taken = sorted(names & set(own_flags))
        if taken:
            out.append(f"{', '.join(taken)} is a flag the adapter sets itself")
    return out


def _howto_refusals(addition: Any, site: Any) -> list[str]:
    """A how-to page is text the agent follows, so it may not teach a way around the rules:
    no scheduler command the agent settings block, no approving, and not too long. A guardrail
    on a draft, not a boundary (the agent's own settings and the code still hold)."""
    from hpcnav.howto import MAX_BYTES
    from hpcnav.site import site_pack

    text = addition.page.text
    out = []
    if len(text.encode()) > MAX_BYTES:
        out.append(f"the page is over {MAX_BYTES // 1000} KB: split it, or link the rest")
    if re.search(r"hpcnav\s+approve\b", text):
        out.append(
            "a page may not tell the agent to run hpcnav approve: approving is the researcher's"
        )
    try:
        blocked = site_pack(site.site).blocked_commands
    except Exception:  # an unreadable pack: the dialect and the settings still block them
        blocked = []
    for b in blocked:
        pattern = r"\s+".join(".*?" if w == "*" else re.escape(w) for w in b.pattern.split())
        if re.search(pattern, text):
            out.append(f"it names {b.pattern!r}, which the agent settings block: use hpcnav")
    return out
