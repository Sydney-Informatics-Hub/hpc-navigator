"""``python -m hpcnav_job.envcheck --name NAME [--driver 580.82.07]``: does this environment's
CUDA stack suit the cluster's driver? Run it with the environment's own Python, in a free CPU
job (no GPU needed); ``hpcnav doctor`` shows the result.

Checks, each pass, warn or fail with a fix:

- **compat-library trap:** a ``libcuda`` on ``LD_LIBRARY_PATH`` older than the host driver
  (typically a forward-compatibility one) loads over it and fails with CUDA error 803 (the
  onboarding guide's R1; NVIDIA's CUDA compatibility documentation). What counts is the files
  in each folder, not the folder's name.
- **CUDA builds vs the driver:** the CUDA version PyTorch was built for, and the CUDA runtime
  wheels installed, against the newest CUDA the driver supports. Within one CUDA major version
  minor-version compatibility applies; a newer major version needs a newer driver.

Without ``--driver`` it reads the driver from ``nvidia-smi`` or ``/proc/driver/nvidia/version``
if a GPU is visible. One ``check.result`` event is written (subject ``env:NAME``), and the
details are printed as JSON.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Callable, Dict, List, Optional, Tuple

from hpcnav_job._events import make_event
from hpcnav_job.reporter import Reporter

# Newest CUDA each driver branch supports (NVIDIA CUDA Toolkit release notes, table of minimum
# driver versions; for Linux).
DRIVER_CUDA: List[Tuple[int, Tuple[int, int]]] = [
    (580, (13, 0)),
    (575, (12, 9)),
    (570, (12, 8)),
    (565, (12, 7)),
    (560, (12, 6)),
    (555, (12, 5)),
    (550, (12, 4)),
    (545, (12, 3)),
    (535, (12, 2)),
    (530, (12, 1)),
    (525, (12, 0)),
    (520, (11, 8)),
    (515, (11, 7)),
    (510, (11, 6)),
    (470, (11, 4)),
]


def driver_cuda(driver: str) -> Optional[Tuple[int, int]]:
    m = re.match(r"(\d+)", driver)
    if not m:
        return None
    branch = int(m.group(1))
    for min_branch, cuda in DRIVER_CUDA:
        if branch >= min_branch:
            return cuda
    return None


def detect_driver() -> Optional[str]:
    try:
        out = (
            subprocess.run(
                ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                universal_newlines=True,
                timeout=20,
                check=False,
            )
            .stdout.strip()
            .splitlines()
        )
        if out:
            return out[0].strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        with open("/proc/driver/nvidia/version") as fh:
            m = re.search(r"Kernel Module\s+(\d+\.\d+(?:\.\d+)?)", fh.read())
            return m.group(1) if m else None
    except OSError:
        return None


def cuda_builds() -> Dict[str, str]:
    """CUDA versions this environment was built for: torch's, and the runtime wheels'."""
    found: Dict[str, str] = {}
    try:
        from importlib import metadata

        for dist in metadata.distributions():
            name = (dist.metadata.get("Name") or "").lower()
            m = re.match(r"nvidia-cuda-runtime-cu(\d+)$", name)
            if m:
                found[name] = dist.version
    except ImportError:  # pragma: no cover
        pass
    try:
        import torch  # only to read its build; no GPU is touched

        if getattr(torch.version, "cuda", None):
            found["torch"] = "{} (CUDA {})".format(torch.__version__, torch.version.cuda)
    except Exception:
        pass
    return found


def _major_minor(text: str) -> Optional[Tuple[int, int]]:
    m = re.search(r"(\d+)\.(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def libcuda_versions(folder: str, listdir: Callable[[str], List[str]] = os.listdir) -> List[str]:
    """Versions of the ``libcuda.so.<version>`` files in a folder (none if it doesn't exist)."""
    try:
        names = listdir(folder)
    except OSError:
        return []
    return sorted(
        m.group(1) for m in (re.match(r"libcuda\.so\.(\d+\.\d+(?:\.\d+)?)$", n) for n in names) if m
    )


def _branch(version: str) -> int:
    return int(version.split(".")[0])


def run_checks(
    env: Dict[str, str],
    driver: Optional[str],
    builds: Dict[str, str],
    listdir: Callable[[str], List[str]] = os.listdir,
) -> List[Dict[str, Optional[str]]]:
    out: List[Dict[str, Optional[str]]] = []
    # A libcuda on LD_LIBRARY_PATH that is older than the host driver loads over it and fails
    # with CUDA error 803 (the guide's R1). A folder that is listed but absent is harmless:
    # NGC images list /usr/local/cuda/compat/lib and link it only when the driver is older
    # (seen in nvcr.io/nvidia/pytorch:25.06-py3, 2026-10-20). One newer than the driver is
    # forward-compatibility mode.
    older, newer = [], []
    for folder in [p for p in env.get("LD_LIBRARY_PATH", "").split(":") if p]:
        for v in libcuda_versions(folder, listdir):
            if driver and _branch(v) < _branch(driver):
                older.append("{} ({})".format(folder, v))
            elif driver and _branch(v) > _branch(driver):
                newer.append("{} ({})".format(folder, v))
    if older:
        out.append(
            {
                "check": "compat-library",
                "status": "fail",
                "message": "a libcuda older than the driver {} is on LD_LIBRARY_PATH: {}; it fails "
                "with CUDA error 803".format(driver, ", ".join(older)),
                "fix": "remove that folder from LD_LIBRARY_PATH "
                "(in the image or the venv's activation script)",
            }
        )
    elif newer:
        out.append(
            {
                "check": "compat-library",
                "status": "warn",
                "message": "forward-compatibility mode: a libcuda newer than the driver {} is on "
                "LD_LIBRARY_PATH: {}".format(driver, ", ".join(newer)),
                "fix": "fine on data-centre GPUs; if CUDA calls fail, "
                "use an image built for this driver",
            }
        )
    else:
        out.append(
            {
                "check": "compat-library",
                "status": "pass",
                "message": "no libcuda on LD_LIBRARY_PATH that differs from the driver"
                + ("" if driver else " (driver unknown)"),
                "fix": None,
            }
        )
    supported = driver_cuda(driver) if driver else None
    if supported is None:
        out.append(
            {
                "check": "cuda-vs-driver",
                "status": "warn",
                "message": "driver version unknown, so the CUDA builds were not compared",
                "fix": "pass --driver with the cluster's driver version (the site config has it)",
            }
        )
        return out
    if not builds:
        out.append(
            {
                "check": "cuda-vs-driver",
                "status": "pass",
                "message": "no CUDA builds found here (driver {} supports CUDA {}.{})".format(
                    driver, *supported
                ),
                "fix": None,
            }
        )
        return out
    worst, notes = "pass", []
    for name, version in sorted(builds.items()):
        cuda = _major_minor(version.split("CUDA")[-1]) if name == "torch" else None
        if cuda is None and name.startswith("nvidia-cuda-runtime-cu"):
            cuda = _major_minor(version)
        if cuda is None:
            continue
        if cuda[0] > supported[0]:
            worst = "fail"
            notes.append(
                "{} needs CUDA {}.{}, newer than the driver's {}.{}".format(
                    name, cuda[0], cuda[1], *supported
                )
            )
        elif cuda[0] == supported[0] and cuda[1] > supported[1]:
            worst = "warn" if worst == "pass" else worst
            notes.append(
                "{} is CUDA {}.{}, a newer minor version than the driver's {}.{} "
                "(minor-version compatibility)".format(name, cuda[0], cuda[1], *supported)
            )
        else:
            notes.append("{} CUDA {}.{}: fine".format(name, *cuda))
    fix = (
        None
        if worst == "pass"
        else "install builds for CUDA {}.{} or older, "
        "or ask for an image tested on this driver".format(*supported)
    )
    out.append(
        {
            "check": "cuda-vs-driver",
            "status": worst,
            "message": "driver {} supports CUDA {}.{}; {}".format(
                driver, supported[0], supported[1], "; ".join(notes)
            ),
            "fix": fix,
        }
    )
    return out


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="hpcnav_job.envcheck")
    p.add_argument("--name", required=True, help="the name the environment was registered under")
    p.add_argument(
        "--driver", help="the cluster's driver version (default: read it from the GPU, if any)"
    )
    args = p.parse_args(argv)
    driver = args.driver or detect_driver()
    results = run_checks(dict(os.environ), driver, cuda_builds())
    order = {"pass": 0, "warn": 1, "fail": 2}
    worst = max(results, key=lambda r: order[r["status"] or "pass"])
    summary = "; ".join("{}: {}".format(r["check"], r["status"]) for r in results)
    reporter = Reporter()
    ident = reporter.identity
    event = make_event(
        "check.result",
        {
            "check": "env:" + args.name,
            "status": worst["status"],
            "message": summary,
            "fix": worst["fix"],
        },
        site=ident.site,
        source="hpcnav-job",
        subject={"type": "check", "name": "env:" + args.name},
        project=ident.project,
        user=ident.user,
        severity={"pass": "info", "warn": "notice", "fail": "warning"}[worst["status"] or "pass"],
    )
    reporter.writer.write(event)
    print(
        json.dumps(
            {"name": args.name, "driver": driver, "status": worst["status"], "checks": results},
            indent=1,
        )
    )
    return 0 if worst["status"] == "pass" else 1 if worst["status"] == "warn" else 2


if __name__ == "__main__":
    sys.exit(main())
