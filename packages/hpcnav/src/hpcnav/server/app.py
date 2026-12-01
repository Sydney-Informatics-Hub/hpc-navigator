"""The dashboard's JSON API (WP1.7), served by ``hpcnav serve`` with the built web pages.

Every answer comes from ``hpcnav.queries``, as the ``hpcnav`` read commands' do, so the page and
an agent's ``--json`` never disagree. Job URLs carry the site (``/api/jobs/{site}/{id}``) and
lists take an optional ``site``, so one server covers all of a researcher's sites (§5A.5).
Writes: HPC Navigator's own settings, a GPU sample ("Check now") and health-check results; and,
from Stage 2 (WP2.2), approving or declining a waiting request and "stop everything my agent
started", through ``hpcnav.actions`` like the commands. Approving here shows the same system
dialog as ``hpcnav approve`` (the server runs on the researcher's own machine in laptop mode),
so a page or a script can't approve by itself. Nothing here deletes anything.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles

from hpcnav import __version__, actions, alerts, domains
from hpcnav.actions import ActionRefused, Confirm, Context, Outcome
from hpcnav.actions import move as move_actions
from hpcnav.adapters.base import AdapterError, NotSupported, SchedulerAdapter
from hpcnav.agents import AgentInfo
from hpcnav.collector import how, last_sync, state_key
from hpcnav.collector.live import TTL_S, Live, Snapshot
from hpcnav.collector.loop import Collector
from hpcnav.connect import ConnectError
from hpcnav.doctor import (
    latest_results,
    result_events,
    run_configured,
    stored_storage,
    trust_label,
)
from hpcnav.envs import list_envs
from hpcnav.events import Event
from hpcnav.mover import SPACE_KEY
from hpcnav.progress import hide_groups
from hpcnav.queries import (
    USAGE_COLUMNS,
    JobView,
    Prefs,
    SiteView,
    activity_feed,
    agent_activity,
    load_prefs,
    save_prefs,
)
from hpcnav.redact import hide_files
from hpcnav.resources import web_pages
from hpcnav.server import models as m
from hpcnav.server.security import LOOPBACK, Guard, new_token
from hpcnav.site import SiteError, configured_sites, resolve_sites, site_pack
from hpcnav.site.config import SiteConfig
from hpcnav.states import State
from hpcnav.store import Store
from hpcnav.verdicts import Assessment

API_VERSION = "1"
STATIC = Path(__file__).parent / "static"
METRIC_POINTS = 1440
AGENT_ACTIONS = 20
WORST = {"pass": 0, "warn": 1, "fail": 2}
# In restricted mode these fields may hold file names or paths
_TEXT_KEYS = frozenset(
    {
        "text",
        "path",
        "paragraph",
        "record_path",
        "command",
        "error",
        "plain",
        "message",
        "title",
        "src",
        "dst",
        "root",
        "words",
        "summary",
        "notes",
    }
)


class ApiError(Exception):
    def __init__(self, status: int, error: str, fix: str | None = None) -> None:
        super().__init__(error)
        self.status, self.error, self.fix = status, error, fix


def create_app(
    *,
    store_path: Path | str | None = None,
    open_adapter: Callable[[SiteConfig], SchedulerAdapter] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    static_dir: Path | None = None,
    ttl_s: float = TTL_S,
    csrf_token: str | None = None,
    hosts: frozenset[str] = LOOPBACK,
    stream_poll_s: float = 2.0,
    stream_heartbeat_s: float = 15.0,
    stream_max_s: float | None = None,
    collect: bool = False,
    confirm: Confirm | None = None,
) -> FastAPI:
    """The app. ``collect`` starts the collector's loop (``hpcnav serve`` does; tests don't).
    ``confirm`` shows the approval dialog (default: the system dialog)."""
    if open_adapter is None:
        from hpcnav.cluster import open_adapter as _open

        open_adapter = _open
    opener = open_adapter
    live = Live(opener, ttl_s=ttl_s, now=now)
    collector = Collector(live, store_path=None if store_path is None else str(store_path), now=now)
    token = csrf_token or new_token()
    approve_dialog = confirm or _system_dialog

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if collect:
            collector.start()
        yield
        collector.stop()

    app = FastAPI(
        title="HPC Navigator",
        version=API_VERSION,
        summary="The researcher dashboard's API. Read-only towards the clusters.",
        docs_url=None,  # the interactive docs load scripts from a CDN, which the CSP forbids
        redoc_url=None,
        openapi_url="/api/openapi.json",
        generate_unique_id_function=lambda route: route.name,
        lifespan=lifespan,
    )
    app.add_middleware(Guard, token=token, hosts=hosts)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse({"error": exc.error, "fix": exc.fix}, status_code=exc.status)

    @contextmanager
    def store() -> Iterator[Store]:
        # one connection per request, opened in the thread that uses it
        with Store(store_path) as s:
            yield s

    def sites(site: str | None) -> tuple[list[SiteConfig], list[str]]:
        errors = [
            f"{c.name}: the site config has errors ({'; '.join(c.errors)}); fix {c.path}"
            for c in configured_sites()
            if c.config is None
        ]
        try:
            return resolve_sites(site), errors
        except SiteError as exc:
            if site is not None:
                raise ApiError(404, str(exc), f"hpcnav site add {site}") from exc
            return [], [*errors, str(exc)]

    def one_site(site: str) -> SiteConfig:
        return sites(site)[0][0]

    def freshness(cfg: SiteConfig, snap: Snapshot) -> m.Freshness:
        return m.Freshness.model_validate(snap.freshness(cfg.site, now()))

    def shown(data: Any, prefs: Prefs) -> Any:
        return _scrub(data) if prefs.restricted else data

    def find(view: SiteView, job_id: str) -> JobView:
        try:
            return view.find(job_id)
        except ConnectError as exc:
            raise ApiError(503, str(exc), exc.fix) from exc
        except (AdapterError, NotSupported) as exc:
            raise ApiError(404, f"No job {job_id!r} on {view.site.display_name}: {exc}") from exc

    def job_out(v: JobView, prefs: Prefs) -> m.Job:
        return m.Job.model_validate(shown(v.to_dict(advice=prefs.advice), prefs))

    def assessment(a: Assessment, prefs: Prefs) -> m.AssessmentOut:
        if a.verdict is None:
            return m.AssessmentOut(verdict=None, reason=a.reason, hidden=False)
        if not prefs.advice:
            return m.AssessmentOut(
                verdict=None, reason="Advice is off (record-only mode)", hidden=True
            )
        v = a.verdict
        return m.AssessmentOut(
            verdict=m.VerdictOut(
                verdict=v.name,
                title=v.title,
                plain=v.plain,
                suggestion=v.suggestion,
                evidence=v.evidence,
                thresholds_version=v.thresholds_version,
            ),
            reason=None,
            hidden=False,
        )

    def trust(cfg: SiteConfig, checks: list[Event]) -> tuple[str, str]:
        for e in checks:  # the latest health check knows the platform version
            if e.payload.get("check") == "trust" and ":" in str(e.payload.get("message")):
                label, why = str(e.payload["message"]).split(":", 1)
                return label, why.strip()
        return trust_label(cfg, None)

    def site_checks(cfg: SiteConfig, s: Store) -> m.SiteChecks:
        results = latest_results(s, cfg.site)
        checks = [
            m.CheckResult(
                check=str(e.payload.get("check")),
                status=e.payload["status"],
                message=e.payload.get("message"),
                fix=e.payload.get("fix"),
                time=e.to_dict()["time"],
            )
            for e in results
        ]
        worst = max((c.status for c in checks), key=WORST.__getitem__, default=None)
        last = max((c.time for c in checks), default=None)
        return m.SiteChecks(
            site=cfg.site,
            display_name=cfg.display_name,
            checked_at=last,
            worst=worst,
            checks=checks,
        )

    def project_usage(view: SiteView) -> m.ProjectUsageList:
        try:
            return m.ProjectUsageList.model_validate(view.project_usage())
        except Exception as exc:  # the adapter couldn't even be opened: said, never a crash
            return m.ProjectUsageList(projects=[], read_at=None, error=str(exc))

    def event_sync(cfg: SiteConfig, s: Store) -> m.EventSync:
        try:
            adapter = live.adapter(cfg)
        except Exception:
            adapter = None
        mode, why = how(cfg, adapter)
        last = last_sync(s, cfg.site) or {}
        state = s.get_setting(state_key(cfg.site), {}) or {}
        return m.EventSync(
            site=cfg.site,
            how=mode,
            why=why,
            synced_at=state.get("last_ok"),
            last_at=last.get("time"),
            ok=last.get("ok"),
            files=int(last.get("files") or 0),
            added=int(last.get("added") or 0),
            more=bool(last.get("more")),
            missing=bool(last.get("missing")),
            job=last.get("job"),
            error=last.get("error"),
            fix=last.get("fix"),
        )

    def next_maintenance(view: SiteView) -> dict[str, Any] | None:
        today = now().date().isoformat()
        for n in view.notices():
            if n.get("type") == "maintenance" and str(n.get("ends") or n.get("starts")) >= today:
                return n
        return None

    # Session and settings

    @app.get("/api/session", response_model=m.Session)
    def session() -> m.Session:
        """Who and what this dashboard covers, and the CSRF token for writes."""
        cfgs, errors = sites(None)
        with store() as s:
            prefs = load_prefs(s)
            info = []
            for cfg in cfgs:
                label, why = trust(cfg, latest_results(s, cfg.site))
                info.append(
                    m.SiteInfo(
                        site=cfg.site,
                        display_name=cfg.display_name,
                        scheduler=cfg.scheduler.type,
                        trust=label,
                        trust_why=why,
                        command_alias=cfg.command_alias,
                    )
                )
        terms: list[m.GlossaryTerm] = []
        problems: list[str] = []
        try:
            on, problems = domains.enabled()
            terms = [
                m.GlossaryTerm(word=t.word, forms=t.forms, definition=t.definition, domain=d.name)
                for d in on
                for t in d.glossary
            ]
        except domains.DomainError as exc:
            problems = [str(exc)]
        return m.Session(
            version=__version__,
            csrf_token=token,
            sites=info,
            multi_site=len(info) > 1,
            advice=prefs.advice,
            restricted=prefs.restricted,
            glossary=terms,
            errors=errors + problems,
        )

    def settings_out(s: Store, prefs: Prefs) -> m.Settings:
        envs = [
            m.EnvironmentOut(site=cfg.site, name=e.name, python=e.python, image=e.image)
            for cfg in sites(None)[0]
            for e in list_envs(cfg.site, s)
        ]
        ap = alerts.load_alert_prefs(s)
        return m.Settings(
            advice=prefs.advice,
            restricted=prefs.restricted,
            environments=envs,
            alerts=m.AlertSettings(
                rules=[
                    m.AlertRule(id=r.id, name=r.name, on=r.id not in ap.off) for r in alerts.RULES
                ],
                browser=ap.browser,
                quiet_from=ap.quiet_from,
                quiet_to=ap.quiet_to,
            ),
            domains=domains_out(),
        )

    def domains_out() -> list[m.DomainOut]:
        try:
            chosen = domains.chosen()
        except domains.DomainError:
            chosen = []
        suggested = domains.suggested(sites(None)[0])
        out = []
        for name in domains.available():
            try:
                d = domains.load(name)
            except domains.DomainError:
                continue
            out.append(
                m.DomainOut(
                    name=name,
                    title=d.info.title,
                    about=d.info.about,
                    on=name in chosen,
                    suggested=name in suggested,
                )
            )
        return out

    @app.get("/api/settings", response_model=m.Settings)
    def get_settings() -> m.Settings:
        with store() as s:
            return settings_out(s, load_prefs(s))

    @app.put("/api/settings", response_model=m.Settings)
    def put_settings(change: m.SettingsChange) -> m.Settings:
        """Turn advice (verdicts and suggestions) or restricted-project mode on or off, and
        choose alerts: which rules, browser notifications and quiet hours, and which domain
        packs are on."""
        with store() as s:
            prefs = save_prefs(s, advice=change.advice, restricted=change.restricted)
            try:
                alerts.save_alert_prefs(
                    s,
                    off=change.alert_rules_off,
                    browser=change.browser_alerts,
                    quiet_from=change.quiet_from,
                    quiet_to=change.quiet_to,
                )
            except ValueError as exc:
                raise ApiError(422, str(exc)) from exc
            if change.domains is not None:
                try:
                    for name in change.domains:
                        domains.turn_on(name)
                    for name in set(domains.chosen()) - set(change.domains):
                        domains.turn_off(name)
                except domains.DomainError as exc:
                    raise ApiError(422, str(exc)) from exc
            return settings_out(s, prefs)

    # Home and jobs

    @app.get("/api/home", response_model=m.Home)
    def home(site: str | None = None) -> m.Home:
        """Everything the home view shows, in one call."""
        cfgs, errors = sites(site)
        out: dict[str, list[Any]] = {
            k: [] for k in ("sites", "attention", "jobs", "week", "allocation", "agent_actions")
        }
        with store() as s:
            prefs = load_prefs(s)
            for cfg in cfgs:
                view, snap = live.view(cfg, s)
                checks = latest_results(s, cfg.site)
                strip = site_checks(cfg, s)
                out["sites"].append(
                    m.SiteStrip(
                        site=cfg.site,
                        display_name=cfg.display_name,
                        trust=trust(cfg, checks)[0],
                        health=strip.worst,
                        checked_at=strip.checked_at,
                        next_maintenance=next_maintenance(view),
                        freshness=freshness(cfg, snap),
                        event_sync=event_sync(cfg, s),
                        project_usage=project_usage(view),
                    )
                )
                try:
                    views = view.jobs()
                    out["jobs"] += [job_out(v, prefs) for v in views]
                    out["attention"] += view.attention(views, advice=prefs.advice)
                    everything = view.jobs(everything=True)
                    out["week"].append(view.week(everything))
                    out["allocation"].append(view.allocation())
                except Exception as exc:  # one site failing must not hide the others
                    errors.append(f"{cfg.site}: {exc}")
            since = now() - timedelta(hours=24)
            names = [c.site for c in cfgs]
            for a in agent_activity(s, names, since=since)[:AGENT_ACTIONS]:
                out["agent_actions"].append(
                    m.AgentAction(
                        time=a["time"],
                        site=a["site"],
                        command=a["command"],
                        agent=a["agent"],
                        result=a["status"],
                        reason=a["reason"],
                        estimate_gpu_h=a["estimate_gpu_h"],
                        job=a["job"],
                    )
                )
            waiting = [
                approval_out(r, prefs) for name in names for r in actions.requests(s, site=name)
            ]
        attention = sorted(out["attention"], key=lambda i: -i["gpu_hours_at_stake"])
        return m.Home(
            sites=out["sites"],
            approvals=sorted(waiting, key=lambda r: -r.id),
            attention=[m.AttentionItem.model_validate(shown(i, prefs)) for i in attention[:5]],
            attention_total=len(attention),
            jobs=out["jobs"],
            week=out["week"],
            allocation=out["allocation"],
            agent_actions=out["agent_actions"],
            errors=errors,
        )

    @app.get("/api/jobs", response_model=m.JobList)
    def jobs(site: str | None = None, all: bool = False) -> m.JobList:
        """Active jobs first, then those that ended this week (``all``: every job listed)."""
        cfgs, errors = sites(site)
        out, fresh = [], []
        with store() as s:
            prefs = load_prefs(s)
            for cfg in cfgs:
                view, snap = live.view(cfg, s)
                fresh.append(freshness(cfg, snap))
                out += [job_out(v, prefs) for v in view.jobs(everything=all)]
        return m.JobList(jobs=out, freshness=fresh, errors=errors)

    @app.get(
        "/api/jobs/{site}/{job_id}",
        response_model=m.JobDetail,
        responses={404: {"model": m.Problem}, 503: {"model": m.Problem}},
    )
    def job_detail(site: str, job_id: str) -> m.JobDetail:
        """One job: its life, GPU use and verdict, checkpoints, run record and next step."""
        cfg = one_site(site)
        with store() as s:
            prefs = load_prefs(s)
            view, _ = live.view(cfg, s)
            v = find(view, job_id)
            j = v.job
            points = [
                m.MetricPoint.model_validate(
                    {k: p.get(k) for k in m.MetricPoint.model_fields} | {"time": t.isoformat()}
                )
                for t, p in view.metrics(j)[-METRIC_POINTS:]
            ]
            checkpoints = [
                {**e.payload, "time": e.to_dict()["time"]}
                for e in view.job_events(j, ("checkpoint.saved",))
            ][::-1][:20]
            methods = view.methods(v)
            caps = view.adapter.capabilities
            return m.JobDetail(
                job=job_out(v, prefs),
                timeline=shown(view.timeline(j, advice=prefs.advice), prefs),
                metrics=points,
                assessment=assessment(view.assess(j), prefs),
                checkpoints=shown(checkpoints, prefs),
                methods=m.Methods.model_validate(
                    shown({k: methods[k] for k in ("paragraph", "complete", "record_path")}, prefs)
                ),
                maintenance=view.safe_for_maintenance(v),
                submitted_by=j.user,
                can_check_now=bool(
                    caps.can_sample_gpu and j.state is State.RUNNING and j.resources.gpu
                ),
            )

    @app.get(
        "/api/jobs/{site}/{job_id}/logs",
        response_model=m.LogTail,
        responses={404: {"model": m.Problem}, 503: {"model": m.Problem}},
    )
    def job_logs(site: str, job_id: str, tail: int = 200) -> m.LogTail:
        """The end of the job's log, known errors explained. The text is untrusted data."""
        cfg = one_site(site)
        with store() as s:
            prefs = load_prefs(s)
            view, _ = live.view(cfg, s)
            v = find(view, job_id)
            try:
                data = view.log_tail(v.job, max(0, min(tail, 5000)))
            except ConnectError as exc:
                raise ApiError(503, str(exc), exc.fix) from exc
            except (AdapterError, NotSupported) as exc:
                raise ApiError(409, f"The log can't be read: {exc}") from exc
            return m.LogTail.model_validate(shown(data, prefs))

    @app.post(
        "/api/jobs/{site}/{job_id}/check-now",
        response_model=m.CheckNow,
        responses={404: {"model": m.Problem}, 409: {"model": m.Problem}},
    )
    def check_now(site: str, job_id: str) -> m.CheckNow:
        """Sample the job's GPUs now (read-only) and assess it again."""
        cfg = one_site(site)
        with store() as s:
            prefs = load_prefs(s)
            view, _ = live.view(cfg, s)
            v = find(view, job_id)
            try:
                sample, a = view.check_now(v.job)
            except ConnectError as exc:
                raise ApiError(503, str(exc), exc.fix) from exc
            except NotSupported as exc:
                raise ApiError(409, str(exc)) from exc
            except AdapterError as exc:
                raise ApiError(502, f"The GPU check didn't work: {exc}") from exc
            live.forget(cfg.site)
            return m.CheckNow(
                sample=m.MetricPoint.model_validate(
                    {k: sample.get(k) for k in m.MetricPoint.model_fields}
                    | {"time": now().isoformat()}
                ),
                assessment=assessment(a, prefs),
            )

    # Data (WP2.3)

    def transfer_out(t: dict[str, Any]) -> m.Transfer:
        p, r = t["plan"], t.get("result") or {}
        checksum = r.get("checksum") if r.get("checksum") in ("match", "mismatch") else None
        if checksum is None and "ok" in r:
            checksum = "match" if r["ok"] else "mismatch"
        return m.Transfer(
            id=t["id"],
            site=t["site"],
            state=t["state"],
            after=(p.get("after") or {}).get("name"),
            route=t["route"],
            about=p.get("about", ""),
            src=t["src"],
            dst=t["dst"],
            created_at=t["created_at"],
            updated_at=t["updated_at"],
            files=p.get("files"),
            bytes=p.get("bytes"),
            checksum=checksum,
            words=r.get("words") or r.get("error"),
            steps=[m.TransferStep.model_validate(x) for x in p.get("steps", [])],
            notes=list(p.get("notes", [])),
            request_id=t.get("request_id"),
            can_check=t["state"] in ("started", "running", "done", "failed"),
        )

    @app.get("/api/data", response_model=m.Data)
    def data(site: str | None = None) -> m.Data:
        """Transfers with their checksum status, and room on each cluster's storage (the last
        measurement; a free CPU job measures it again on request)."""
        cfgs, errors = sites(site)
        names = {c.site for c in cfgs}
        with store() as s:
            prefs = load_prefs(s)
            transfers = [transfer_out(t) for t in s.transfers() if t["site"] in names]
            space = []
            for cfg in cfgs:
                measured = s.get_setting(SPACE_KEY.format(site=cfg.site)) or {}
                view, _ = live.view(cfg, s)
                caps = view.adapter.capabilities
                space.append(
                    m.Space(
                        site=cfg.site,
                        root=measured.get("root"),
                        measured_at=measured.get("measured_at"),
                        free_bytes=measured.get("free_bytes"),
                        total_bytes=measured.get("total_bytes"),
                        folders=[
                            m.Folder.model_validate(f) for f in measured.get("folders", [])[:30]
                        ],
                        can_measure=bool(caps.can_run_checks and cfg.storage.workdir),
                    )
                )
            return m.Data.model_validate(
                shown(
                    {
                        "transfers": [t.model_dump() for t in transfers],
                        "space": [x.model_dump() for x in space],
                        "errors": errors,
                    },
                    prefs,
                )
            )

    @app.post(
        "/api/transfers/{transfer_id}/check",
        response_model=m.Transfer,
        responses={404: {"model": m.Problem}, 409: {"model": m.Problem}},
    )
    def check_transfer(transfer_id: int) -> m.Transfer:
        """Check a copy against the source's manifest (a free CPU job lists the cluster's
        side)."""
        with store() as s:
            t = s.transfer(transfer_id)
        if t is None:
            raise ApiError(404, f"There is no transfer {transfer_id}.")
        row = act(t["site"], lambda ctx: move_actions.check(ctx, transfer_id))
        with store() as s:
            return m.Transfer.model_validate(shown(transfer_out(row).model_dump(), load_prefs(s)))

    # Starting from a template

    @app.get("/api/templates", response_model=m.TemplateList)
    def template_list(site: str) -> m.TemplateList:
        """The starter specs for a site: released ones, the ones you added, and those of the
        domain packs you turned on, each with its notes and the fields to fill in."""
        cfg = one_site(site)
        rows = actions.template_rows(cfg.site)
        try:
            can = opener(cfg).capabilities.can_submit
        except Exception:
            can = False
        return m.TemplateList(
            site=cfg.site,
            templates=[m.TemplateOut.model_validate(r) for r in rows],
            can_submit=can,
        )

    def filled(cfg: SiteConfig, change: m.TemplateChange) -> tuple[Any, str]:
        fields = change.model_dump(exclude={"template", "reason"})
        try:
            return actions.fill_template(
                change.template, fields, site=cfg.site, family=cfg.scheduler.type
            )
        except ActionRefused as exc:
            raise ApiError(409, str(exc), exc.fix) from exc

    @app.post(
        "/api/templates/preview",
        response_model=m.TemplatePreview,
        responses={409: {"model": m.Problem}},
    )
    def template_preview(site: str, change: m.TemplateChange) -> m.TemplatePreview:
        """Fill in a template and check it as hpcnav submit would: the spec, the GPU-hours and
        whether it would wait for approval. Sends nothing and records nothing."""
        cfg = one_site(site)
        spec, text = filled(cfg, change)
        out = act(cfg.site, lambda ctx: actions.preview(ctx, spec))
        return m.TemplatePreview(text=text, **out)

    @app.post(
        "/api/templates/submit",
        response_model=m.ActionResult,
        responses={409: {"model": m.Problem}},
    )
    def template_submit(site: str, change: m.TemplateSubmit) -> m.ActionResult:
        """Submit a filled-in template, with the rules of hpcnav submit: more than the
        approval limits waits for the researcher's approval (the system dialog)."""
        cfg = one_site(site)
        spec, _ = filled(cfg, change)
        args = [f"template={change.template}"]
        return result_out(
            act(cfg.site, lambda ctx: actions.submit(ctx, spec, change.reason, args=args))
        )

    @app.post("/api/space", response_model=m.Space, responses={409: {"model": m.Problem}})
    def measure(site: str) -> m.Space:
        """Measure the room on a cluster's storage now, by folder (a free CPU job)."""
        measured = act(site, lambda ctx: move_actions.space(ctx, refresh=True))
        with store() as s:
            return m.Space.model_validate(
                shown(
                    {
                        "site": site,
                        **{
                            k: measured.get(k)
                            for k in ("root", "measured_at", "free_bytes", "total_bytes")
                        },
                        "folders": measured.get("folders", [])[:30],
                        "can_measure": True,
                    },
                    load_prefs(s),
                )
            )

    # Alerts (WP2.4)

    @app.get("/api/alerts", response_model=m.AlertList)
    def alert_list() -> m.AlertList:
        """Alerts as the collector raised them: open ones first, then those closed in the last
        day. Each links to the page that explains it."""
        names = [c.site for c in sites(None)[0]]
        with store() as s:
            prefs = load_prefs(s)
            rows = alerts.shown(s, names)
            out = [
                m.Alert.model_validate(shown({k: r[k] for k in m.Alert.model_fields}, prefs))
                for r in rows
            ]
        return m.AlertList(alerts=out, open=sum(a.closed_at is None for a in out))

    # Approvals and agent activity (WP2.2)

    def approval_out(r: dict[str, Any], prefs: Prefs) -> m.ApprovalRequest:
        return m.ApprovalRequest.model_validate(
            shown({k: r.get(k) for k in m.ApprovalRequest.model_fields}, prefs)
        )

    def act(site: str, do: Callable[[Context], Any]) -> Any:
        cfg = one_site(site)
        with store() as s:
            ctx = Context(cfg, s, opener, AgentInfo(None), source="ui", now=now)
            try:
                result = do(ctx)
            except ActionRefused as exc:
                raise ApiError(409, str(exc), exc.fix) from exc
            except ConnectError as exc:
                raise ApiError(503, str(exc), exc.fix) from exc
            except AdapterError as exc:
                raise ApiError(502, str(exc)) from exc
            finally:
                live.forget(cfg.site)
        return result

    def result_out(o: Outcome) -> m.ActionResult:
        return m.ActionResult.model_validate(
            {k: getattr(o, k) for k in m.ActionResult.model_fields}
        )

    def request_site(request_id: int) -> str:
        with store() as s:
            r = s.approval(request_id)
        if r is None:
            raise ApiError(404, f"There is no request {request_id}.")
        return str(r["site"])

    @app.get("/api/approvals", response_model=m.ApprovalList)
    def approvals(all: bool = False) -> m.ApprovalList:
        """Requests waiting for approval (``all``: decided and expired ones too), newest first."""
        names = {c.site for c in sites(None)[0]}
        with store() as s:
            prefs = load_prefs(s)
            rows = actions.requests(s, everything=all)
            return m.ApprovalList(
                requests=[approval_out(r, prefs) for r in rows if r["site"] in names]
            )

    @app.post(
        "/api/approvals/{request_id}/approve",
        response_model=m.ActionResult,
        responses={404: {"model": m.Problem}, 409: {"model": m.Problem}},
    )
    def approve(request_id: int, decision: m.ApprovalDecision) -> m.ActionResult:
        """Approve a waiting request: the numbers must be the ones shown, and the researcher
        answers the system dialog (fingerprint or password) on this machine. Then it does what
        the request stored."""
        site = request_site(request_id)
        return result_out(
            act(
                site,
                lambda ctx: actions.approve(
                    ctx,
                    request_id,
                    gpus=decision.gpus,
                    gpu_hours=decision.gpu_hours,
                    confirm=approve_dialog,
                    args=[str(request_id)],
                ),
            )
        )

    @app.post(
        "/api/approvals/{request_id}/decline",
        response_model=m.ActionResult,
        responses={404: {"model": m.Problem}, 409: {"model": m.Problem}},
    )
    def decline(request_id: int) -> m.ActionResult:
        """Decline a waiting request (no dialog: declining never makes anything happen)."""
        site = request_site(request_id)
        return result_out(
            act(site, lambda ctx: actions.decline(ctx, request_id, args=[str(request_id)]))
        )

    @app.get("/api/activity", response_model=m.Activity)
    def activity(
        site: str | None = None,
        agent: str | None = None,
        session: str | None = None,
        job: str | None = None,
        days: int = 7,
    ) -> m.Activity:
        """What agents (and commands typed by hand) did and what the cluster answered, as one
        feed, newest first, with reasons, GPU-hour estimates and results (``agent``: one agent
        app, or ``-`` for what wasn't an agent's; ``job``: one job); the approvals; and what
        "stop everything" would stop."""
        cfgs, errors = sites(site)
        names = [c.site for c in cfgs]
        since = now() - timedelta(days=max(1, min(days, 90)))
        with store() as s:
            prefs = load_prefs(s)
            feed = activity_feed(s, names, since=since, agent=agent, job=job, advice=prefs.advice)
            every = agent_activity(s, names, since=since)
            shown_rows = agent_activity(s, names, since=since, agent=agent, session=session)
            requests = [r for r in actions.requests(s, everything=True) if r["site"] in names]
            running: list[dict[str, Any]] = []
            for cfg in cfgs:
                ctx = Context(cfg, s, opener, AgentInfo(None), source="ui", now=now)
                try:
                    running += actions.agent_jobs(ctx)
                except Exception as exc:  # one site failing must not hide the others
                    errors.append(f"{cfg.site}: {exc}")
            return m.Activity(
                feed=[m.FeedEntry.model_validate(shown(x, prefs)) for x in feed["entries"]],
                jobs=feed["jobs"],
                actions=[m.ActivityEntry.model_validate(shown(a, prefs)) for a in shown_rows],
                agents=sorted({a["agent"] for a in every if a["agent"]} | set(feed["agents"])),
                sessions=sorted({a["session"] for a in every if a["session"]}),
                approvals=[approval_out(r, prefs) for r in requests[:50]],
                agent_jobs=[m.AgentJob.model_validate(j) for j in running],
                errors=errors,
            )

    @app.post(
        "/api/agent-jobs/stop",
        response_model=m.StopResults,
        responses={409: {"model": m.Problem}},
    )
    def stop_agent_jobs(body: m.StopAgentJobs) -> m.StopResults:
        """Stop the jobs agents started that the person confirmed on the page. Only jobs an
        agent submitted through HPC Navigator are stopped; any other is refused."""
        results, errors = [], []
        by_site: dict[str, list[str]] = {}
        for ref in body.jobs:
            by_site.setdefault(ref.site, []).append(ref.job_id)
        for site, ids in by_site.items():
            for job_id in ids:

                def stop_one(ctx: Context, job: str = job_id) -> list[Outcome]:
                    return actions.stop_agent_jobs(ctx, [job])

                try:
                    results += [result_out(o) for o in act(site, stop_one)]
                except ApiError as exc:
                    errors.append(f"{job_id}: {exc.error}")
        return m.StopResults(results=results, errors=errors)

    # Cluster status, doctor, reports

    @app.get("/api/status", response_model=m.Status)
    def status(site: str | None = None) -> m.Status:
        """Your own view of each cluster: data freshness, notices, your typical wait."""
        cfgs, errors = sites(site)
        out = []
        with store() as s:
            for cfg in cfgs:
                view, snap = live.view(cfg, s)
                label, why = trust(cfg, latest_results(s, cfg.site))
                alloc = None
                try:
                    wait = view.typical_wait(view.jobs(everything=True))
                    alloc = m.Allocation.model_validate(view.allocation())
                except Exception as exc:
                    errors.append(f"{cfg.site}: {exc}")
                    wait = {"jobs": 0, "median_s": None, "text": "Not known right now"}
                today = now().date().isoformat()
                notices = [
                    n for n in view.notices() if str(n.get("ends") or n.get("starts")) >= today
                ]
                out.append(
                    m.SiteStatus(
                        site=cfg.site,
                        display_name=cfg.display_name,
                        trust=label,
                        trust_why=why,
                        freshness=freshness(cfg, snap),
                        event_sync=event_sync(cfg, s),
                        notices=[m.Notice.model_validate(n) for n in notices],
                        typical_wait=m.TypicalWait.model_validate(wait),
                        allocation=alloc,
                        project_usage=project_usage(view),
                        access=access_page(cfg),
                        changes=cluster_changes(cfg, s),
                    )
                )
        return m.Status(sites=out, errors=errors)

    def cluster_changes(cfg: SiteConfig, s: Store) -> m.ClusterChanges:
        from hpcnav import adapt
        from hpcnav.adapt.additions import KIND_WORDS

        return m.ClusterChanges(
            changes=adapt.drift_words(adapt.current(s, cfg.site)),
            command="hpcnav adapt start",
            adapted=[
                m.LocalChange(
                    name=r["name"],
                    kind=r["kind"],
                    what=f"dialect {r['name']}"
                    if r["kind"] == "dialect"
                    else f"{KIND_WORDS.get(r['kind'], r['kind'])} {r['name']}",
                    applied_at=r["applied_at"],
                    summary=r.get("summary"),
                    acting_tested=bool(r.get("acting_tested")),
                    undo=f"hpcnav adapt undo {r['name']} --site {cfg.site} --reason ...",
                )
                for r in adapt.applied(cfg.site)
            ],
        )

    def access_page(cfg: SiteConfig) -> m.AccessPage | None:
        try:
            page = site_pack(cfg.site).access
        except SiteError:
            return None
        if page is None:
            return None
        return m.AccessPage(
            text=page.text,
            contacts=[
                m.AccessContact(name=c.name, about=c.about, url=c.url, email=c.email)
                for c in page.contacts
            ],
            rounds=[
                m.AccessRound(
                    name=r.name,
                    opens=r.opens.isoformat() if r.opens else None,
                    closes=r.closes.isoformat(),
                    url=r.url,
                    confirmed=r.source.drives_behaviour,
                )
                for r in page.rounds
            ],
        )

    @app.get("/api/doctor", response_model=m.Doctor)
    def doctor(site: str | None = None) -> m.Doctor:
        """The latest health-check results, as ``hpcnav doctor`` stored them."""
        cfgs, errors = sites(site)
        with store() as s:
            return m.Doctor(sites=[site_checks(c, s) for c in cfgs], errors=errors)

    @app.post("/api/doctor/run", response_model=m.Doctor)
    def doctor_run(site: str | None = None) -> m.Doctor:
        """Run the health checks now (no GPU; under 30 s) and store the results."""
        cfgs, errors = sites(site)
        names = {c.site for c in cfgs}
        entries = [c for c in configured_sites() if c.config is not None and c.name in names]
        with store() as s:
            report = run_configured(entries, open_adapter=opener, storage=stored_storage(s))
            s.add_many(ev for r in report.sites for ev in result_events(r))
            return m.Doctor(sites=[site_checks(c, s) for c in cfgs], errors=errors)

    @app.post("/api/sync", response_model=m.SyncList)
    def sync(site: str | None = None) -> m.SyncList:
        """Bring new in-job events here now. On a laptop this starts a free CPU-only check job
        (about a minute), removed soon after it ends where the scheduler allows it."""
        cfgs, errors = sites(site)
        with store() as s:
            for cfg in cfgs:
                collector.sync_now(cfg, s)
            return m.SyncList(sites=[event_sync(c, s) for c in cfgs], errors=errors)

    @app.get(
        "/api/report/gpu-hours.csv",
        response_class=Response,
        responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
    )
    def report_gpu_hours(site: str | None = None, since: str | None = None) -> Response:
        """GPU-hours per project and month, for grant reports (``hpcnav report gpu-hours``)."""
        cfgs, _ = sites(site)
        rows: list[dict[str, Any]] = []
        with store() as s:
            for cfg in cfgs:
                view, _snap = live.view(cfg, s)
                rows += view.gpu_hours_rows(since)
        cols = ["site", "project", "month", "jobs", "gpu_hours", "gpu_hours_whole"]
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(cols)
        for r in sorted(rows, key=lambda d: (d["site"], d["project"], d["month"])):
            writer.writerow([r[c] for c in cols])
        return Response(
            buf.getvalue(),
            media_type="text/csv",
            headers={"content-disposition": 'attachment; filename="gpu-hours.csv"'},
        )

    @app.get(
        "/api/report/usage.csv",
        response_class=Response,
        responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
    )
    def report_usage(site: str | None = None, since: str | None = None) -> Response:
        """Usage history for an allocation application, by month (``hpcnav report usage``)."""
        cfgs, _ = sites(site)
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(USAGE_COLUMNS)
        with store() as s:
            for cfg in cfgs:
                view, _snap = live.view(cfg, s)
                for row in view.usage_history(since)["months"]:
                    writer.writerow(["" if row[c] is None else row[c] for c in USAGE_COLUMNS])
        return Response(
            buf.getvalue(),
            media_type="text/csv",
            headers={"content-disposition": 'attachment; filename="usage-history.csv"'},
        )

    # Live updates

    def _refresh_all() -> list[dict[str, Any]]:
        out = []
        with store() as s:
            for cfg in sites(None)[0]:
                out.append(live.snapshot(cfg, s).freshness(cfg.site, now()))
        return out

    def _after(seq: int) -> tuple[list[tuple[int, dict[str, Any]]], int]:
        with store() as s:
            prefs = load_prefs(s)
            batch = s.events_after(seq)
        out = []
        for n, e in batch:
            seq = n
            if e.kind == "job.verdict" and not prefs.advice:
                continue
            out.append((n, shown(e.to_dict(), prefs)))
        return out, seq

    def _last_seq() -> int:
        with store() as s:
            return s.last_seq()

    @app.get(
        "/api/stream",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
    )
    async def stream(request: Request) -> StreamingResponse:
        """Server-sent events: ``event`` for each new stored event (its sequence number as the
        id, so a reconnect resumes), ``freshness`` after each read of a cluster."""
        last = request.headers.get("last-event-id", "")
        start = int(last) if last.isdigit() else await run_in_threadpool(_last_seq)

        async def events() -> AsyncIterator[str]:
            loop = asyncio.get_running_loop()
            seq, t0 = start, loop.time()
            beat = refreshed = None
            yield "retry: 5000\n\n"
            while True:
                t = loop.time()
                if stream_max_s is not None and t - t0 > stream_max_s:
                    return
                if await request.is_disconnected():
                    return
                if refreshed is None or t - refreshed >= ttl_s:
                    refreshed = t
                    for f in await run_in_threadpool(_refresh_all):
                        yield _sse("freshness", f)
                batch, seq = await run_in_threadpool(_after, seq)
                for n, e in batch:
                    yield _sse("event", e, id=n)
                if beat is None or t - beat >= stream_heartbeat_s:
                    beat = t
                    yield ": still here\n\n"
                await asyncio.sleep(stream_poll_s)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"cache-control": "no-store", "x-accel-buffering": "no"},
        )

    # The web pages

    _pages(app, static_dir or web_pages() or STATIC)
    for route in app.routes:
        if isinstance(route, APIRoute):
            route.operation_id = route.name
    return app


