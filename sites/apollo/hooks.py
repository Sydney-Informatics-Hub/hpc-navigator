"""Apollo's small overrides (level 2, §5B.1). Loaded only when Apollo is configured.

doctor_checks: the project's storage is visible, and leftover throwaway jobs from the
onboarding guide's scripts. The VPN and sign-in checks are the Run:ai adapter's own (its access
check makes a real call, since `runai whoami` answers from a cached token, P3). The copyparty
transfer route comes in WP2.3, as a last resort.
"""

from __future__ import annotations

import re
from typing import Any

plugin_api = 1

# Prefixes of the throwaway jobs apollo_run.sh and apollo_script.sh submit (apollo_cleanup.sh),
# and of HPC Navigator's own check jobs (removed by Run:ai 10 min after they end on 2.25; one
# still listed never finished)
_THROWAWAY = ("peek-", "script-", "hpcnav-check-", "hpcnav-sync-")


def doctor_checks(ctx: Any) -> list[Any]:
    from hpcnav.doctor import Check

    out = []
    adapter = ctx.adapter
    for project in ctx.site.scheduler.projects:
        out.append(_storage_check(adapter, project, ctx.site.storage.claim, ctx.remaining()))
    leftovers = [
        j
        for j in adapter.list_jobs()
        if j.kind == "job" and j.name.startswith(_THROWAWAY) and not _recent(j)
    ]
    if leftovers:
        out.append(
            Check(
                "leftover-jobs",
                "Leftover throwaway jobs",
                "warn",
                f"{len(leftovers)} of your throwaway jobs are still listed",
                "apollo_cleanup.sh lists them; with --yes it deletes the finished ones, or "
                "delete one with `runai training standard delete NAME -p PROJECT` (your step)",
            )
        )
    else:
        out.append(Check("leftover-jobs", "Leftover throwaway jobs", "pass", "none"))
    return out


def _recent(job: Any) -> bool:
    """One of HPC Navigator's own check jobs within the 15 minutes it may take to finish and be
    removed by Run:ai: not a leftover yet."""
    from datetime import UTC, datetime

    t = job.ended_at or job.submitted_at
    return (
        job.name.startswith("hpcnav-")
        and t is not None
        and (datetime.now(UTC) - t).total_seconds() < 900
    )


def _claims(text: str) -> list[str]:
    """Claim names from `runai pvc list`: the first word of each row, without its header line
    ("Claim Name ...", or any line in capitals) and box-drawing or dashed separator lines."""
    names = []
    for line in text.splitlines():
        words = line.split()
        if not words or set(line.strip()) <= set("─━-=+| "):
            continue
        if line.strip().lower().startswith("claim name") or words[0].isupper():
            continue
        if re.fullmatch(r"[a-z0-9]([-a-z0-9.]*[a-z0-9])?", words[0]):  # a Kubernetes name
            names.append(words[0])
    return names


def _storage_check(adapter: Any, project: str, claim: str | None, timeout: float) -> Any:
    """Is the project's storage there? Says it couldn't confirm, rather than that it's missing,
    when the list can't be read or its layout isn't one it knows (E1, 2026-11-05: a confident
    "no PVC visible" from an unfamiliar layout misled an agent)."""
    from hpcnav.doctor import Check

    argv = ["runai", "pvc", "list", "-p", project]
    command = " ".join(argv)
    result = adapter.connection.run(argv, timeout=timeout)
    raw = (result.stdout or result.stderr or "").strip()
    evidence = raw[:300] or "no output"
    if not result.ok:
        return Check(
            "storage",
            "Project storage",
            "warn",
            f"{project}: couldn't read the storage list, so couldn't confirm the storage",
            evidence=evidence,
            check=command,
        )
    claims = _claims(result.stdout)
    if claim and claim in result.stdout.split():
        return Check(
            "storage",
            "Project storage",
            "pass",
            f"{project}: {claim} is visible",
            evidence=evidence,
            check=command,
        )
    if claims and not claim:
        return Check(
            "storage",
            "Project storage",
            "pass",
            f"{project}: {len(claims)} PVC claims visible",
            evidence=evidence,
            check=command,
        )
    if claims and claim:
        return Check(
            "storage",
            "Project storage",
            "fail",
            f"{project}: {claim} isn't among the claims listed ({', '.join(claims[:5])})",
            "check storage.claim in your site config, or ask SIH for project storage "
            "(a DashR project provisions its own PVC, guide §7)",
            evidence=evidence,
            check=command,
        )
    if not raw or ("no " in raw.lower() and "found" in raw.lower()):
        return Check(
            "storage",
            "Project storage",
            "fail",
            f"{project}: no PVC visible",
            "ask SIH for project storage (a DashR project provisions its own PVC, guide §7)",
            evidence=evidence,
            check=command,
        )
    return Check(
        "storage",
        "Project storage",
        "warn",
        f"{project}: couldn't confirm the storage: the list's layout isn't one HPC Navigator "
        "knows; read it yourself",
        evidence=evidence,
        check=command,
    )
