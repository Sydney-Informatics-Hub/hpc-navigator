#!/usr/bin/env python3
"""A fake ``runai`` that answers from a folder of recorded output. No cluster, no network.

Layout of the folder (one per Run:ai version, e.g. ``tests/fixtures/runai/2.25/``):

  version.txt              runai version
  projects.txt             runai project list
  project_list.json        runai project list --json --raw
  pvc.txt                  runai pvc list -p P
  training_list.json       runai training list -p P --json
  workspace_list.json      runai workspace list -p P --json
  describe/<name>.json     runai training standard describe NAME ... -o json (or workspace describe)
  logs/<name>.txt          runai training standard logs NAME ...
  exec/<name>.txt          runai training standard exec NAME -- nvidia-smi ...
  exec/<name>.top.txt      runai training standard exec NAME -- top -bn1 (else exec/<name>.txt);
                           a process signalled with ``exec NAME -- kill -SIG PID`` leaves it,
                           unless exec/<name>.ignore_term exists (a program that ignores TERM)

A submitted check job (``training standard submit hpcnav-... --command -- bash -c WRAPPER``)
runs its wrapper here with bash, standing in for the pod, with the ``-e`` variables set; it then
lists as Completed and its logs are what the wrapper printed. A check asking for a GPU fails.

Any other submitted job (WP2.1) is kept in ``jobs.json`` with its command line and lists as
Running, described from ``describe/running-1.json`` with its own name and GPUs; with
FAKE_RUNAI_RUN_JOBS=1 its wrapper runs too, and it lists as Completed (or Failed). ``training
standard suspend`` and ``workspace suspend`` set it to Stopped.

Environment: FAKE_RUNAI_FIXTURES (the folder), FAKE_RUNAI_STATE (calls.jsonl and counters),
FAKE_RUNAI_STOPPING_READS (a suspended job lists as Stopping this many times, then Stopped),
FAKE_RUNAI_CREATING_SUSPENDS (a suspend is refused this many times, as for a Creating workload),
FAKE_RUNAI_FAIL (``dns`` or ``auth``: every call but whoami fails as with the VPN down or an
expired sign-in, as P3 describes), FAKE_RUNAI_LOGS_NOT_READY (logs answer "not ready to stream"
this many times first). Standard library only, so it starts fast.
"""

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

DNS = ("Error: failed to list. Error: URL is incorrect or does not exist. DNS lookup failed for "
       "'control-plane.example': no such host")  # fmt: skip
AUTH = ("Error: failed to get email and ID from token. Authentication failed. the token has "
        "expired")  # fmt: skip
NOT_READY = "Error: failed to print logs. workload is not ready to stream: pod is not ready"


def _words(argv: "list[str]") -> "list[str]":
    flags_with_value = {
        "-p",
        "--project",
        "-o",
        "--output",
        "--tail",
        "--pod-limit",
        "--event-limit",
    }
    out, skip = [], False
    for a in argv:
        if a == "--":
            break
        if skip:
            skip = False
            continue
        if a in flags_with_value:
            skip = True
            continue
        if not a.startswith("-"):
            out.append(a)
    return out


def _read(folder: Path, *parts: str) -> "str | None":
    path = folder.joinpath(*parts)
    if not path.exists():
        return None
    return path.read_text()


def _fail(message: str, rc: int = 1) -> int:
    sys.stderr.write(message + "\n")
    return rc