def _system_dialog(text: str) -> Literal["dashboard"]:
    """The dashboard's approval: the same system dialog as ``hpcnav approve``, shown on this
    machine; recorded as approved in the dashboard."""
    from hpcnav.approval import confirm

    confirm(text)
    return "dashboard"


def _sse(event: str, data: Any, *, id: int | None = None) -> str:
    head = f"id: {id}\n" if id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _scrub(data: Any, key: str | None = None, *, inside_record: bool = False) -> Any:
    """Restricted-project mode: hide file names and paths in text that may hold them."""
    if isinstance(data, dict):
        if key == "progress" and data.get("groups"):
            data = hide_groups(data)  # sample names and barcodes
        return {
            k: _scrub(v, k, inside_record=inside_record or k == "record") for k, v in data.items()
        }
    if isinstance(data, list):
        return [_scrub(v, key, inside_record=inside_record) for v in data]
    if isinstance(data, str) and (inside_record or key in _TEXT_KEYS):
        return hide_files(data)
    return data


_NOT_BUILT = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>HPC Navigator</title></head>
<body><main><h1>HPC Navigator</h1>
<p>The dashboard's pages are not part of this copy. The API is running: see
<a href="/api/home">/api/home</a>.</p>
<p>To build the pages from a source checkout: <code>cd web &amp;&amp; npm ci &amp;&amp;
npm run build</code>, then start <code>hpcnav serve</code> again.</p>
</main></body></html>
"""


def _pages(app: FastAPI, folder: Path) -> None:
    index = folder / "index.html"
    if not index.is_file():

        @app.get("/", include_in_schema=False)
        def not_built() -> HTMLResponse:
            return HTMLResponse(_NOT_BUILT)

        return
    root = folder.resolve()
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise ApiError(404, "No such API endpoint")
        f = (root / path).resolve()
        if path and f.is_file() and root in f.parents:
            return FileResponse(f)
        return FileResponse(root / "index.html")  # the page routes /jobs/{site}/{id} itself


__all__ = ["API_VERSION", "ApiError", "create_app"]
