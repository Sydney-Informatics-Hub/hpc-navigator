"""``hpcnav doctor`` (WP1.6): is everything in place to use this cluster? No GPU, under 30 s.

Each check says pass, warn or fail, with a one-line fix. Core checks run for every configured
site; the site adds its own from its pack (``pack/checks.yaml``, written as data) and its
``hooks.py`` (``doctor_checks(ctx)``). A check whose prerequisite failed is skipped, and the
report says so instead of failing the same way several times. Every result can be stored as a
``check.result`` event, so the dashboard shows the latest run.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal

from hpcnav.adapters.base import NotSupported, SchedulerAdapter
from hpcnav.connect import ConnectError, ConnectFirst
from hpcnav.dialects import dialect_command
from hpcnav.events import Event, new
from hpcnav.site.config import SiteConfig
from hpcnav.site.pack import Pack

if TYPE_CHECKING:
    from hpcnav.site import ConfiguredSite
    from hpcnav.store import Store

Status = Literal["pass", "warn", "fail"]
BUDGET_S = 30.0
STALE_AFTER_DAYS = 183


@dataclass
class Check:
    id: str
    title: str
    status: Status
    message: str
    fix: str | None = None
    duration_s: float = 0.0
    evidence: str | None = None
    """What the result rests on: the output read, briefly."""
    check: str | None = None
    """A read-only command the agent or researcher can run to check the result themselves."""


@dataclass
class SiteReport:
    site: str
    display_name: str
    trust: str
    checks: list[Check] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    drift: dict[str, Any] | None = None
    """What the adapter met that its dialect doesn't know (WP2.7), for the store."""

    @property
    def worst(self) -> Status:
        statuses = {c.status for c in self.checks}
        return "fail" if "fail" in statuses else "warn" if "warn" in statuses else "pass"


@dataclass
class Report:
    sites: list[SiteReport]

    @property
    def exit_code(self) -> int:
        worst = {s.worst for s in self.sites}
        return 2 if "fail" in worst else 1 if "warn" in worst else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "exit_code": self.exit_code,
            "sites": [
                {
                    **{k: v for k, v in asdict(s).items() if k not in ("checks", "drift")},
                    "worst": s.worst,
                    "checks": [asdict(c) for c in s.checks],
                }
                for s in self.sites
            ],
        }


@dataclass
class DoctorContext:
    """What a check may use. Site hooks receive this too."""

    site: SiteConfig
    adapter: SchedulerAdapter | None
    pack: Pack
    deadline: float
    version: str | None = None
    facts: dict[str, Any] = field(default_factory=dict)
    """Results earlier checks leave for later ones (for example the detected version)."""

    def remaining(self, cap: float = 20.0) -> float:
        return max(1.0, min(cap, self.deadline - time.monotonic()))


CheckFn = Callable[[DoctorContext], Check | Sequence[Check] | None]
Storage = Callable[[SiteConfig, SchedulerAdapter], "tuple[dict[str, Any] | None, bool]"]
"""The site's storage measurement and whether it was just taken: the last one stored, or a
new one (a free CPU job, ``hpcnav doctor --storage``). It may raise to say it couldn't."""


def trust_label(
    site: SiteConfig, detected: str | None, today: date | None = None
) -> tuple[str, str]:
    """(label, explanation). ``stale`` is worked out: verified too long ago, or verified on a
    different platform version than the one detected now (§5B.5)."""
    t = site.trust
    if t.label != "verified" or t.verified is None:
        words = {"draft": "not reviewed by a person yet", "community": "reviewed; tests pass"}
        return t.label, words.get(t.label, "verified label without a record")
    today = today or datetime.now(UTC).date()
    age = (today - t.verified.date).days
    if age > STALE_AFTER_DAYS:
        return "stale", f"verified {t.verified.date} by {t.verified.by}, over 6 months ago"
    then = re.search(r"\d+\.\d+", t.verified.platform)
    now = re.search(r"\d+\.\d+", detected or "")
    if then and now and then.group(0) != now.group(0):
        return "stale", f"verified on {t.verified.platform}; the platform is now {now.group(0)}"
    return "verified", f"verified {t.verified.date} by {t.verified.by} on {t.verified.platform}"


