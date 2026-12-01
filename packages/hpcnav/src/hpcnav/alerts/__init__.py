"""Alerts (WP2.4): the design's default triggers, checked on each collector round.

One open alert per (rule, subject): it opens when the condition first holds long enough, stays
open while it holds, and closes when it clears, so a problem makes one message, not one per
poll. Opening one writes an ``alert.sent`` event for the in-app list, and one for browser
notifications when the researcher turned them on and it isn't their quiet hours. Each alert
links to the page that explains it.

Most triggers are the "Needs your attention" items (``SiteView.attention``), so the list and
the alerts never disagree; the rest are approvals waiting, maintenance coming while a running
job has no checkpoint, the allocation running out, an allocation round closing (the dates are
in the site pack's ``access.md``), transfers that failed (WP2.3), and a cluster that changed in
a way HPC Navigator doesn't know yet (WP2.7: a new scheduler version, fields or states it can't
read, errors it can't explain), with the way to adapt. With advice off
(record-only mode), the efficiency alerts are not raised, as the verdicts aren't shown.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from hpcnav.events import format_time, new
from hpcnav.queries import JobView, SiteView, load_prefs
from hpcnav.states import State
from hpcnav.store import Store

ALLOCATION_EVERY_S = 3600
"""The allocation forecast reads every job's GPU-hours: once an hour is plenty."""
MAINTENANCE_S = 48 * 3600
ALLOCATION_WARN_DAYS = 28
ENDED_S = 24 * 3600


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    """How the Settings page names it."""
    min_age_s: float = 0
    """The condition must hold this long before the alert opens."""
    advice: bool = False
    """An efficiency verdict: not raised in record-only mode."""


RULES = [
    Rule("crash_loop", "A job restarts after a crash (from the second restart)"),
    Rule("guard", "A guard inside a job stopped it (crash loop, time cap, idle GPU)"),
    Rule("stuck_start", "A job is stuck starting for more than 3 minutes"),
    Rule("job_ended", "A job finished or failed"),
    Rule("gpu_idle", "A job's GPU is idle for 30 minutes", min_age_s=1800, advice=True),
    Rule(
        "low_efficiency",
        "Low GPU efficiency for 20 minutes, after a job's first 10",
        min_age_s=1200,
        advice=True,
    ),
    Rule("stale_checkpoint", "A running job's last checkpoint is old"),
    Rule("approval_waiting", "A request waits for your approval"),
    Rule("maintenance_risk", "Maintenance within 48 hours while a running job has no checkpoint"),
    Rule("allocation_low", "Your allocation runs out within 4 weeks at this rate"),
    Rule("allocation_round", "An allocation round closes within 4 weeks"),
    Rule("transfer_failed", "A data transfer failed or its checksums don't match"),
    Rule("transfer_ready", "A queued transfer is ready for your steps (its job finished)"),
    Rule("cluster_changed", "The cluster changed in a way HPC Navigator doesn't know yet"),
]
BY_ID = {r.id: r for r in RULES}
LOW_EFFICIENCY_GRACE_S = 600


class AlertPrefs(BaseModel):
    """The researcher's choices, kept with the other preferences."""

    model_config = ConfigDict(extra="forbid")

    off: list[str] = Field(default_factory=list)
    """Rules turned off."""
    browser: bool = False
    """Browser notifications (while a dashboard page is open)."""
    quiet_from: str | None = None
    """Quiet hours, local time, "22:00"; no browser notifications from then..."""
    quiet_to: str | None = None
    """... until then, "07:00"."""

    def quiet(self, now: datetime) -> bool:
        start, end = _hhmm(self.quiet_from), _hhmm(self.quiet_to)
        if start is None or end is None or start == end:
            return False
        t = now.astimezone().time()
        return start <= t < end if start < end else (t >= start or t < end)


ALERT_PREFS_KEY = "alert_prefs"


def load_alert_prefs(store: Store) -> AlertPrefs:
    try:
        return AlertPrefs.model_validate(store.get_setting(ALERT_PREFS_KEY, {}) or {})
    except ValidationError:
        return AlertPrefs()


