#!/usr/bin/env python3
"""A fake of a few Slurm commands, for tests and ``hpcnav demo``. No cluster, no network.

It answers ``sbatch``, ``squeue --json``, ``sacct --json``, ``scontrol show job ID --json``,
``scontrol --version``, ``scancel`` and ``srun --overlap --jobid ID nvidia-smi ...`` from a JSON
state file, in the style of the onboarding guide's ``runai_stub.py``. The JSON shapes loosely
follow Slurm 23.11; they are synthetic and are **not** a reference for the real Slurm adapter,
which records its fixtures from a real Slurm (§5A.8).

Run as ``python slurm_stub.py <command> [args...]`` (standard library only, so it starts fast),
normally through the shims that ``install_shims`` writes. Configuration:

  FAKE_SLURM_STATE   folder holding state.json and calls.jsonl (the shims set it)

state.json keys: ``version``, ``user``, ``next_id``, ``now`` (a fixed Unix time; real time if
absent) and ``jobs`` (by id). ``python slurm_stub.py tick`` moves every job one step on: waiting ->
running -> finished. Nothing moves otherwise, so tests are deterministic.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from pathlib import Path
from typing import Any

COMMANDS = ("sbatch", "squeue", "sacct", "scontrol", "scancel", "srun", "sacctmgr")
ENDED = {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "PREEMPTED"}


# State


def _state_dir() -> Path:
    d = os.environ.get("FAKE_SLURM_STATE")
    if not d:
        sys.stderr.write("fake slurm: FAKE_SLURM_STATE is not set\n")
        sys.exit(98)
    return Path(d)


def load(state_dir: Path) -> dict[str, Any]:
    f = state_dir / "state.json"
    if not f.exists():
        return {"version": "23.11.4", "user": "researcher", "next_id": 1000, "jobs": {}}
    data: dict[str, Any] = json.loads(f.read_text())
    return data


def save(state_dir: Path, state: dict[str, Any]) -> None:
    tmp = state_dir / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(state_dir / "state.json")


def now(state: dict[str, Any]) -> int:
    return int(state.get("now") or time.time())


def seed(
    state_dir: Path,
    jobs: list[dict[str, Any]],
    *,
    version: str = "23.11.4",
    now: int | None = None,
    user: str = "researcher",
    gpu_limits: dict[str, int] | None = None,
) -> None:
    """Write a state file holding ``jobs`` (see ``_job`` for the keys each may set) and each
    account's GPU limit (``GrpTRES=gres/gpu=N``)."""
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "logs").mkdir(exist_ok=True)
    state: dict[str, Any] = {"version": version, "user": user, "next_id": 2000, "jobs": {}}
    if now is not None:
        state["now"] = now
    if gpu_limits:
        state["gpu_limits"] = dict(gpu_limits)
    for spec in jobs:
        job = _job(state_dir, user=user, **spec)
        state["jobs"][str(job["job_id"])] = job
    save(state_dir, state)


def _job(
    state_dir: Path,
    *,
    job_id: int,
    name: str,
    user: str,
    state: str = "PENDING",
    reason: str = "None",
    account: str = "demo-lab",
    partition: str = "gpu",
    submit: int = 0,
    start: int | None = None,
    end: int | None = None,
    nodes: str | None = None,
    cpus: int = 4,
    mem_mb: int = 16000,
    gpus: int = 0,
    gpu_type: str | None = None,
    restarts: int = 0,
    exit_code: int | None = None,
    time_limit_min: int = 600,
    command: str = "true",
    log: str = "",
    gpu_sample: dict[str, float] | None = None,
) -> dict[str, Any]:
    out = state_dir / "logs" / f"{job_id}.out"
    out.write_text(log)
    return {
        "job_id": job_id,
        "name": name,
        "user": user,
        "account": account,
        "partition": partition,
        "state": state,
        "reason": reason,
        "submit": submit,
        "start": start,
        "end": end,
        "nodes": nodes,
        "cpus": cpus,
        "mem_mb": mem_mb,
        "gpus": gpus,
        "gpu_type": gpu_type,
        "restarts": restarts,
        "exit_code": exit_code,
        "time_limit_min": time_limit_min,
        "command": command,
        "stdout_path": str(out),
        "gpu_sample": gpu_sample,
    }