def _timed(fn: CheckFn, ctx: DoctorContext) -> list[Check]:
    started = time.monotonic()
    try:
        out = fn(ctx)
    except ConnectFirst as exc:
        out = Check(_id(fn), _title(fn), "fail", str(exc), exc.fix, evidence=str(exc)[:300])
    except ConnectError as exc:
        out = Check(_id(fn), _title(fn), "fail", str(exc), exc.fix, evidence=str(exc)[:300])
    except NotSupported:
        out = None
    except Exception as exc:  # a broken check must not stop the others
        out = Check(_id(fn), _title(fn), "fail", f"the check itself failed: {exc}")
    checks = [] if out is None else [out] if isinstance(out, Check) else list(out)
    for c in checks:
        c.duration_s = round(time.monotonic() - started, 2)
        if c.status != "pass" and c.check is None and c.id in CHECK_COMMANDS:
            c.check = dialect_command(ctx.adapter, CHECK_COMMANDS[c.id])
    return checks


CHECK_COMMANDS = {
    "scheduler-cli": "version",
    "scheduler-version": "version",
    "access": "projects",
    "cluster-changes": "projects",
}
"""For a check that didn't pass: the dialect command (by its key) that shows the same fact."""


def _id(fn: CheckFn) -> str:
    return getattr(fn, "check_id", fn.__name__.removeprefix("check_").replace("_", "-"))


def _title(fn: CheckFn) -> str:
    return getattr(fn, "title", _id(fn).replace("-", " ").capitalize())


def run_site(
    site: SiteConfig,
    *,
    adapter: SchedulerAdapter | None,
    adapter_error: str | None,
    pack: Pack,
    hooks_checks: Callable[[DoctorContext], Any] | None = None,
    hooks_error: str | None = None,
    config_warnings: Sequence[str] = (),
    budget_s: float = BUDGET_S,
    storage: Storage | None = None,
) -> SiteReport:
    from hpcnav.doctor import checks as core

    ctx = DoctorContext(site=site, adapter=adapter, pack=pack, deadline=time.monotonic() + budget_s)
    report = SiteReport(site.site, site.display_name, site.trust.label)
    report.checks += core.config(site, config_warnings)
    report.checks += core.adapter_loaded(site, adapter_error)
    report.checks += core.local_plugins()
    if hooks_error:
        report.checks.append(Check("site-hooks", "Site hooks", "fail", hooks_error))
    if adapter is None:
        report.skipped.append("everything that needs the scheduler adapter")
        return _finish(report, ctx)

    gate: list[CheckFn] = [core.check_connection, core.check_scheduler_version, core.check_access]
    for fn in gate:
        results = _timed(fn, ctx)
        report.checks += results
        if any(c.status == "fail" for c in results):
            report.skipped.append(f"the checks after '{results[0].title}', until it passes")
            return _finish(report, ctx)
    for fn in (core.check_cluster_changes, core.check_pack, core.check_environments):
        report.checks += _timed(fn, ctx)
    if hooks_checks is not None:
        report.checks += _timed(hooks_checks, ctx)
    if storage is not None and (site.storage.workdir or site.storage.mount):
        _storage(report, ctx, storage, adapter)
    return _finish(report, ctx)


def _storage(
    report: SiteReport, ctx: DoctorContext, storage: Storage, adapter: SchedulerAdapter
) -> None:
    from hpcnav.doctor import checks as core

    started = time.monotonic()
    try:
        measured, fresh = storage(ctx.site, adapter)
    except Exception as exc:  # the measurement is a check of its own: it failed
        report.checks.append(
            Check("storage-mounted", "Storage in jobs", "fail", f"not measured: {exc}")
        )
        return
    if measured is None:
        report.skipped.append(
            "the storage checks: not measured yet (hpcnav doctor --storage, a free CPU job)"
        )
        return
    for c in core.storage(ctx.site, measured, fresh=fresh):
        c.duration_s = round(time.monotonic() - started, 2)
        report.checks.append(c)


def _finish(report: SiteReport, ctx: DoctorContext) -> SiteReport:
    label, why = trust_label(ctx.site, ctx.version)
    if getattr(ctx.adapter, "adapted_locally", False):
        why += f"; dialect {ctx.adapter.dialect.name} adapted locally (hpcnav adapt list)"  # type: ignore[union-attr]
    report.drift = ctx.facts.get("drift")
    report.trust = label
    report.checks.insert(
        0, Check("trust", "Trust label", "warn" if label == "stale" else "pass", f"{label}: {why}")
    )
    return report


