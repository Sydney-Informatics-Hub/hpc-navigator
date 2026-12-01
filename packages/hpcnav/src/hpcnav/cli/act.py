"""The commands that act (WP2.1): submit, rerun, stop, suspend, extend and new-job, and the
approval commands: approvals, approve, decline. A thin layer: every rule is in
``hpcnav.actions``, which also records each call. A request that waits for approval exits 3."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import click

from hpcnav import actions, agents
from hpcnav.actions import ActionRefused, Context, Outcome
from hpcnav.adapters.base import AdapterError
from hpcnav.cli.output import WAITING, fail, finish
from hpcnav.connect import ConnectError

JSON_HELP = "Print JSON (for agents and scripts)."
REASON_HELP = "Why this is being done (recorded with the action)."


def acting(reason: bool = True) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def deco(f: Callable[..., Any]) -> Callable[..., Any]:
        f = click.option("--agent", help="The agent app running this (default: detected).")(f)
        f = click.option("--json", "as_json", is_flag=True, help=JSON_HELP)(f)
        f = click.option("--site", help="The site (default: the only one configured).")(f)
        if reason:
            f = click.option("--reason", required=True, help=REASON_HELP)(f)
        return f

    return deco


def _args(**params: Any) -> list[str]:
    return [f"--{k.replace('_', '-')}={v}" for k, v in params.items() if v not in (None, False)]


def run(
    site: str | None,
    agent: str | None,
    as_json: bool,
    do: Callable[[Context], Outcome],
    *,
    store_site: Callable[[Any], str | None] | None = None,
) -> NoReturn:
    show(perform(site, agent, as_json, do, store_site=store_site), as_json=as_json)


def perform(
    site: str | None,
    agent: str | None,
    as_json: bool,
    do: Callable[[Context], Any],
    *,
    store_site: Callable[[Any], str | None] | None = None,
) -> Any:
    """Open the site and the store, run ``do``, and turn a refusal into the shared output."""
    from hpcnav.cluster import open_adapter
    from hpcnav.site import SiteError, resolve_sites
    from hpcnav.store import Store

    with Store() as store:
        if site is None and store_site is not None:
            site = store_site(store)
        try:
            [cfg] = resolve_sites(site, acting=True)
        except SiteError as exc:
            fail(str(exc), as_json=as_json)
        ctx = Context(cfg, store, open_adapter, agents.detect(flag=agent))
        try:
            outcome = do(ctx)
        except ActionRefused as exc:
            fail(str(exc), as_json=as_json, fix=exc.fix)
        except ConnectError as exc:
            fail(f"{cfg.site}: {exc}", as_json=as_json, fix=exc.fix)
        except AdapterError as exc:
            fail(f"{cfg.site}: {exc}", as_json=as_json)
    return outcome


def show(o: Outcome, *, as_json: bool) -> NoReturn:
    if not o.waiting:
        finish(o.to_dict(), as_json=as_json, text=lambda: o.summary, warnings=o.warnings)
    if as_json:
        out = {"ok": True, "waiting": True, "data": o.to_dict(), "warnings": o.warnings}
        sys.stdout.write(json.dumps(out, indent=2, default=str) + "\n")
    else:
        lines = [
            f"Waiting for the researcher's approval (request {o.request_id}): {o.summary}.",
            *(f"Why: {w}." for w in o.why),
            "Show this to the researcher and ask. Only if they say yes, run:",
            f"  {o.approve}",
            "It asks for their fingerprint or password. To decline instead:",
            f"  {o.decline}",
            "The request expires in 24 hours.",
        ]
        click.echo("\n".join(lines))
        for w in o.warnings:
            click.echo(f"warning: {w}", err=True)
    sys.exit(WAITING)


@click.command()
@click.argument("spec_file", metavar="SPEC.yaml", type=click.Path(dir_okay=False, path_type=Path))
@acting()
def submit(
    spec_file: Path, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Submit a job from a job-spec file, under hpcnav-run; large ones wait for approval."""
    args = [str(spec_file), *_args(site=site)]
    run(site, agent, as_json, lambda ctx: actions.submit_file(ctx, spec_file, reason, args=args))


