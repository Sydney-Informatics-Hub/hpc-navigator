"""Recorded fixtures hide names: no real emails, addresses, hosts or tokens (§5B.4, §9)."""

from __future__ import annotations

import re

import pytest

from tests.conftest import REPO

FOLDERS = [REPO / "tests" / "fixtures", REPO / "sites"]
PATTERNS = {
    "email outside example domains": re.compile(r"[\w.+-]+@(?!example\.(org|com)\b)[\w-]+\.[\w.]+"),
    "IP address outside 10.0.0.x": re.compile(
        r"\b(?!10\.0\.0\.)\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"
    ),
    "JWT-like token": re.compile(r"eyJ[\w-]{10,}\.[\w-]{10,}"),
    "university host": re.compile(r"\b[\w-]+\.(sydney\.edu\.au|usyd\.edu\.au)\b"),
}
FILES = [
    p
    for f in FOLDERS
    for p in f.rglob("*")
    if p.is_file() and p.suffix in (".json", ".txt", ".yaml", ".jsonl")
]


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(REPO)))
def test_fixture_hides_names(path) -> None:  # type: ignore[no-untyped-def]
    text = path.read_text(errors="replace")
    for what, rx in PATTERNS.items():
        m = rx.search(text)
        assert m is None, f"{what}: {m.group(0) if m else ''}"
