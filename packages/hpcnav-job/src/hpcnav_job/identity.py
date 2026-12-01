"""Which job and which part of it this process is, from environment variables.

HPC Navigator sets ``HPCNAV_*`` when it submits a job. Otherwise a small table of scheduler
variables is tried, then the host name. This table is the only scheduler knowledge in this
package.
"""

import getpass
import os
import re
from typing import Dict, Mapping, NamedTuple, Optional


class Identity(NamedTuple):
    site: str
    workload: str
    part: str
    job_id: Optional[str]
    project: Optional[str]
    user: Optional[str]
    events_dir: Optional[str]
    part_key: str = "pod"
    """``pod`` or ``step``: what the scheduler calls a part of a job."""

    def subject(self) -> Dict[str, Optional[str]]:
        return {
            "type": "workload",
            "name": self.workload,
            "id": self.job_id,
            self.part_key: self.part,
        }

    def events_file(self, events_dir: Optional[str] = None) -> Optional[str]:
        base = events_dir or self.events_dir
        if not base:
            return None
        return os.path.join(base, _safe(self.workload), _safe(self.part) + ".jsonl")

    def job_dir(self, events_dir: Optional[str] = None) -> Optional[str]:
        base = events_dir or self.events_dir
        return os.path.join(base, _safe(self.workload)) if base else None


# (name variable, id variable, part variables) per scheduler, tried in order
SCHEDULER_VARS = (
    ("SLURM_JOB_NAME", "SLURM_JOB_ID", ("SLURM_JOB_ID", "SLURM_STEP_ID")),
    ("PBS_JOBNAME", "PBS_JOBID", ("PBS_JOBID",)),
)
# Kubernetes sets the host name to the pod name; Run:ai names a training's pods
# <workload>-<n>-<m> (observed in describe output, Run:ai 2.25, 2026-10-14).
POD_SUFFIX = re.compile(r"-\d+-\d+$")
SITE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def detect(env: Optional[Mapping[str, str]] = None) -> Identity:
    env = os.environ if env is None else env
    host = env.get("HOSTNAME") or _hostname()
    workload = env.get("HPCNAV_WORKLOAD")
    job_id = env.get("HPCNAV_JOB_ID")
    part = env.get("HPCNAV_PART")
    part_key = env.get("HPCNAV_PART_KEY", "pod")
    for name_var, id_var, part_vars in SCHEDULER_VARS:
        if env.get(id_var):
            workload = workload or env.get(name_var) or env[id_var]
            job_id = job_id or env[id_var]
            part = part or ".".join(env[v] for v in part_vars if env.get(v))
            part_key = "step"
            break
    if not workload:
        # Run:ai puts the workload's name in the pod's environment (seen 2026-10-20)
        workload = env.get("RUNAI_JOB_NAME") or (POD_SUFFIX.sub("", host) if host else "job")
    project = env.get("HPCNAV_PROJECT") or env.get("RUNAI_PROJECT")
    site = env.get("HPCNAV_SITE", "local").lower()
    if not SITE_NAME.match(site):
        site = "local"
    return Identity(
        site=site,
        workload=workload,
        part=part or host or "main",
        job_id=job_id,
        project=project,
        user=env.get("HPCNAV_USER") or env.get("USER") or env.get("LOGNAME") or _user(),
        events_dir=os.path.expandvars(env["HPCNAV_EVENTS_DIR"])
        if env.get("HPCNAV_EVENTS_DIR")
        else None,
        part_key=part_key if part_key in ("pod", "step") else "pod",
    )


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name) or "_"


def _hostname() -> str:
    try:
        return os.uname().nodename
    except (AttributeError, OSError):
        return ""


def _user() -> Optional[str]:
    try:
        return getpass.getuser()
    except Exception:
        return None
