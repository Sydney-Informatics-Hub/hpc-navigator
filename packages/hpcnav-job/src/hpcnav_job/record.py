"""The reproducibility record: what ran, so it can be re-run and cited in a methods section.

Environment variables are recorded by **name only**; values only for a short safe list. The
full record goes to a file beside the job's events; a ``job.record`` event points at it.
"""

import hashlib
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence

from hpcnav_job.reporter import Reporter

SAFE_VALUES = (
    "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS",
    "CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES", "PYTHONHASHSEED",
)  # fmt: skip


def git_state(cwd: Optional[str] = None) -> Dict[str, Any]:
    def git(*args: str) -> Optional[str]:
        try:
            proc = subprocess.run(
                ["git", *args], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=10, check=False, universal_newlines=True,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            return None
        return proc.stdout.strip() if proc.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    if commit is None:
        return {"git_commit": None, "git_dirty": None}
    return {
        "git_commit": commit,
        "git_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
    }


def installed_packages() -> List[str]:
    try:
        from importlib import metadata
    except ImportError:  # pragma: no cover - Python 3.7
        return []
    names = set()
    for dist in metadata.distributions():
        name = dist.metadata.get("Name")
        if name:
            names.add("{}=={}".format(name, dist.version))
    return sorted(names, key=str.lower)


def build_record(
    command: Sequence[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    env = os.environ if env is None else env
    packages = installed_packages()
    return {
        "command": list(command),
        "cwd": cwd or os.getcwd(),
        "started_at": time.time(),
        "image_digest": env.get("HPCNAV_IMAGE_DIGEST"),
        "python": sys.version.split()[0],
        "env_names": sorted(env),
        "env_values": {k: env[k] for k in SAFE_VALUES if k in env},
        **git_state(cwd),
        "packages": packages,
        "packages_sha256": hashlib.sha256("\n".join(packages).encode()).hexdigest()
        if packages
        else None,
    }


def write_record(
    reporter: Reporter,
    command: Sequence[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    record = build_record(command, env=env, cwd=cwd)
    path = None
    job_dir = reporter.identity.job_dir()
    if job_dir:
        path = os.path.join(job_dir, "record-{}.json".format(reporter.identity.part))
        try:
            os.makedirs(job_dir, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(record, fh, indent=1)
            os.replace(tmp, path)
        except OSError:
            path = None
    # The event stays small (under 8 KB); the full record is in the file
    command = record["command"]
    if len(" ".join(command)) > 2000:
        command = [" ".join(command)[:2000] + " ..."]
    reporter.emit(
        "job.record",
        {
            "command": command,
            "image_digest": record["image_digest"],
            "env_names": record["env_names"][:100],
            "git_commit": record["git_commit"],
            "git_dirty": record["git_dirty"],
            "packages_sha256": record["packages_sha256"],
            "record_path": path,
        },
    )
    return record
