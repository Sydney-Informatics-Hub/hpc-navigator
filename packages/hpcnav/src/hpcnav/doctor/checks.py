"""The core doctor checks, run for every configured site."""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from hpcnav import envs, plugins
from hpcnav.adapt import ASK, drift_words
from hpcnav.adapters.base import AdapterError
from hpcnav.connect import CommandNotFound, SshConnection
from hpcnav.doctor import Check, DoctorContext, Status
from hpcnav.site import safe
from hpcnav.site.config import SiteConfig
from hpcnav.site.pack import active_blocked

ENV_RECHECK_DAYS = 30
SPACE_WARN_PCT = 10.0
SPACE_FAIL_PCT = 2.0
SPACE_OLD_DAYS = 7


def config(site: SiteConfig, warnings: Sequence[str]) -> list[Check]:
    if warnings:
        return [
            Check(
                "site-config",
                "Site config",
                "warn",
                "; ".join(warnings),
                "update hpcnav, or remove the keys it doesn't know",
            )
        ]
    return [
        Check(
            "site-config",
            "Site config",
            "pass",
            f"{site.site}: {site.scheduler.type} via {site.scheduler.connection}",
        )
    ]


def adapter_loaded(site: SiteConfig, error: str | None) -> list[Check]:
    if error:
        return [
            Check(
                "adapter",
                "Scheduler adapter",
                "fail",
                error,
                f"install the adapter for '{site.scheduler.type}', or check scheduler.type",
            )
        ]
    infos = {i.name: i for i in plugins.discover("hpcnav.adapters")}
    info = infos.get(site.scheduler.type)
    where = f" from {info.distribution} {info.version}" if info and info.distribution else ""
    return [
        Check(
            "adapter", "Scheduler adapter", "pass", f"'{site.scheduler.type}' (plugin API 1){where}"
        )
    ]


def local_plugins() -> list[Check]:
    """Enabled local plugins (WP2.7): one whose file changed since its approval isn't loaded."""
    from hpcnav import localplugins

    rows = localplugins.enabled()
    if not rows:
        return []
    states = {r["name"]: localplugins.state(r) for r in rows}
    bad = {n: s for n, s in states.items() if s != "ok"}
    if bad:
        return [
            Check(
                "local-plugins",
                "Local plugins",
                "warn",
                "; ".join(
                    f"{n} is {s} since its approval, so it isn't loaded" for n, s in bad.items()
                ),
                "approve it again (hpcnav plugins enable NAME), or disable it",
            )
        ]
    return [Check("local-plugins", "Local plugins", "pass", f"enabled: {', '.join(states)}")]


def check_connection(ctx: DoctorContext) -> Check | None:
    conn = ctx.adapter.connection if ctx.adapter is not None else None  # type: ignore[attr-defined]
    if not isinstance(conn, SshConnection):
        return None  # local commands need no connection step
    if conn.is_connected():
        return Check("connection", "Connection", "pass", conn.describe())
    return Check(
        "connection",
        "Connection",
        "fail",
        f"not connected to {conn.host}",
        "connect in your own terminal (it may ask for your password or MFA code): "
        f"{conn.connect_command()}",
    )


check_connection.title = "Connection"  # type: ignore[attr-defined]


def check_scheduler_version(ctx: DoctorContext) -> Check:
    assert ctx.adapter is not None
    try:
        version = ctx.adapter.version()
    except CommandNotFound as exc:
        return Check("scheduler-cli", "Scheduler command", "fail", str(exc), exc.fix)
    except AdapterError as exc:
        return Check("scheduler-version", "Scheduler version", "fail", str(exc))
    ctx.version = version
    warning = getattr(ctx.adapter, "version_warning", None)
    dialect = getattr(getattr(ctx.adapter, "dialect", None), "name", None)
    detail = f"{version}" + (f" (dialect {dialect})" if dialect else "")
    if getattr(ctx.adapter, "adapted_locally", False):
        detail += ", adapted locally"
    if warning:
        return Check(
            "scheduler-version",
            "Scheduler version",
            "warn",
            f"{detail}: {warning}; reading works, submitting and stopping are off until a "
            "dialect for this version is approved",
            ASK,
        )
    return Check("scheduler-version", "Scheduler version", "pass", detail)


check_scheduler_version.title = "Scheduler version"  # type: ignore[attr-defined]


def check_access(ctx: DoctorContext) -> Check | None:
    """A real call: a cached sign-in can answer some commands while the cluster is unreachable."""
    assert ctx.adapter is not None
    probe = getattr(ctx.adapter, "check_access", None)
    if probe is not None:
        message = probe()
    elif ctx.adapter.capabilities.can_list:
        message = f"{len(ctx.adapter.list_jobs())} jobs visible"
    else:
        return None
    return Check("access", "Signed in and reachable", "pass", message)


check_access.title = "Signed in and reachable"  # type: ignore[attr-defined]


def check_cluster_changes(ctx: DoctorContext) -> Check | None:
    """Reads the jobs and says what the dialect didn't understand (WP2.7)."""
    assert ctx.adapter is not None
    drift = getattr(ctx.adapter, "drift", None)
    if drift is None:
        return None
    n = None
    if ctx.adapter.capabilities.can_list:
        with contextlib.suppress(AdapterError):  # an unexplained failure is in the drift log
            n = len(ctx.adapter.list_jobs())
    found = drift.take()
    ctx.facts["drift"] = found
    words = drift_words({k: v for k, v in found.items() if k != "version"})
    if words:
        return Check(
            "cluster-changes",
            "Cluster changes",
            "warn",
            "; ".join(words),
            ASK,
        )
    read = f"{n} jobs read" if n is not None else "nothing read"
    return Check(
        "cluster-changes", "Cluster changes", "pass", f"every field and state understood ({read})"
    )