@click.command()
@click.argument("job")
@click.option("--hours", type=float, help="How long it should take (default: as last time).")
@acting()
def rerun(
    job: str, hours: float | None, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Submit a job again from what ran, saying what may differ; then the submit rules."""
    args = [job, *_args(hours=hours, site=site)]
    run(site, agent, as_json, lambda ctx: actions.rerun(ctx, job, reason, hours=hours, args=args))


@click.command()
@click.argument("job")
@click.option(
    "--let-it-save",
    "save",
    flag_value="let_it_save",
    help="If a shell runs the job's program, send SIGTERM to the program first so it can save, "
    "wait for it to exit, then stop.",
)
@click.option(
    "--now",
    "save",
    flag_value="now",
    help="Stop without first checking whether the program can save.",
)
@acting()
def stop(
    job: str, save: str | None, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Stop a job (deletes nothing); someone else's job waits for approval. A job whose program
    runs under a shell is checked first: a stop's SIGTERM wouldn't reach the program."""
    mode: actions.SaveMode = "let_it_save" if save == "let_it_save" else "now" if save else "ask"
    flags = {"let_it_save": ["--let-it-save"], "now": ["--now"]}.get(mode, [])
    args = [job, *flags, *_args(site=site)]
    run(site, agent, as_json, lambda ctx: actions.stop(ctx, job, reason, args=args, save=mode))


@click.command()
@click.argument("workspace")
@acting()
def suspend(
    workspace: str, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Suspend a workspace so it holds no GPU; the same approval rule as stop."""
    args = [workspace, *_args(site=site)]
    run(site, agent, as_json, lambda ctx: actions.suspend(ctx, workspace, reason, args=args))


@click.command()
@click.argument("job")
@click.option("--hours", type=float, required=True, help="Hours to add to its time cap.")
@acting()
def extend(
    job: str, hours: float, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Move a job's time cap on; the extra GPU-hours count towards approval."""
    args = [job, *_args(hours=hours, site=site)]
    run(site, agent, as_json, lambda ctx: actions.extend(ctx, job, hours, reason, args=args))


@click.command("new-job")
@click.argument("template", required=False)
@click.option("--name", help="The job's name in the new spec.")
@click.option(
    "--out", type=click.Path(dir_okay=False, path_type=Path), help="File to write (job.yaml)."
)
@click.option("--force", is_flag=True, help="Replace the file if it exists.")
@click.option("--site", help="Include the templates added for this site (default: the only one).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def new_job(
    template: str | None,
    name: str | None,
    out: Path | None,
    force: bool,
    site: str | None,
    as_json: bool,
) -> None:
    """Write a starter job spec to edit (no template: list them). Submits nothing."""
    from hpcnav.site import SiteError, resolve_sites

    try:
        site = resolve_sites(site, acting=True)[0].site
    except (SiteError, IndexError):
        site = None  # no site configured (yet): the released templates
    names = actions.templates(site)
    if template is None:
        finish(
            [{"template": n, "about": a} for n, a in names],
            as_json=as_json,
            text=lambda: (
                "Templates (hpcnav new-job NAME):\n"
                + "\n".join(f"  {n:<{max(len(m) for m, _ in names)}}  {a}" for n, a in names)
            ),
        )
    path = out or Path(f"{name or 'job'}.yaml")
    try:
        written = actions.new_job(template, path, name=name, force=force, site=site)
    except ActionRefused as exc:
        fail(str(exc), as_json=as_json, fix=exc.fix)
    finish(
        {"template": template, "path": str(written)},
        as_json=as_json,
        text=lambda: (
            f"Wrote {written}. Edit it (the command, image, GPUs and expected_hours), then:\n"
            f'  hpcnav submit {written} --reason "..."'
        ),
    )


@click.command()
@click.argument("request_id", required=False, type=int)
@click.option("--all", "everything", is_flag=True, help="Decided and expired ones too.")
@click.option("--site", help="One site (default: all).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def approvals(request_id: int | None, everything: bool, site: str | None, as_json: bool) -> None:
    """List requests waiting for approval, or show one."""
    from hpcnav.store import Store

    with Store() as store:
        rows = actions.requests(store, site=site, everything=everything or request_id is not None)
    if request_id is not None:
        rows = [r for r in rows if r["id"] == request_id]
        if not rows:
            fail(f"there is no request {request_id}", as_json=as_json)

    def text() -> str:
        if not rows:
            return "No requests are waiting for approval."
        lines = []
        for r in rows:
            who = r["agent"] or "typed in a terminal"
            lines.append(f"Request {r['id']} ({r['state']}, from {who}, {r['created_at']}):")
            lines.append(f"  {r['summary']}")
            if r.get("reason"):
                lines.append(f"  Reason given: {r['reason']}")
            if r.get("approve"):
                lines.append(f"  Approve: {r['approve']}   Decline: {r['decline']}")
        return "\n".join(lines)

    finish(rows if request_id is None else rows[0], as_json=as_json, text=text)


def _site_of(request_id: int) -> Callable[[Any], str | None]:
    def lookup(store: Any) -> str | None:
        r = store.approval(request_id)
        return r["site"] if r else None

    return lookup


@click.command()
@click.argument("request_id", type=int)
@click.option("--gpus", type=float, required=True, help="The GPUs in the request's summary.")
@click.option(
    "--gpu-hours", type=float, required=True, help="The GPU-hours in the request's summary."
)
@click.option("--site", help="The site (default: the request's).")
@click.option("--agent", help="The agent app running this (default: detected).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def approve(
    request_id: int,
    gpus: float,
    gpu_hours: float,
    site: str | None,
    agent: str | None,
    as_json: bool,
) -> None:
    """Approve a request after the researcher said yes; asks for their fingerprint or password."""
    from hpcnav.approval import confirm

    args = [str(request_id), *_args(gpus=f"{gpus:g}", gpu_hours=f"{gpu_hours:g}", site=site)]
    run(
        site,
        agent,
        as_json,
        lambda ctx: actions.approve(
            ctx, request_id, gpus=gpus, gpu_hours=gpu_hours, confirm=confirm, args=args
        ),
        store_site=_site_of(request_id),
    )


@click.command()
@click.argument("request_id", type=int)
@click.option("--reason", help="Why it is declined (optional).")
@click.option("--site", help="The site (default: the request's).")
@click.option("--agent", help="The agent app running this (default: detected).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def decline(
    request_id: int, reason: str | None, site: str | None, agent: str | None, as_json: bool
) -> None:
    """Decline a request waiting for approval."""
    args = [str(request_id), *_args(site=site)]
    run(
        site,
        agent,
        as_json,
        lambda ctx: actions.decline(ctx, request_id, reason=reason, args=args),
        store_site=_site_of(request_id),
    )


# Moving data (WP2.3)


@click.group()
def move() -> None:
    """Move data: plan (sends nothing), start (needs approval), check against the manifest."""


def _transfer_text(t: dict[str, Any]) -> str:
    from hpcnav.mover import size_words

    p = t["plan"]
    lines = [
        f"Transfer {t['id']} ({t['state']}"
        + (f", after {p['after']['name']}" if p.get("after") else "")
        + f"): {p['src']} -> {p['dst']}",
        f"  by {p['route']}: {p['about']}",
    ]
    if p.get("files") is not None:
        lines.append(f"  {p['files']} files, {size_words(p['bytes'])}")
    for n, st in enumerate(p["steps"], 1):
        who = "You" if st["who"] == "you" else "HPC Navigator"
        lines.append(f"  {n}. {who}, in {st['where']}: {st['text']}")
        if st.get("command"):
            lines.append(f"       {st['command']}")
    lines += [f"  Note: {n}" for n in p.get("notes", [])]
    r = t.get("result")
    if r:
        lines.append(f"  Result: {r.get('words') or r.get('error') or r.get('state')}")
    return "\n".join(lines)


@move.command("plan")
@click.argument("src")
@click.argument("dst")
@click.option("--route", help="Use this route (default: the first of the site's that fits).")
@click.option(
    "--manifest",
    "manifest_file",
    type=click.Path(dir_okay=False),
    help="The source's manifest, built where it is readable (hpcnav move manifest).",
)
@click.option("--user", help="Your user name on the remote store (never a password).")
@click.option("--sha256", help="For a download: the publisher's checksum.")
@click.option("--unchecked", is_flag=True, help="Download without a checksum to compare.")
@click.option("--no-hash", is_flag=True, help="List the source by sizes only (fast).")
@acting(reason=False)
def move_plan(
    src: str,
    dst: str,
    route: str | None,
    manifest_file: str | None,
    user: str | None,
    sha256: str | None,
    unchecked: bool,
    no_hash: bool,
    site: str | None,
    as_json: bool,
    agent: str | None,
) -> None:
    """Plan a transfer: the route, sizes, file counts and exact steps. Sends nothing."""
    from hpcnav.actions import move as m

    args = [src, dst, *_args(route=route, site=site, user=user, no_hash=no_hash)]
    t = perform(
        site,
        agent,
        as_json,
        lambda ctx: m.plan(
            ctx,
            src,
            dst,
            route=route,
            manifest_file=manifest_file,
            user=user,
            sha256=sha256,
            unchecked=unchecked,
            hashed=not no_hash,
            args=args,
        ),
    )
    finish(
        t,
        as_json=as_json,
        text=lambda: (
            _transfer_text(t)
            + "\nNothing was sent. To start it (needs approval): "
            + f'hpcnav move start {t["id"]} --reason "..."'
        ),
    )


@move.command("start")
@click.argument("transfer_id", type=int)
@click.option(
    "--after",
    metavar="JOB",
    help="Start it when this job finishes (approved now, started then without asking again).",
)
@acting()
def move_start(
    transfer_id: int,
    after: str | None,
    reason: str,
    site: str | None,
    as_json: bool,
    agent: str | None,
) -> None:
    """Start a planned transfer, now or once a job finishes; it waits for approval first."""
    from hpcnav.actions import move as m

    args = [str(transfer_id), *_args(after=after, site=site)]
    run(
        site,
        agent,
        as_json,
        lambda ctx: m.start(ctx, transfer_id, reason, after=after, args=args),
        store_site=_transfer_site(transfer_id),
    )


@move.command("cancel")
@click.argument("transfer_id", type=int)
@acting()
def move_cancel(
    transfer_id: int, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Take a queued transfer off its queue (planned again); no approval needed."""
    from hpcnav.actions import move as m

    args = [str(transfer_id), *_args(site=site)]
    run(
        site,
        agent,
        as_json,
        lambda ctx: m.cancel(ctx, transfer_id, reason, args=args),
        store_site=_transfer_site(transfer_id),
    )


@move.command("check")
@click.argument("transfer_id", type=int)
@click.option("--at", help="A folder on this computer holding the copy (such as a mounted drive).")
@click.option(
    "--manifest",
    "manifest_file",
    type=click.Path(dir_okay=False),
    help="The source's manifest, if the plan had none.",
)
@acting(reason=False)
def move_check(
    transfer_id: int,
    at: str | None,
    manifest_file: str | None,
    site: str | None,
    as_json: bool,
    agent: str | None,
) -> None:
    """Check a copy against the source's manifest (a free CPU job for the cluster's side)."""
    from hpcnav.actions import move as m

    args = [str(transfer_id), *_args(at=at, site=site)]
    t = perform(
        site,
        agent,
        as_json,
        lambda ctx: m.check(ctx, transfer_id, at=at, manifest_file=manifest_file, args=args),
        store_site=_transfer_site(transfer_id),
    )
    r = t.get("result") or {}
    errors = (
        []
        if t["state"] in ("done", "running", "started")
        else [f"transfer {transfer_id}: {r.get('words') or t['state']}"]
    )
    finish(t, as_json=as_json, text=lambda: _transfer_text(t), errors=errors)


@move.command("list")
@click.option("--site", help="One site (default: all).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def move_list(site: str | None, as_json: bool) -> None:
    """Transfers planned, waiting, running and finished, newest first."""
    from hpcnav.store import Store

    with Store() as store:
        rows = store.transfers(site=site)
    finish(
        rows,
        as_json=as_json,
        text=lambda: "\n".join(_transfer_text(t) for t in rows) or "No transfers yet.",
    )


@move.command("manifest")
@click.argument("folder", type=click.Path(file_okay=False, exists=True))
@click.option(
    "-o", "--out", type=click.Path(dir_okay=False), help="File to write (default: print)."
)
@click.option("--no-hash", is_flag=True, help="Sizes only (fast for huge trees).")
def move_manifest(folder: str, out: str | None, no_hash: bool) -> None:
    """List a folder as path, size and sha256, to check a copy against later."""
    from hpcnav.mover.manifest import build

    m = build(folder, hashed=not no_hash)
    text = m.to_text()
    if out:
        Path(out).write_text(text, encoding="utf-8")
        click.echo(f"Wrote {out}: {len(m.files)} files, digest {m.digest()[:16]}...")
    else:
        sys.stdout.write(text)


def _transfer_site(transfer_id: int) -> Callable[[Any], str | None]:
    def lookup(store: Any) -> str | None:
        t = store.transfer(transfer_id)
        return t["site"] if t else None

    return lookup


@click.command()
@click.option("--refresh", is_flag=True, help="Measure again now (a free CPU job).")
@acting(reason=False)
def space(refresh: bool, site: str | None, as_json: bool, agent: str | None) -> None:
    """Room on the cluster's storage: free space, and your folders by size."""
    from hpcnav.actions import move as m
    from hpcnav.mover import size_words

    data = perform(
        site, agent, as_json, lambda ctx: m.space(ctx, refresh=refresh, args=_args(refresh=refresh))
    )

    def text() -> str:
        lines = [
            f"{data['root']}: {size_words(data['free_bytes'])} free of "
            f"{size_words(data['total_bytes'])} (measured {data['measured_at']})"
        ]
        lines += [
            f"  {size_words(f['bytes']):>10}  {f['path'] or '.'}" for f in data["folders"][:25]
        ]
        return "\n".join(lines)

    finish(data, as_json=as_json, text=text)


ACT_COMMANDS = [
    submit,
    rerun,
    stop,
    suspend,
    extend,
    new_job,
    approvals,
    approve,
    decline,
    move,
    space,
]
