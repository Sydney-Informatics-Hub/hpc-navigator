"""Check that every numbered section of the onboarding guide's agent runbooks has a home in HPC
Navigator (docs/guide-coverage.md), and list the sections changed since the table was checked.

    python tools/guide_coverage.py [GUIDE_CHECKOUT]   # default: ../gpu-cluster-onboarding-guide

Exit 0: every section is mapped and none changed. Exit 1: it says what to port or map. After
porting, put the guide's current commit in the table's "Checked against" line.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TABLE = REPO / "docs" / "guide-coverage.md"
GUIDES = ["APOLLO_AGENT_GUIDE.md", "GPU_EFFICIENCY_GUIDE.md"]
HEADING = re.compile(r"^(#{2,3}) (?:Appendix )?([0-9A-Z]+(?:\.[0-9]+)?)\.? ")


def sections(text: str) -> list[tuple[int, str, str]]:
    """(line number, section number, heading) of each numbered ## or ### heading, outside code."""
    out, in_code = [], False
    for i, line in enumerate(text.splitlines(), 1):
        if line.startswith("```"):
            in_code = not in_code
        elif not in_code and (m := HEADING.match(line)):
            out.append((i, m.group(2), line.strip()))
    return out


def mapped() -> tuple[set[tuple[str, str]], str]:
    text = TABLE.read_text(encoding="utf-8")
    rows = set(re.findall(r"^\| (\S+\.md) §([0-9A-Z.]+) \|", text, flags=re.M))
    commit = re.search(r"^Checked against: (\S+)", text, flags=re.M)
    if not commit:
        sys.exit(f"{TABLE}: no 'Checked against: COMMIT' line")
    return rows, commit.group(1)


def covered(rows: set[tuple[str, str]], guide: str, number: str) -> bool:
    """A row covers its section and the section's subsections (§7 covers §7.3)."""
    return any(g == guide and (n == number or number.startswith(n + ".")) for g, n in rows)


def changed_lines(checkout: Path, since: str, path: str) -> set[int]:
    """Line numbers in the current file that differ from ``since``."""
    diff = subprocess.run(
        ["git", "-C", str(checkout), "diff", "--unified=0", since, "HEAD", "--", path],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    lines: set[int] = set()
    for start, count in re.findall(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff, flags=re.M):
        n = int(count) if count else 1
        lines.update(range(int(start), int(start) + max(n, 1)))
    return lines


def main(argv: list[str]) -> int:
    checkout = Path(argv[1] if len(argv) > 1 else REPO.parent / "gpu-cluster-onboarding-guide")
    rows, since = mapped()
    head = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--short", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    problems = []
    for guide in GUIDES:
        path = f"ai-agents/{guide}"
        found = sections((checkout / path).read_text(encoding="utf-8"))
        numbers = {n for _, n, _ in found}
        problems += [
            f"{guide} {h}: not in {TABLE.name}: give it a home and a row"
            for _, n, h in found
            if not covered(rows, guide, n)
        ]
        problems += [
            f"{guide} §{n}: in {TABLE.name} but no longer in the guide"
            for g, n in sorted(rows)
            if g == guide and n not in numbers
        ]
        diff = changed_lines(checkout, since, path)
        ends = [i for i, _, _ in found[1:]] + [10**9]
        for (start, _, h), end in zip(found, ends, strict=True):
            if diff & set(range(start, end)):
                problems.append(f"{guide} {h}: changed since {since}: port it")
    for p in problems:
        print(p)
    if not problems:
        print(f"every section of the guide at {head} has a home; nothing changed since {since}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