def main(argv: "list[str]") -> int:
    folder = Path(os.environ["FAKE_RUNAI_FIXTURES"])
    state = Path(os.environ.get("FAKE_RUNAI_STATE") or folder)
    state.mkdir(parents=True, exist_ok=True)
    with (state / "calls.jsonl").open("a") as fh:
        fh.write(json.dumps(argv) + "\n")
    words = _words(argv)
    fail = os.environ.get("FAKE_RUNAI_FAIL", "")
    if words[:1] == ["whoami"]:  # answers from a cached token, even with the VPN down
        sys.stdout.write(_read(folder, "whoami.txt") or "User user@example.org logged in\n")
        return 0
    if fail == "dns":
        return _fail(DNS)
    if fail == "auth":
        return _fail(AUTH)
    if words[:1] == ["version"]:
        sys.stdout.write(_read(folder, "version.txt") or "")
        return 0
    if words[:2] == ["pvc", "list"]:
        sys.stdout.write(_read(folder, "pvc.txt") or "")
        return 0
    if words[:2] == ["project", "list"]:
        raw = "--json" in argv
        sys.stdout.write(_read(folder, "project_list.json" if raw else "projects.txt") or "")
        return 0
    if words[:3] == ["training", "standard", "submit"]:
        if not words[3].startswith("hpcnav-"):
            return _submit_job(state, folder, words[3], argv)
        return _submit(state, words[3], argv)
    if words[:3] == ["training", "standard", "suspend"] or words[:2] == ["workspace", "suspend"]:
        name = words[3] if words[0] == "training" else words[2]
        jobs = _jobs(state)
        if name not in jobs and name in _recorded_names(folder, words[0]):
            jobs[name] = {"argv": [], "phase": "Running", "at": None, "recorded": True}
        if name not in jobs:
            return _fail(f"Error: workload '{name}' not found")
        # 2.26 refuses while the workload is being created (seen live 2026-12-16)
        refused = int(jobs[name].get("refused") or 0)  # type: ignore[call-overload]
        if refused < int(os.environ.get("FAKE_RUNAI_CREATING_SUSPENDS") or 0):
            jobs[name]["refused"] = refused + 1
            (state / "jobs.json").write_text(json.dumps(jobs))
            return _fail(
                "Error: failed to suspend workload. suspend request is not permitted for "
                "Creating workloads"
            )
        # Run:ai reads Stopping for a while first (seen live 2026-10-26)
        reads = int(os.environ.get("FAKE_RUNAI_STOPPING_READS") or 0)
        jobs[name].update({"phase": "Stopping" if reads else "Stopped", "stopping": reads})
        (state / "jobs.json").write_text(json.dumps(jobs))
        sys.stdout.write(f"Suspended {name}\n")
        return 0
    if words[:2] in (["training", "list"], ["workspace", "list"]):
        listing = _read(folder, words[0] + "_list.json") or "[]"
        submitted, jobs = _submitted(state), _jobs(state)
        for j in jobs.values():
            if j["phase"] == "Stopping":
                j["stopping"] = int(j.get("stopping") or 1) - 1  # type: ignore[call-overload]
                j["phase"] = "Stopping" if j["stopping"] > 0 else "Stopped"  # type: ignore[operator]
        if jobs:
            (state / "jobs.json").write_text(json.dumps(jobs))
        if words[0] == "training" and (submitted or jobs):
            doc = json.loads(listing)
            items = doc.get("workloads", doc) if isinstance(doc, dict) else doc
            items += [
                {"name": n, "phase": "Completed", "submittedBy": _me(folder)} for n in submitted
            ]
            for item in items:  # a recorded job that was suspended reads as such
                name = str(item.get("name")) if isinstance(item, dict) else ""
                if jobs.get(name, {}).get("recorded"):
                    item["phase"] = jobs[name]["phase"]
            items += [
                {"name": n, "phase": j["phase"], "submittedBy": _me(folder), "createdAt": j["at"]}
                for n, j in jobs.items()
                if not j.get("recorded")
            ]
            listing = json.dumps(doc)
        sys.stdout.write(listing)
        return 0
    if words[:3] == ["training", "standard", "describe"] or words[:2] == ["workspace", "describe"]:
        name = words[3] if words[0] == "training" else words[2]
        text = _read(folder, "describe", name + ".json")
        if text is None and words[0] == "training" and name in _jobs(state):
            text = _describe_job(folder, name, _jobs(state)[name])
        if text is None:
            return _fail(f"Error: workload '{name}' not found")
        data = json.loads(text)
        is_workspace = (data.get("general", {}).get("type") or data.get("type")) == "Workspace"
        if is_workspace != (words[0] == "workspace"):
            return _fail(f"Error: workload '{name}' not found")
        sys.stdout.write(text)
        return 0
    if words[:3] == ["training", "standard", "logs"]:
        name = words[3]
        limit = int(os.environ.get("FAKE_RUNAI_LOGS_NOT_READY", "0"))
        counter = state / ("logs_tries_" + name)
        tries = int(counter.read_text()) + 1 if counter.exists() else 1
        counter.write_text(str(tries))
        if tries <= limit:
            return _fail(NOT_READY)
        text = _read(folder, "logs", name + ".txt") or _read(state, "check_logs", name + ".txt")
        if text is None:
            return _fail(
                "Error: failed to print logs. one of requested resource was not found: not found"
            )
        if "--tail" in argv:
            n = int(argv[argv.index("--tail") + 1])
            text = "".join(text.splitlines(True)[-n:])
        sys.stdout.write(text)
        return 0
    if words[:3] == ["training", "standard", "exec"]:
        inner = argv[argv.index("--") + 1 :] if "--" in argv else []
        killed_file = state / f"killed-{words[3]}.json"
        killed = json.loads(killed_file.read_text()) if killed_file.exists() else []
        if inner[:1] == ["kill"]:
            if _read(folder, "exec", words[3] + ".ignore_term") is None:
                killed_file.write_text(json.dumps([*killed, inner[-1]]))
            return 0
        if inner[:1] == ["top"] and _read(folder, "exec", words[3] + ".top.txt") is not None:
            lines = (_read(folder, "exec", words[3] + ".top.txt") or "").splitlines(True)
            gone = set(killed)
            sys.stdout.write(
                "".join(ln for ln in lines if not (ln.split()[:1] and ln.split()[0] in gone))
            )
            return 0
        text = _read(folder, "exec", words[3] + ".txt")
        if text is None:
            return _fail("Error: failed to exec output. command terminated with exit code 1")
        sys.stdout.write(text)
        return 0
    return _fail("fake runai: no fixture for: " + " ".join(argv), rc=2)