def save_alert_prefs(store: Store, **changes: Any) -> AlertPrefs:
    data = load_alert_prefs(store).model_dump() | {
        k: v for k, v in changes.items() if v is not None
    }
    unknown = sorted(set(data["off"]) - set(BY_ID))
    if unknown:
        raise ValueError(f"unknown alert rules: {', '.join(unknown)}")
    for key in ("quiet_from", "quiet_to"):
        if data[key] == "":
            data[key] = None
        elif data[key] is not None and _hhmm(data[key]) is None:
            raise ValueError(f"{key} must be a time such as 22:00")
    prefs = AlertPrefs.model_validate(data)
    store.set_setting(ALERT_PREFS_KEY, prefs.model_dump())
    return prefs


@dataclass
class Candidate:
    rule: str
    subject: str
    title: str
    severity: str
    link: str
    since: datetime | None = None
    """When the condition began, if known (for ``min_age_s``)."""
    gpu_hours: float = 0.0


def evaluate(view: SiteView, *, advice: bool) -> tuple[list[Candidate], set[str]]:
    """The conditions that hold now at this site, and the rules checked this time (a rule not
    checked keeps its open alerts as they are)."""
    store, now, site = view.store, view.now(), view.site.site
    checked = {r.id for r in RULES} - {"allocation_low"}
    out: list[Candidate] = []
    views = view.jobs()
    for item in view.attention(views, advice=advice):
        rule = {
            "stuck_starting": "stuck_start",
            "crash_loop": "crash_loop",
            "failed": "job_ended",
            "guard": "guard",
            "low_efficiency": "low_efficiency",
            "idle_workspace": "gpu_idle",
            "stale_checkpoint": "stale_checkpoint",
        }[item["kind"]]
        job = next((v for v in views if v.job.id == item["job_id"]), None)
        if rule == "low_efficiency" and job and (job.verdict or {}).get("verdict") == "idle":
            rule = "gpu_idle"
        if rule == "crash_loop" and job is not None and job.job.restarts < 2:
            continue
        if rule == "low_efficiency" and job is not None and not _past_grace(job, now):
            continue
        severity = "bad" if rule in ("stuck_start", "crash_loop", "guard", "job_ended") else "warn"
        out.append(
            Candidate(
                rule=rule,
                subject=item["job_id"],
                title=f"{item['name']}: {item['title']}",
                severity=severity,
                link=_job_link(site, item["job_id"]),
                since=_since(job, rule, store),
                gpu_hours=float(item["gpu_hours_at_stake"]),
            )
        )
    for v in views:
        j = v.job
        if (
            j.state is State.FINISHED
            and j.ended_at
            and (now - j.ended_at).total_seconds() < ENDED_S
        ):
            out.append(
                Candidate("job_ended", j.id, f"{j.name} finished", "info", _job_link(site, j.id))
            )
    out += _maintenance(view, views)
    out += _rounds(view, now)
    out += _approvals(store, site)
    out += _transfers(store, site, now)
    out += _cluster(store, view)
    due = _due(store, f"alerts.allocation.{site}", now)
    if due:
        checked.add("allocation_low")
        out += _allocation(view, now)
    return out, checked


def _past_grace(v: JobView, now: datetime) -> bool:
    started = v.job.started_at
    return started is not None and (now - started).total_seconds() >= LOW_EFFICIENCY_GRACE_S


def _since(v: JobView | None, rule: str, store: Store) -> datetime | None:
    """When an efficiency verdict began: the oldest stored verdict of the same kind in the
    unbroken run up to now."""
    if v is None or rule not in ("gpu_idle", "low_efficiency"):
        return None
    current = (v.verdict or {}).get("verdict")
    since = None
    for e in reversed(store.events(site=v.job.site, kind="job.verdict", subject_id=v.job.id)):
        if e.payload.get("verdict") != current:
            break
        since = e.time
    return since


