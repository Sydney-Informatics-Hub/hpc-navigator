#!/usr/bin/env python3
"""A fake ``ssh`` for tests: no network. Installed on PATH by ``install``.

- ``ssh -O check ... HOST`` succeeds only while ``<state>/connected`` exists, like a live
  ControlMaster socket.
- ``ssh [options] HOST COMMAND`` runs COMMAND with ``sh -c`` on this machine, as a login node
  would, and records the call in ``<state>/calls.jsonl``.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

WITH_VALUE = {"-o", "-p", "-l", "-O", "-i", "-F", "-S"}


def main(state: Path, argv: list[str]) -> int:
    with (state / "calls.jsonl").open("a") as fh:
        fh.write(json.dumps(argv) + "\n")
    opts: dict[str, list[str]] = {}
    i = 0
    while i < len(argv) and argv[i].startswith("-"):
        if argv[i] in WITH_VALUE:
            opts.setdefault(argv[i], []).append(argv[i + 1])
            i += 2
        else:
            opts.setdefault(argv[i], []).append("")
            i += 1
    host, command = argv[i], argv[i + 1 :]
    if opts.get("-O") == ["check"]:
        if (state / "connected").exists():
            sys.stderr.write(f"Master running (pid={os.getpid()})\n")
            return 0
        sys.stderr.write(f"Control socket connect({host}): No such file or directory\n")
        return 255
    if not (state / "connected").exists():
        sys.stderr.write(f"ssh: connect to host {host}: Permission denied (publickey)\n")
        return 255
    if not command:
        return 0
    return subprocess.run(["sh", "-c", " ".join(command)], check=False).returncode


def install(bin_dir: Path, state: Path) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    shim = bin_dir / "ssh"
    shim.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(__file__)} "
        f'{shlex.quote(str(state))} "$@"\n'
    )
    shim.chmod(0o755)
    return shim


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
