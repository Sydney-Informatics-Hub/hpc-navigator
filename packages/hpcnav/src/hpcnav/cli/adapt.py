"""``hpcnav adapt`` and ``hpcnav site record`` (WP2.7): adapt to a cluster change with one
approval. A thin layer over ``hpcnav.actions.adapt``; ``apply`` waits for approval (exit 3)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click

from hpcnav.cli.act import JSON_HELP, _args, acting, perform, run
from hpcnav.cli.output import fail, finish

NAME_HELP = "The adaptation, by version (default: the latest one started)."


@click.group()
def adapt() -> None:
    """Adapt HPC Navigator to a changed cluster, or add data it lacks: start, test, apply
    (needs approval), undo."""


@adapt.command("start")
@click.option(
    "--kind",
    type=click.Choice(
        ["known_error", "fact", "template", "gpu_preset", "transfer", "extension_key", "howto"]
    ),
    help="Start a data addition of this kind instead of adapting to a cluster change.",
)
@click.option(
    "--name",
    help="Name it (an addition needs one; a dialect defaults to the version, e.g. 2.26).",
)
@acting()
def adapt_start(
    kind: str | None,
    name: str | None,
    reason: str,
    site: str | None,
    as_json: bool,
    agent: str | None,
) -> None:
    """Start adapting: record the cluster for a new dialect, or (--kind) a data addition."""
    from hpcnav.actions import adapt as a

    args = _args(kind=kind, name=name, site=site)
    run(site, agent, as_json, lambda ctx: a.start(ctx, reason, name=name, kind=kind, args=args))


@adapt.command("test")
@click.option("--name", help=NAME_HELP)
@click.option(
    "--no-live",
    is_flag=True,
    help="Don't submit and stop the free CPU-only test job (acting then stays off).",
)
@acting()
def adapt_test(
    name: str | None,
    no_live: bool,
    reason: str,
    site: str | None,
    as_json: bool,
    agent: str | None,
) -> None:
    """Test the candidate: schema, protected core, contract suite, a free CPU-only job."""
    from hpcnav.actions import adapt as a

    args = _args(name=name, no_live=no_live, site=site)
    o = perform(
        site,
        agent,
        as_json,
        lambda ctx: a.test(ctx, reason, name=name, live=not no_live, args=args),
    )
    d = o.details

    def text() -> str:
        lines = [o.summary + "."]
        for c in d["checks"]:
            lines.append(
                f"  {'PASS' if c['ok'] else 'FAIL'}  {c['name']}"
                + (f": {c['detail']}" if c["detail"] else "")
            )
        lines += [f"  untested: {u}" for u in d["untested"]]
        if d["changes"]:
            dialect = d.get("kind", "dialect") == "dialect"
            lines.append("Changes from the released dialect:" if dialect else "What it adds:")
            lines += [f"  {c}" for c in d["changes"]]
        if d["passed"]:
            lines.append('Next: hpcnav adapt apply --reason "..." (asks the researcher)')
        return "\n".join(lines)

    errors = [] if d["passed"] else ["the candidate didn't pass"]
    finish(o.to_dict(), as_json=as_json, text=text, errors=errors)


@adapt.command("apply")
@click.option("--name", help=NAME_HELP)
@acting()
def adapt_apply(
    name: str | None, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Ask to apply the tested candidate as a local override; waits for approval."""
    from hpcnav.actions import adapt as a

    args = _args(name=name, site=site)
    run(site, agent, as_json, lambda ctx: a.apply(ctx, reason, name=name, args=args))


@adapt.command("undo")
@click.argument("dialect", required=False)
@acting()
def adapt_undo(
    dialect: str | None, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Stop using a locally adapted dialect (default: the newest); no approval needed."""
    from hpcnav.actions import adapt as a

    args = [*([dialect] if dialect else []), *_args(site=site)]
    run(site, agent, as_json, lambda ctx: a.undo(ctx, reason, name=dialect, args=args))


@adapt.command("share")
@click.option("--name", help=NAME_HELP)
@click.option(
    "--repo",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("."),
    show_default=True,
    help="A git checkout of HPC Navigator to write the branch into.",
)
@acting()
def adapt_share(
    name: str | None,
    repo: Path,
    reason: str,
    site: str | None,
    as_json: bool,
    agent: str | None,
) -> None:
    """Write the tested dialect into a new branch for a pull request; never pushes."""
    from hpcnav.actions import adapt as a

    args = _args(name=name, repo=repo, site=site)
    run(site, agent, as_json, lambda ctx: a.share(ctx, reason, repo=repo, name=name, args=args))


@adapt.command("list")
@click.option("--site", help="The site (default: all configured).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def adapt_list(site: str | None, as_json: bool) -> None:
    """What is adapted locally, and the adaptations under way."""
    from hpcnav import adapt as core
    from hpcnav.site import SiteError, resolve_sites

    try:
        sites = resolve_sites(site)
    except SiteError as exc:
        fail(str(exc), as_json=as_json)
    rows = [core.overview(cfg.site) for cfg in sites]

    def text() -> str:
        lines = []
        for r in rows:
            if not r["applied"] and not r["work"]:
                lines.append(f"{r['site']}: nothing adapted; the released dialects are in use")
                continue
            for a in r["applied"]:
                what = (
                    f"dialect {a['name']} adapted locally"
                    if a["kind"] == "dialect"
                    else f"{a['kind'].replace('_', ' ')} {a['name']} added locally"
                )
                lines.append(
                    f"{r['site']}: {what} on {a['applied_at'][:10]}; undo: hpcnav adapt undo "
                    f"{a['name']}"
                )
            for w in r["work"]:
                kind = "" if w["kind"] == "dialect" else f" ({w['kind'].replace('_', ' ')})"
                lines.append(
                    f"{r['site']}: adaptation {w['name']}{kind}, {w['stage']} ({w['folder']})"
                )
        return "\n".join(lines)

    finish(rows, as_json=as_json, text=text)


@click.command("record")
@click.option("--name", help="Name the recording (default: the detected version, e.g. 2.26).")
@acting(reason=False)
def site_record(name: str | None, site: str | None, as_json: bool, agent: str | None) -> None:
    """Record the cluster's answers to the read-only commands, with names removed."""
    from hpcnav.actions import adapt as a

    data: dict[str, Any] = perform(site, agent, as_json, lambda ctx: a.record(ctx, name=name))
    finish(
        data,
        as_json=as_json,
        text=lambda: (
            f"Recorded {len(data['files'])} answers (version {data['version'] or 'unknown'}) "
            f"into {data['recordings']}, with names removed."
            + "".join(f"\n  note: {n}" for n in data["notes"])
        ),
    )


ADAPT_COMMANDS = [adapt]
