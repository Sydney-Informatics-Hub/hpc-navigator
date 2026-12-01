"""``hpcnav doctor`` and ``hpcnav env``: over ``hpcnav.doctor`` and ``hpcnav.envs``."""

from __future__ import annotations

import click

from hpcnav.cli.output import fail, finish

JSON_HELP = "Print JSON (for agents and scripts)."
WORD = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}


@click.command()
@click.option("--site", help="Check only this site.")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
@click.option("--no-record", is_flag=True, help="Don't store the results as events.")
@click.option(
    "--storage",
    "measure",
    is_flag=True,
    help="Also measure the storage now in a free CPU job (about a minute): mounted, free space.",
)
def doctor(site: str | None, as_json: bool, no_record: bool, measure: bool) -> None:
    """Check that everything is in place to use your clusters. No GPU; under 30 s (with
    --storage, about a minute more: the storage is measured in a free CPU-only job)."""
    from hpcnav.cluster import open_adapter
    from hpcnav.doctor import measured_storage, result_events, run_configured, stored_storage
    from hpcnav.site import configured_sites
    from hpcnav.store import Store

    entries = [c for c in configured_sites() if site is None or c.name == site]
    if not entries:
        fail(
            f"site {site!r} is not configured" if site else "no site is configured yet",
            as_json=as_json,
            fix=f"hpcnav site add {site}" if site else "hpcnav setup",
        )
    with Store() as store:
        storage = measured_storage(store) if measure else stored_storage(store)
        report = run_configured(entries, open_adapter=open_adapter, storage=storage)
    reports = report.sites
    if not no_record:
        from hpcnav import adapt

        with Store() as store:
            store.add_many(ev for r in reports for ev in result_events(r))
            for r in reports:
                if r.drift is not None:
                    adapt.note(store, r.site, r.drift)

    def text() -> str:
        lines = []
        for r in reports:
            lines.append(f"{r.display_name} ({r.site}), trust: {r.trust}")
            for c in r.checks:
                lines.append(f"  {WORD[c.status]}  {c.title}: {c.message}")
                if c.fix and c.status != "pass":
                    lines.append(f"        fix: {c.fix}")
                if c.check and c.status != "pass":
                    lines.append(f"        check yourself: {c.check}")
            for s in r.skipped:
                lines.append(f"  (skipped {s})")
        return "\n".join(lines)

    data = report.to_dict()
    if as_json:
        import json
        import sys

        sys.stdout.write(
            json.dumps(
                {"ok": report.exit_code < 2, "data": data, "warnings": [], "errors": []}, indent=2
            )
            + "\n"
        )
        sys.exit(report.exit_code)
    click.echo(text())
    raise SystemExit(report.exit_code)


@click.group()
def env() -> None:
    """Register the environments your jobs run in, so doctor can check them."""


@env.command("add")
@click.argument("name")
@click.argument("python")
@click.option("--image", help="The container image the environment is used with.")
@click.option("--site", help="The site (default: the only one configured).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def env_add(name: str, python: str, image: str | None, site: str | None, as_json: bool) -> None:
    """Register an environment: its NAME, and the PYTHON jobs run, as the job sees it."""
    from hpcnav.envs import Environment, add_env, check_command
    from hpcnav.site import SiteError, resolve_sites

    try:
        [cfg] = resolve_sites(site, acting=True)
    except SiteError as exc:
        fail(str(exc), as_json=as_json)
    env_ = Environment(name=name, python=python, image=image)
    is_new = add_env(cfg.site, env_)
    run = check_command(env_, cfg.runtime.driver)
    finish(
        {
            "site": cfg.site,
            "name": name,
            "python": python,
            "image": image,
            "new": is_new,
            "check_command": run,
        },
        as_json=as_json,
        text=lambda: (
            f"{'Registered' if is_new else 'Updated'} {name} for {cfg.site}. "
            f"Check it in a free CPU job with:\n  {run}"
        ),
    )


@env.command("list")
@click.option("--site", help="The site (default: all configured).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def env_list(site: str | None, as_json: bool) -> None:
    """Show registered environments and when each was last checked."""
    from hpcnav.envs import last_result, list_envs
    from hpcnav.site import SiteError, resolve_sites

    try:
        sites = resolve_sites(site)
    except SiteError as exc:
        fail(str(exc), as_json=as_json)
    rows = []
    for cfg in sites:
        for e in list_envs(cfg.site):
            last = last_result(cfg.site, e.name)
            rows.append(
                {
                    "site": cfg.site,
                    "name": e.name,
                    "python": e.python,
                    "image": e.image,
                    "last_status": last.payload.get("status") if last else None,
                    "last_checked": last.to_dict()["time"] if last else None,
                }
            )
    finish(
        rows,
        as_json=as_json,
        text=lambda: (
            "\n".join(
                f"{r['site']}/{r['name']}: {r['python']}  [{r['last_status'] or 'never checked'}]"
                for r in rows
            )
            or "No environments registered (hpcnav env add NAME PYTHON)."
        ),
    )