def result_events(report: SiteReport) -> list[Event]:
    return [
        new(
            "check.result",
            site=report.site,
            source="doctor",
            subject={"type": "check", "name": c.id},
            severity="warning"
            if c.status == "fail"
            else "notice"
            if c.status == "warn"
            else "info",
            payload={
                "check": c.id,
                "status": c.status,
                "message": c.message,
                "fix": c.fix,
                "evidence": c.evidence,
                "check_command": c.check,
            },
        )
        for c in report.checks
    ]


def run_configured(
    entries: Sequence[ConfiguredSite],
    *,
    open_adapter: Callable[[SiteConfig], SchedulerAdapter],
    storage: Storage | None = None,
) -> Report:
    """Run every check for these configured sites (a broken config is a failed check)."""
    from hpcnav.plugins import PluginError
    from hpcnav.site import SiteError, site_hooks, site_pack

    reports = []
    for entry in entries:
        if entry.config is None:
            reports.append(
                SiteReport(
                    entry.name,
                    entry.name,
                    "?",
                    [
                        Check(
                            "site-config",
                            "Site config",
                            "fail",
                            "; ".join(entry.errors),
                            f"fix {entry.path}",
                        )
                    ],
                )
            )
            continue
        cfg = entry.config
        adapter, adapter_error = None, None
        try:
            adapter = open_adapter(cfg)
        except Exception as exc:  # reported as a failed check
            adapter_error = str(exc)
        try:
            pack = site_pack(cfg.site)
        except SiteError as exc:
            pack, adapter_error = Pack(), adapter_error or str(exc)
        hooks_fn, hooks_error = None, None
        try:
            hooks_fn = site_hooks(cfg.site).doctor_checks
        except PluginError as exc:
            hooks_error = str(exc)
        reports.append(
            run_site(
                cfg,
                adapter=adapter,
                adapter_error=adapter_error,
                pack=pack,
                hooks_checks=hooks_fn,
                hooks_error=hooks_error,
                config_warnings=entry.warnings,
                storage=storage,
            )
        )
    return Report(reports)


def latest_results(store: Store, site: str) -> list[Event]:
    """The stored results of the latest doctor run for a site, one per check."""
    latest: dict[str, Event] = {}
    for e in store.events(site=site, kind="check.result"):
        latest[str(e.payload.get("check"))] = e
    if not latest:
        return []
    # one run writes its results within moments; older checks no longer run are dropped
    last = max(e.time for e in latest.values())
    return [e for e in latest.values() if (last - e.time).total_seconds() < 300]


def stored_storage(store: Store) -> Storage:
    """The last measurement kept in the store (fast: no job)."""
    from hpcnav.mover import SPACE_KEY

    def read(site: SiteConfig, _adapter: SchedulerAdapter) -> tuple[dict[str, Any] | None, bool]:
        return store.get_setting(SPACE_KEY.format(site=site.site)), False

    return read


def measured_storage(store: Store) -> Storage:
    """A new measurement now, in a free CPU job, kept for the data view too. Only where the
    site config says CPU-only jobs are free."""
    from hpcnav.jobspec import expand, unexpanded
    from hpcnav.mover import SPACE_KEY, measure_space

    def measure(site: SiteConfig, adapter: SchedulerAdapter) -> tuple[dict[str, Any] | None, bool]:
        if not site.scheduler.free_cpu_jobs:
            raise NotSupported("the site config doesn't say CPU-only check jobs are free")
        st = site.storage
        root = expand(st.workdir or st.mount or "", st.env())
        if unexpanded(root):
            raise NotSupported("storage.workdir isn't filled in")
        mount = expand(st.mount, st.env()) if st.mount else None
        measured = measure_space(adapter, root, mount=mount)
        store.set_setting(SPACE_KEY.format(site=site.site), measured)
        return measured, True

    return measure


__all__ = [
    "BUDGET_S",
    "Check",
    "DoctorContext",
    "Report",
    "SiteReport",
    "Storage",
    "latest_results",
    "measured_storage",
    "result_events",
    "run_configured",
    "run_site",
    "stored_storage",
    "trust_label",
]