check_cluster_changes.title = "Cluster changes"  # type: ignore[attr-defined]


def check_pack(ctx: DoctorContext) -> list[Check]:
    """The site pack's checks written as data: a read-only command and the answer expected."""
    out = []
    conn = getattr(ctx.adapter, "connection", None)
    values = {"project": (ctx.site.scheduler.projects or [""])[0]}
    for c in ctx.pack.active_checks():
        if conn is None:
            break
        argv = [part.format(**values) for part in c.command]
        why_not = safe.refusal(c.command, active_blocked(ctx.pack))
        if why_not:  # a check only reads: one that would act is never run
            out.append(
                Check(
                    c.id,
                    c.title,
                    "fail",
                    f"not run: {why_not}",
                    "change the check in the site pack",
                )
            )
            continue
        try:
            result = conn.run(argv, timeout=ctx.remaining())
        except CommandNotFound as exc:
            out.append(Check(c.id, c.title, "fail", str(exc), exc.fix))
            continue
        ok = (c.expect.returncode is None or result.returncode == c.expect.returncode) and (
            c.expect.stdout_contains is None or c.expect.stdout_contains in result.stdout
        )
        out.append(
            Check(
                c.id,
                c.title,
                "pass" if ok else "fail",
                "as expected"
                if ok
                else (result.stderr or result.stdout).strip()[:200]
                or f"exit code {result.returncode}",
                None if ok else c.fix,
            )
        )
    return out


def check_environments(ctx: DoctorContext) -> list[Check]:
    """Registered environments, and whether each was checked against the current driver.

    The check itself runs inside the cluster (``python -m hpcnav_job.envcheck`` in a free CPU
    job); this reports its latest result, from the store."""
    registered = envs.list_envs(ctx.site.site)
    driver = ctx.site.runtime.driver
    if not registered:
        return [Check("environments", "Environments", "pass", "none registered", None)]
    out = []
    for env in registered:
        cid = f"env:{env.name}"
        last = envs.last_result(ctx.site.site, env.name)
        run = envs.check_command(env, driver)
        if last is None:
            out.append(
                Check(
                    cid,
                    f"Environment {env.name}",
                    "warn",
                    "never checked against this driver",
                    f"in a free CPU job, run: {run}",
                )
            )
            continue
        age = (datetime.now(UTC) - last.time).days
        status = last.payload.get("status", "warn")
        message = f"{last.payload.get('message') or status} (checked {age} days ago)"
        if status == "pass" and age > ENV_RECHECK_DAYS:
            out.append(
                Check(
                    cid,
                    f"Environment {env.name}",
                    "warn",
                    message,
                    f"check it again after platform updates: {run}",
                )
            )
        else:
            out.append(
                Check(
                    cid,
                    f"Environment {env.name}",
                    status,
                    message,
                    last.payload.get("fix") or (None if status == "pass" else run),
                )
            )
    return out


def storage(site: SiteConfig, measured: dict[str, Any], *, fresh: bool) -> list[Check]:
    """The project's storage, from a measurement by a free CPU job (``hpcnav space``, the
    collector daily, or ``hpcnav doctor --storage`` now): mounted where the site config says,
    the researcher's folder there, and room left."""
    from hpcnav.mover import size_words

    when = measured.get("measured_at")
    age = None
    with contextlib.suppress(ValueError, TypeError):
        age = (datetime.now(UTC) - datetime.fromisoformat(str(when).replace("Z", "+00:00"))).days
    note = "measured just now" if fresh else f"measured {age} days ago" if age else "measured today"
    if age is not None and age >= SPACE_OLD_DAYS and not fresh:
        note += "; hpcnav doctor --storage measures again"
    st = site.storage
    out: list[Check] = []
    mount = measured.get("mount")
    check = f"in a free CPU job: df -kP {mount}" if mount else None
    if mount and measured.get("mounted") is False:
        out.append(
            Check(
                "storage-mounted",
                "Storage in jobs",
                "fail",
                f"in a job, {mount} isn't a file system of its own (df puts it under another "
                f"mount), so it may not be the project's storage ({st.claim or 'no claim'}); "
                f"{note}",
                "check storage.claim and storage.mount in your site config",
                evidence=f"df: {measured.get('mount_df') or 'no line'}",
                check=check,
            )
        )
        return out
    if mount and measured.get("mounted") is None and "mounted" in measured:
        out.append(
            Check(
                "storage-mounted",
                "Storage in jobs",
                "warn",
                f"couldn't confirm that {mount} is the project's storage in a job: df gave no "
                f"usable line for it; {note}",
                evidence="df printed nothing for the mount",
                check=check,
            )
        )
        return out
    if measured.get("folder_missing"):
        out.append(
            Check(
                "storage-mounted",
                "Storage in jobs",
                "fail",
                f"your folder {measured.get('root')} isn't on the storage ({note})",
                "make it from a workspace, or correct storage.workdir in your site config",
            )
        )
        return out
    if mount:
        out.append(
            Check(
                "storage-mounted",
                "Storage in jobs",
                "pass",
                f"{st.claim or 'the storage'} is mounted at {mount} in a job, with your folder "
                f"there ({note})",
            )
        )
    free, total = measured.get("free_bytes"), measured.get("total_bytes")
    if free is None or not total:
        return out
    pct = 100 * free / total
    status: Status = "fail" if pct < SPACE_FAIL_PCT else "warn" if pct < SPACE_WARN_PCT else "pass"
    out.append(
        Check(
            "storage-space",
            "Free space",
            status,
            f"{size_words(free)} free of {size_words(total)} ({pct:.0f} %; {note})",
            None
            if status == "pass"
            else "free some space (hpcnav space lists the largest folders), or ask for more",
        )
    )
    return out
