#!/usr/bin/env python3
"""CI check (§5B.3): core code stays scheduler-neutral.

"Core" is packages/hpcnav/src/hpcnav/ except adapters/, plus adapters/base.py (the interface).
It must not import from hpcnav.adapters (other than .base) or from sites/, and must not mention
a scheduler by name. Allowed exceptions go in tools/core_neutral_allowlist.txt as
"<path relative to the repository>: <text on that line>".

Exit 0 when clean, 2 with one line per problem otherwise.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "packages" / "hpcnav" / "src" / "hpcnav"
ALLOWLIST = ROOT / "tools" / "core_neutral_allowlist.txt"
NAMES = re.compile(r"run:?ai|slurm", re.IGNORECASE)
SCANNED_SUFFIXES = {".py", ".sql", ".yaml", ".yml", ".json", ".md", ".txt"}


def core_files() -> list[Path]:
    out = []
    for p in sorted(CORE.rglob("*")):
        if not p.is_file() or p.suffix not in SCANNED_SUFFIXES or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(CORE)
        if rel.parts[0] in ("adapters", "_bundled") and rel != Path("adapters/base.py"):
            continue
        out.append(p)
    return out


def allowlist() -> set[tuple[str, str]]:
    if not ALLOWLIST.exists():
        return set()
    out = set()
    for line in ALLOWLIST.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            path, _, text = line.partition(": ")
            out.add((path.strip(), text.strip()))
    return out


def bad_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
        else:
            continue
        for mod in mods:
            if mod.startswith("hpcnav.adapters.") and not mod.startswith("hpcnav.adapters.base"):
                problems.append(
                    f"line {node.lineno}: imports {mod} (load adapters by name through plugins)"
                )
            if mod == "sites" or mod.startswith("sites."):
                problems.append(
                    f"line {node.lineno}: imports {mod} (site folders load through hpcnav.site)"
                )
    return problems


def main() -> int:
    allowed = allowlist()
    problems = []
    for path in core_files():
        rel = str(path.relative_to(ROOT))
        if path.suffix == ".py":
            problems += [f"{rel} {p}" for p in bad_imports(path)]
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if NAMES.search(line) and (rel, line.strip()) not in allowed:
                problems.append(f"{rel} line {n}: names a scheduler: {line.strip()[:80]}")
    for p in problems:
        print(p)
    if problems:
        print(
            f"\n{len(problems)} problems: core must stay scheduler-neutral (§5B.3).",
            file=sys.stderr,
        )
        return 2
    print(f"core is scheduler-neutral ({len(core_files())} files checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
