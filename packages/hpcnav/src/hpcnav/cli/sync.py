"""``hpcnav sync``: bring new in-job events (progress, checkpoints, GPU samples, guards) from the
cluster's shared storage into the store on this machine, now."""

from __future__ import annotations

import click

from hpcnav.cli.output import finish


@click.command()
@click.option("--site", help="One site (default: every configured site).")
@click.option("--json", "as_json", is_flag=True, help="Print JSON (for agents and scripts).")
def sync(site: str | None, as_json: bool) -> None:
    """Bring in your jobs' events now. On a laptop this starts a free CPU-only check job
    (about a minute) that only reads HPC Navigator's own event files; where the scheduler
    allows it, the job is removed soon after it ends. `hpcnav serve` does this by itself
    while jobs run. It also starts approved transfers queued behind a job that has finished."""
    from hpcnav.actions import Context
    from hpcnav.actions import move as move_actions
    from hpcnav.agents import AgentInfo
    from hpcnav.cluster import open_adapter
    from hpcnav.collector import sync_events
    from hpcnav.site import SiteError, resolve_sites
    from hpcnav.store import Store

    errors: list[str] = []
    results = []
    started: list[str] = []
    try:
        sites = resolve_sites(site)
    except SiteError as exc:
        sites, errors = [], [str(exc)]
    with Store() as store:
        for cfg in sites:
            try:
                adapter = open_adapter(cfg)
            except Exception as exc:
                adapter = None
                errors.append(f"{cfg.site}: {exc}")
            results.append(sync_events(cfg, store, adapter))
            if not any(r["state"] == "queued" for r in store.transfers(site=cfg.site)):
                continue
            ctx = Context(cfg, store, open_adapter, AgentInfo(None), source="cli")
            try:
                started += [o.summary for o in move_actions.run_queued(ctx)]
            except Exception as exc:  # the cluster can't be read: the transfers stay queued
                errors.append(f"{cfg.site}: queued transfers not checked: {exc}")

    def text() -> str:
        lines = []
        for r in results:
            if r.ok and r.missing:
                lines.append(f"{r.site}: no events folder yet (no job has written events there)")
            elif r.ok:
                more = "; more to come, run it again" if r.more else ""
                lines.append(
                    f"{r.site}: {r.added} new events from {r.files} files "
                    f"({r.via}{', job ' + r.job if r.job else ''}, {r.duration_s:.0f} s){more}"
                )
        return "\n".join(lines + started)

    finish(
        [{**r.to_dict(), "transfers": started} for r in results],
        as_json=as_json,
        text=text,
        errors=errors
        + [
            f"{r.site}: not synced: {r.error}" + (f" (fix: {r.fix})" if r.fix else "")
            for r in results
            if not r.ok
        ],
    )