def _maintenance(view: SiteView, views: Iterable[JobView]) -> list[Candidate]:
    out = []
    now = view.now()
    for v in views:
        if v.job.state not in (State.RUNNING, State.RESTARTING) or not v.job.resources.gpu:
            continue
        safety = view.safe_for_maintenance(v)
        starts = _time((safety.get("notice") or {}).get("starts"))
        if (
            safety.get("safe") is False
            and starts
            and (starts - now).total_seconds() < MAINTENANCE_S
        ):
            out.append(
                Candidate(
                    "maintenance_risk",
                    v.job.id,
                    f"{v.job.name} has no checkpoint, and maintenance starts "
                    f"{starts:%a %d %b %H:%M} UTC",
                    "warn",
                    _job_link(view.site.site, v.job.id),
                )
            )
    return out


def _rounds(view: SiteView, now: datetime) -> list[Candidate]:
    """Rounds from the site pack's access page (only from sources that may drive behaviour)."""
    from hpcnav.site import SiteError, site_pack

    try:
        page = site_pack(view.site.site).access
    except SiteError:
        return []
    if page is None:
        return []
    return [
        Candidate(
            "allocation_round",
            r.id,
            f"{r.name} at {view.site.display_name} closes on {r.closes:%d %b %Y}",
            "warn",
            "/status",
        )
        for r in page.rounds_closing(now.date(), ALLOCATION_WARN_DAYS)
    ]


def _approvals(store: Store, site: str) -> list[Candidate]:
    from hpcnav.actions import requests

    return [
        Candidate(
            "approval_waiting",
            f"request:{r['id']}",
            f"Waiting for your approval: {r['summary']}",
            "warn",
            "/",
            gpu_hours=float(r["gpu_hours"]),
        )
        for r in requests(store, site=site)
    ]


def _transfers(store: Store, site: str, now: datetime) -> list[Candidate]:
    out = []
    for e in store.events(site=site, kind="transfer.done", since=now - timedelta(days=1)):
        p = e.payload
        if p.get("checksum") == "mismatch" or e.severity in ("warning", "error"):
            words = "its checksums don't match" if p.get("checksum") == "mismatch" else "it failed"
            out.append(
                Candidate(
                    "transfer_failed",
                    str(p.get("transfer_id")),
                    f"Transfer {p.get('transfer_id')}: {words}",
                    "bad",
                    "/data",
                )
            )
    for t in store.transfers(site=site):
        after = (t["plan"].get("after") or {}).get("name")
        result = t.get("result") or {}
        if t["state"] == "started" and after:
            out.append(
                Candidate(
                    "transfer_ready",
                    str(t["id"]),
                    f"Transfer {t['id']} is ready: {after} finished, so the copy is yours to run",
                    "warn",
                    "/data",
                )
            )
        recent = (_time(t["updated_at"]) or now) > now - timedelta(days=1)
        if t["state"] == "planned" and result.get("not_started") and recent:
            out.append(
                Candidate(
                    "transfer_failed",
                    str(t["id"]),
                    f"Transfer {t['id']} was {result.get('words')}",
                    "bad",
                    "/data",
                )
            )
    return out


def _cluster(store: Store, view: SiteView) -> list[Candidate]:
    from hpcnav import adapt

    title = adapt.drift_title(adapt.current(store, view.site.site), view.site.display_name)
    if not title:
        return []
    return [
        Candidate(
            "cluster_changed",
            "cluster",
            f"{title}. To adapt, {adapt.ASK}",
            "warn",
            f"/status#changes-{view.site.site}",
        )
    ]


def _allocation(view: SiteView, now: datetime) -> list[Candidate]:
    try:
        a = view.allocation()
    except Exception:  # a forecast that can't be made raises no alert
        return []
    runs_out = a.get("runs_out")
    if not runs_out:
        return []
    days = (datetime.fromisoformat(runs_out).replace(tzinfo=UTC) - now).total_seconds() / 86400
    if days > ALLOCATION_WARN_DAYS:
        return []
    return [
        Candidate(
            "allocation_low",
            "allocation",
            f"At this rate your allocation at {view.site.display_name} runs out on {runs_out}",
            "warn",
            "/",
        )
    ]


# Opening and closing


