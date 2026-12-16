"""Removing names from recordings (``hpcnav site record``, §5B.4): what an agent reads has no
real users, projects, workloads, hosts, addresses or tokens. Other details can remain (folders,
user ids, nodes named in messages), so recordings stay on this computer.

Each real name gets one placeholder and keeps it in every file, so a recording still replays:
the workload a list names is the one whose describe file has its placeholder for a name.
Afterwards the privacy test's patterns run over the result; a recording that still matches one
is refused rather than kept.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

PLACEHOLDER = {
    "user": "user-{n}@example.org",
    "project": "proj-{n}",
    "workload": "job-{n}",
    "node": "node-{n}",
    "host": "host-{n}.example",
    "ip": "10.0.0.{n}",
    "uuid": "00000000-0000-4000-8000-{n:012d}",
}
SENSITIVE_KEYS = {
    "nodename": "node",
    "node": "node",
    "hostname": "host",
    "hostip": "ip",
    "podip": "ip",
    "submittedby": "user",
    "createdby": "user",
    "updatedby": "user",
    "username": "user",
    "user": "user",
    "email": "user",
    "owner": "user",
}
SECRET_WORDS = re.compile(r"(?i)token|secret|passw|api[_-]?key|credential|auth")
LONG_TEXT = 1000
"""Longer strings (a packed job command, say) are left out: a dialect never needs them."""

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_HOST = re.compile(r"\b(?:[a-z0-9-]+\.){2,}[a-z]{2,}\b", re.IGNORECASE)
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_TOKENS = [
    re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}(\.[\w-]+)?"),
    re.compile(r"\b(?:hf|ghp|gho|github_pat|glpat|sk|xox[bp])[-_][A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b[0-9a-f]{32,}\b", re.IGNORECASE),
    re.compile(r"(?i)\b(bearer|token|password|passwd|secret|api[_-]?key)(\s*[=:]\s*|\s+)(\S+)"),
]
KEEP_HOSTS = re.compile(r"(?i)(^|\.)example(\.(org|com))?$|^(nvcr\.io|docker\.io|ghcr\.io)$")

# The privacy test's patterns (tests/test_fixture_privacy.py): what must never remain.
LEAKS = {
    "an email outside example domains": re.compile(
        r"[\w.+-]+@(?!example\.(org|com)\b)[\w-]+\.[\w.]+"
    ),
    "an IP address outside 10.0.0.x": re.compile(
        r"\b(?!10\.0\.0\.)\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"
    ),
    "a token": re.compile(r"eyJ[\w-]{10,}\.[\w-]{10,}"),
    "a university host": re.compile(r"\b[\w-]+\.(sydney\.edu\.au|usyd\.edu\.au)\b"),
}


class ScrubRefused(ValueError):
    """Something identifying is left after scrubbing; nothing was kept."""


class Scrubber:
    """One placeholder per real name, the same across every file of a recording."""

    def __init__(
        self, names: Mapping[str, Iterable[str]] | None = None, *, me: str | None = None
    ) -> None:
        self.mapping: dict[str, str] = {}
        self._counts: dict[str, int] = {}
        if me:
            self.mapping[me] = "user@example.org"
        for kind in ("user", "project", "workload", "node"):
            for real in dict.fromkeys((names or {}).get(kind, ())):
                self.placeholder(kind, real)

    def placeholder(self, kind: str, real: str) -> str:
        if real not in self.mapping:
            self._counts[kind] = n = self._counts.get(kind, 0) + 1
            self.mapping[real] = PLACEHOLDER[kind].format(n=n)
        return self.mapping[real]

    # Text

    def text(self, value: str) -> str:
        out = value
        for rx in _TOKENS[:-1]:
            out = rx.sub("<token>", out)
        out = _TOKENS[-1].sub(r"\1\2<redacted>", out)
        out = _EMAIL.sub(lambda m: self.placeholder("user", m.group(0)), out)
        out = _UUID.sub(lambda m: self.placeholder("uuid", m.group(0).lower()), out)
        out = _IP.sub(lambda m: self._ip(m.group(0)), out)
        out = _HOST.sub(lambda m: self._host(m.group(0)), out)
        for real in sorted(self.mapping, key=len, reverse=True):
            if len(real) > 2 and real in out:
                # a name inside another, as in a namespace "<scheduler>-<project>", goes too
                out = re.sub(
                    rf"(?<![A-Za-z0-9.@]){re.escape(real)}(?![A-Za-z0-9@])", self.mapping[real], out
                )
        return out

    def _ip(self, ip: str) -> str:
        return ip if ip.startswith("10.0.0.") else self.placeholder("ip", ip)

    def _host(self, host: str) -> str:
        if KEEP_HOSTS.search(host) or host in self.mapping.values():
            return host
        return self.placeholder("host", host.lower())

    # JSON

    def json_text(self, text: str) -> str:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return self.text(text)
        return json.dumps(self.value(data), indent=2) + "\n"

    def value(self, obj: Any, key: str = "") -> Any:
        if isinstance(obj, dict):
            secret = isinstance(obj.get("name"), str) and SECRET_WORDS.search(obj["name"])
            return {
                k: "<redacted>"
                if (secret and k == "value") or (SECRET_WORDS.search(k) and isinstance(v, str))
                else self.value(v, k)
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            return [self.value(v, key) for v in obj]
        if not isinstance(obj, str):
            return obj
        if len(obj) > LONG_TEXT:
            return f"<{len(obj)} characters left out>"
        kind = SENSITIVE_KEYS.get(key.lower())
        if kind and obj and obj not in self.mapping and obj not in self.mapping.values():
            return self.placeholder(kind, obj)
        return self.mapping.get(obj) or self.text(obj)

    # Files

    def path(self, rel: str) -> str:
        """A file's path in the recording (``describe/<workload>.json``) with names replaced."""
        parts = rel.split("/")
        stem, dot, ext = parts[-1].rpartition(".")
        if stem and stem in self.mapping:
            parts[-1] = self.mapping[stem] + dot + ext
        return "/".join(parts)

    def file(self, rel: str, text: str) -> str:
        return self.json_text(text) if rel.endswith(".json") else self.text(text)


def leaks(text: str) -> list[str]:
    """What identifying text is left, by the privacy test's patterns."""
    return [what for what, rx in LEAKS.items() if rx.search(text)]
