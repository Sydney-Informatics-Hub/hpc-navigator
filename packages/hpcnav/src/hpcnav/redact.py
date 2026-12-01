"""Paste-mode redaction (§5A.7): what goes into a chat app has usernames, hostnames, addresses
and tokens removed, and in restricted-project mode file names and paths too. Metadata only:
nothing here reads file contents."""

from __future__ import annotations

import re
from collections.abc import Iterable

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}(\.[\w-]+)?"), "<token>"),
    (
        re.compile(r"(?i)\b(bearer|token|password|passwd|secret|api[_-]?key)(\s*[=:]\s*|\s+)\S+"),
        r"\1\2<redacted>",
    ),
    (re.compile(r"\b[0-9a-f]{32,}\b", re.IGNORECASE), "<token>"),
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "<user>"),
    (re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b"), "<ip>"),
    (re.compile(r"\b(?:[a-z0-9-]+\.){2,}[a-z]{2,}\b", re.IGNORECASE), "<host>"),
]
_PATHS = re.compile(
    r"(?<![\w<])(?:~|\.{0,2})?/[^\s,;:'\"()]+|\b[\w.-]+\.(?:fastq|fq|bam|cram|vcf|pod5|fast5|csv|tsv|h5ad|h5|pt|ckpt|txt|json|yaml|gz)\b",
    re.IGNORECASE,
)


def redact(text: str, *, names: Iterable[str] = (), restricted: bool = False) -> str:
    """Remove secrets and identities; ``names`` are extra words to hide (users, node names)."""
    out = text
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    for name in sorted({n for n in names if n and len(n) > 2}, key=len, reverse=True):
        out = re.sub(rf"\b{re.escape(name)}\b", "<name>", out)
    if restricted:
        out = _PATHS.sub("<file>", out)
    return out


def hide_files(text: str) -> str:
    """Restricted-project mode in the dashboard: file names and paths only."""
    return _PATHS.sub("<file>", text)