def update(
    view: SiteView,
    *,
    now: datetime | None = None,
    evaluated: tuple[list[Candidate], set[str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check the rules at one site and bring its alerts up to date: returns (opened, closed)."""
    store = view.store
    now = now or view.now()
    site = view.site.site
    advice = load_prefs(store).advice
    prefs = load_alert_prefs(store)
    candidates, checked = evaluated or evaluate(view, advice=advice)
    wanted = {
        (c.rule, c.subject): c
        for c in candidates
        if c.rule not in prefs.off and (advice or not BY_ID[c.rule].advice)
    }
    open_rows = {(r["rule"], r["subject"]): r for r in store.alerts(site=site, open_only=True)}
    opened, closed = [], []
    for key, row in open_rows.items():
        if key not in wanted and row["rule"] in checked:
            store.close_alert(row["id"], format_time(now))
            closed.append(row)
    for key, c in wanted.items():
        found = open_rows.get(key)
        first = c.since or (_time(found["first_seen"]) if found else None) or now
        if found is None:
            row = store.add_alert(
                {
                    "site": site,
                    "rule": c.rule,
                    "subject": c.subject,
                    "first_seen": format_time(first),
                    "title": c.title,
                    "severity": c.severity,
                    "link": c.link,
                    "gpu_hours": c.gpu_hours,
                }
            )
        else:
            row = found
            store.refresh_alert(row["id"], c.title, c.gpu_hours)
        if row["opened_at"] is None and (now - first).total_seconds() >= BY_ID[c.rule].min_age_s:
            store.mark_alert_opened(row["id"], format_time(now))
            row = {**row, "opened_at": format_time(now), "title": c.title}
            _sent(store, site, row, "in-app")
            if prefs.browser and not prefs.quiet(now):
                _sent(store, site, row, "browser")
            opened.append(row)
    return opened, closed


def _sent(store: Store, site: str, row: dict[str, Any], channel: str) -> None:
    store.add(
        new(
            "alert.sent",
            site=site,
            source="alerts",
            severity="warning" if row["severity"] in ("warn", "bad") else "info",
            payload={
                "rule": row["rule"],
                "channel": channel,
                "subject": row["subject"],
                "alert_id": row["id"],
                "title": row["title"],
                "link": row["link"],
                "severity": row["severity"],
            },
        )
    )


def shown(store: Store, sites: Iterable[str], *, closed_days: float = 1) -> list[dict[str, Any]]:
    """Open alerts (those past their wait): approvals first, then by severity, newest first;
    then the ones closed in the last day."""
    names = set(sites)
    since = datetime.now(UTC) - timedelta(days=closed_days)
    rows = [
        r
        for r in store.alerts()
        if r["site"] in names
        and r["opened_at"] is not None
        and (r["closed_at"] is None or _time(r["closed_at"]) >= since)  # type: ignore[operator]
    ]
    for r in rows:
        r["rule_name"] = BY_ID[r["rule"]].name if r["rule"] in BY_ID else r["rule"]
    rank = {"bad": 0, "warn": 1, "info": 2}
    rows.sort(key=lambda r: str(r["opened_at"]), reverse=True)
    rows.sort(
        key=lambda r: (
            r["closed_at"] is not None,
            r["rule"] != "approval_waiting",  # a decision first
            rank.get(r["severity"], 3),
        )
    )
    return rows


def _due(store: Store, key: str, now: datetime) -> bool:
    last = store.get_setting(key)
    if last is not None and now.timestamp() - float(last) < ALLOCATION_EVERY_S:
        return False
    store.set_setting(key, now.timestamp())
    return True


def _job_link(site: str, job_id: str) -> str:
    from urllib.parse import quote

    return f"/jobs/{quote(site, safe='')}/{quote(job_id, safe='')}"


def _hhmm(text: str | None) -> time | None:
    if not text:
        return None
    try:
        h, m = text.split(":")
        return time(int(h), int(m))
    except ValueError:
        return None


def _time(text: Any) -> datetime | None:
    if not text:
        return None
    if isinstance(text, datetime):
        return text
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


__all__ = [
    "RULES",
    "AlertPrefs",
    "Candidate",
    "Rule",
    "evaluate",
    "load_alert_prefs",
    "save_alert_prefs",
    "shown",
    "update",
]