def _recorded_names(folder: Path, kind: str) -> "set[str]":
    """Names in the recorded list, so a recorded job can be suspended too."""
    doc = json.loads(_read(folder, kind + "_list.json") or "[]")
    items = doc.get("workloads", doc) if isinstance(doc, dict) else doc
    return {str(i.get("name")) for i in items if isinstance(i, dict)}


def _me(folder: Path) -> str:
    text = _read(folder, "whoami.txt") or "User user@example.org logged in\n"
    return text.split()[1]


def _submitted(state: Path) -> "list[str]":
    path = state / "submitted.json"
    return json.loads(path.read_text()) if path.exists() else []


def _submit(state: Path, name: str, argv: "list[str]") -> int:
    if any(a.startswith("--gpu") or a == "-g" for a in argv):
        return _fail("fake runai: a check job must never ask for a GPU", rc=3)
    if "--" not in argv:
        return _fail("fake runai: no command after --")
    command = argv[argv.index("--") + 1 :]
    env = dict(os.environ)
    for i, a in enumerate(argv[: argv.index("--")]):
        if a == "-e":
            key, _, value = argv[i + 1].partition("=")
            env[key] = value
    run = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    (state / "check_logs").mkdir(exist_ok=True)
    (state / "check_logs" / (name + ".txt")).write_text(run.stdout + run.stderr)
    (state / "submitted.json").write_text(json.dumps([*_submitted(state), name]))
    sys.stdout.write(f"Creating training {name}...\n")
    return 0


def _jobs(state: Path) -> "dict[str, dict[str, object]]":
    path = state / "jobs.json"
    return json.loads(path.read_text()) if path.exists() else {}


def _submit_job(state: Path, folder: Path, name: str, argv: "list[str]") -> int:
    jobs = _jobs(state)
    if name in jobs:
        return _fail(f"Error: a workload named {name} already exists")
    if "--" not in argv:
        return _fail("fake runai: no command after --")
    if len(" ".join(argv[argv.index("--") + 1 :])) > 10000:
        return _fail("Error: the command must be at most 10000 characters")
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    job: dict[str, object] = {"argv": argv, "phase": "Running", "at": at}
    if os.environ.get("FAKE_RUNAI_RUN_JOBS") == "1":
        command = argv[argv.index("--") + 1 :]
        env = dict(os.environ)
        for i, a in enumerate(argv[: argv.index("--")]):
            if a == "-e":
                key, _, value = argv[i + 1].partition("=")
                env[key] = value
        run = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
        job["phase"] = "Completed" if run.returncode == 0 else "Failed"
        (state / "check_logs").mkdir(exist_ok=True)
        (state / "check_logs" / (name + ".txt")).write_text(run.stdout + run.stderr)
    jobs[name] = job
    (state / "jobs.json").write_text(json.dumps(jobs))
    sys.stdout.write(f"Creating training {name}...\n")
    return 0


def _describe_job(folder: Path, name: str, job: "dict[str, object]") -> str:
    data = json.loads(_read(folder, "describe", "running-1.json") or "{}")
    argv = [str(a) for a in job["argv"]]  # type: ignore[attr-defined]
    gpus = 0.0
    for flag in ("--gpu-devices-request", "--gpu-portion-request"):
        if flag in argv:
            gpus = float(argv[argv.index(flag) + 1])
    general = data.setdefault("general", {})
    general.update({"name": name, "createdAt": job["at"]})
    # under whichever key the recording names the phase (a later version may rename it)
    for key in [k for k in general if k.lower().endswith(("phase", "state"))] or ["phase"]:
        general[key] = job["phase"]
    resources = data.setdefault("compute", {}).setdefault("requestedResources", {})
    resources["gpuCompute"] = {"requested": gpus}
    data["podsInfo"] = {"pods": None}
    data["events"] = []
    return json.dumps(data)


def install_shim(bin_dir: "Path | str", fixtures: "Path | str", state: "Path | str") -> Path:
    """Write a ``runai`` into ``bin_dir`` that answers from ``fixtures``."""
    bin_dir = Path(bin_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)
    shim = bin_dir / "runai"
    fx, st = shlex.quote(str(fixtures)), shlex.quote(str(state))
    py, me = shlex.quote(sys.executable), shlex.quote(str(Path(__file__).resolve()))
    shim.write_text(
        f'#!/bin/sh\nFAKE_RUNAI_FIXTURES={fx} FAKE_RUNAI_STATE={st} exec {py} -I {me} "$@"\n'
    )
    shim.chmod(0o755)
    return shim


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