def install_shims(bin_dir: Path, state_dir: Path) -> Path:
    """Write ``sbatch``, ``squeue``, ... into ``bin_dir``, each calling this stub."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in COMMANDS:
        shim = bin_dir / name
        shim.write_text(
            "#!/bin/sh\n"
            f"FAKE_SLURM_STATE={shlex.quote(str(state_dir))} exec {shlex.quote(sys.executable)} -I "
            f'{shlex.quote(str(Path(__file__).resolve()))} {name} "$@"\n'
        )
        shim.chmod(0o755)
    return bin_dir


# Output shapes


def _num(v: int | None) -> dict[str, Any]:
    return {"set": v is not None, "infinite": False, "number": v or 0}


def _tres(job: dict[str, Any], allocated: bool) -> list[dict[str, Any]]:
    if allocated and job["start"] is None:
        return []
    out: list[dict[str, Any]] = [
        {"type": "cpu", "name": "", "count": job["cpus"]},
        {"type": "mem", "name": "", "count": job["mem_mb"]},
        {"type": "node", "name": "", "count": 1},
    ]
    if job["gpus"]:
        out.append({"type": "gres", "name": "gpu", "count": job["gpus"]})
        if job["gpu_type"]:
            out.append({"type": "gres", "name": f"gpu:{job['gpu_type']}", "count": job["gpus"]})
    return out


def _squeue_row(job: dict[str, Any]) -> dict[str, Any]:
    gres = f",gres/gpu={job['gpus']}" if job["gpus"] else ""
    return {
        "job_id": job["job_id"],
        "name": job["name"],
        "user_name": job["user"],
        "account": job["account"],
        "partition": job["partition"],
        "job_state": [job["state"]],
        "state_reason": job["reason"],
        "nodes": job["nodes"] or "",
        "submit_time": _num(job["submit"]),
        "start_time": _num(job["start"]),
        "end_time": _num(job["end"]),
        "cpus": _num(job["cpus"]),
        "memory_per_node": _num(job["mem_mb"]),
        "restart_cnt": job["restarts"],
        "tres_req_str": f"cpu={job['cpus']},mem={job['mem_mb']}M,node=1{gres}",
        "time_limit": _num(job["time_limit_min"]),
    }


def _sacct_row(job: dict[str, Any], t: int) -> dict[str, Any]:
    start, end = job["start"], job["end"]
    elapsed = 0 if start is None else (end if end is not None else t) - start
    code = job["exit_code"]
    status = ["SUCCESS"] if code == 0 else (["ERROR"] if code else ["PENDING"])
    steps = []
    if start is not None:
        steps.append(
            {
                "step": {"id": f"{job['job_id']}.batch", "name": "batch"},
                "nodes": {"range": job["nodes"] or ""},
                "state": [job["state"]],
                "time": {"start": _num(start), "end": _num(end)},
                "exit_code": {"status": status, "return_code": _num(code)},
            }
        )
    return {
        "job_id": job["job_id"],
        "name": job["name"],
        "user": job["user"],
        "account": job["account"],
        "partition": job["partition"],
        "nodes": job["nodes"] or "",
        "state": {"current": [job["state"]], "reason": job["reason"]},
        "time": {
            "submission": job["submit"],
            "start": start or 0,
            "end": end or 0,
            "elapsed": elapsed,
            "limit": _num(job["time_limit_min"]),
        },
        "tres": {"requested": _tres(job, False), "allocated": _tres(job, True)},
        "exit_code": {"status": status, "return_code": _num(code)},
        "restart_cnt": job["restarts"],
        "steps": steps,
    }


# Commands


def _opt(args: list[str], name: str) -> str | None:
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def cmd_squeue(state: dict[str, Any], args: list[str]) -> int:
    account = _opt(args, "-A") or _opt(args, "--account")
    rows = [
        _squeue_row(j)
        for j in state["jobs"].values()
        if j["state"] not in ENDED and (account is None or j["account"] == account)
    ]
    print(json.dumps({"jobs": rows}))
    return 0


def cmd_sacct(state: dict[str, Any], args: list[str]) -> int:
    t = now(state)
    want = _opt(args, "-j") or _opt(args, "--jobs")
    since = _opt(args, "-S") or _opt(args, "--starttime")
    rows = []
    for j in state["jobs"].values():
        if want is not None and str(j["job_id"]) != want:
            continue
        if (
            since is not None
            and since.isdigit()
            and j["submit"] < int(since)
            and j["state"] in ENDED
        ):
            continue
        rows.append(_sacct_row(j, t))
    print(json.dumps({"jobs": rows}))
    return 0


def cmd_scontrol(state: dict[str, Any], args: list[str]) -> int:
    if args[:1] == ["--version"]:
        print(f"slurm {state['version']}")
        return 0
    if args[:2] == ["show", "job"] and len(args) >= 3:
        job = state["jobs"].get(args[2])
        if job is None:
            sys.stderr.write("slurm_load_jobs error: Invalid job id specified\n")
            return 1
        row = _squeue_row(job)
        row["standard_output"] = job["stdout_path"]
        row["command"] = job["command"]
        print(json.dumps({"jobs": [row]}))
        return 0
    sys.stderr.write(f"fake scontrol: unsupported arguments {args}\n")
    return 2


def cmd_scancel(state: dict[str, Any], args: list[str], state_dir: Path) -> int:
    for job_id in [a for a in args if not a.startswith("-")]:
        job = state["jobs"].get(job_id)
        if job is None:
            sys.stderr.write(f"scancel: error: Invalid job id {job_id}\n")
            return 1
        if job["state"] not in ENDED:
            job["state"], job["end"], job["reason"] = "CANCELLED", now(state), "None"
    save(state_dir, state)
    return 0


def cmd_sbatch(state: dict[str, Any], args: list[str], state_dir: Path) -> int:
    wrap = _opt(args, "--wrap")
    if wrap is None:
        sys.stderr.write("fake sbatch: only --wrap is supported\n")
        return 2
    gres = _opt(args, "--gres") or ""
    gpus, gpu_type = 0, None
    if gres.startswith("gpu"):
        parts = gres.split(":")
        gpus = int(parts[-1]) if len(parts) > 1 else 1
        gpu_type = parts[1] if len(parts) == 3 else None
    mem = _opt(args, "--mem") or "16000M"
    mem_mb = int(float(mem.rstrip("MGK")) * (1000 if mem.endswith("G") else 1))
    job_id = int(state["next_id"])
    state["next_id"] = job_id + 1
    (state_dir / "logs").mkdir(exist_ok=True)
    job = _job(
        state_dir,
        job_id=job_id,
        name=_opt(args, "--job-name") or "sbatch",
        user=state.get("user", "researcher"),
        state="PENDING",
        reason="Priority",
        account=_opt(args, "--account") or "demo-lab",
        partition=_opt(args, "--partition") or "gpu",
        submit=now(state),
        cpus=int(_opt(args, "--cpus-per-task") or 1),
        mem_mb=mem_mb,
        gpus=gpus,
        gpu_type=gpu_type,
        command=wrap,
    )
    state["jobs"][str(job_id)] = job
    save(state_dir, state)
    print(job_id if "--parsable" in args else f"Submitted batch job {job_id}")
    return 0


def cmd_srun(state: dict[str, Any], args: list[str]) -> int:
    job_id = _opt(args, "--jobid")
    job = state["jobs"].get(job_id or "")
    if job is None or job["state"] != "RUNNING":
        sys.stderr.write(f"srun: error: Unable to create step for job {job_id}: Job not running\n")
        return 1
    if "nvidia-smi" not in args:
        sys.stderr.write("fake srun: only nvidia-smi queries are supported\n")
        return 2
    s = job.get("gpu_sample") or {
        "util": 0,
        "mem_used_mib": 0,
        "mem_total_mib": 81920,
        "power_w": 60,
    }
    for _ in range(max(job["gpus"], 1)):
        print(f"{s['util']}, {s['mem_used_mib']}, {s['mem_total_mib']}, {s['power_w']}")
    return 0


def cmd_sacctmgr(state: dict[str, Any], args: list[str]) -> int:
    """``sacctmgr -nP show assoc format=account,grptres``: one ``account|gres/gpu=N`` line per
    account with a GPU limit."""
    if args[:4] != ["-nP", "show", "assoc", "format=account,grptres"]:
        sys.stderr.write(f"fake sacctmgr: unsupported arguments {args}\n")
        return 2
    for account, n in sorted((state.get("gpu_limits") or {}).items()):
        sys.stdout.write(f"{account}|gres/gpu={n}\n")
    return 0


def cmd_tick(state: dict[str, Any], state_dir: Path) -> int:
    t = now(state)
    for job in state["jobs"].values():
        if job["state"] == "PENDING":
            job["state"], job["start"], job["reason"] = "RUNNING", t, "None"
            job["nodes"] = job["nodes"] or "node-01"
        elif job["state"] in ("RUNNING", "CONFIGURING", "COMPLETING"):
            job["state"], job["end"], job["exit_code"] = "COMPLETED", t, 0
    save(state_dir, state)
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        sys.stderr.write("usage: slurm_stub <command> [args...]\n")
        return 2
    state_dir = _state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "calls.jsonl").open("a") as fh:
        fh.write(json.dumps({"argv": argv}) + "\n")
    state = load(state_dir)
    cmd, args = argv[0], argv[1:]
    if cmd == "squeue":
        return cmd_squeue(state, args)
    if cmd == "sacct":
        return cmd_sacct(state, args)
    if cmd == "scontrol":
        return cmd_scontrol(state, args)
    if cmd == "scancel":
        return cmd_scancel(state, args, state_dir)
    if cmd == "sbatch":
        return cmd_sbatch(state, args, state_dir)
    if cmd == "srun":
        return cmd_srun(state, args)
    if cmd == "sacctmgr":
        return cmd_sacctmgr(state, args)
    if cmd == "tick":
        return cmd_tick(state, state_dir)
    sys.stderr.write(f"fake slurm: unknown command {cmd}\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
