"""``hpcnav site new`` and ``hpcnav site probe`` (§5B.4): the site kit's commands for starting a
site folder and probing its cluster. Both suit an agent: ``--json``, a dry run unless ``--run``,
no prompts, exit codes 0 (fine), 1 (warnings), 2 (failed), safe to run twice."""

from __future__ import annotations

from pathlib import Path

import click

from hpcnav.cli.act import JSON_HELP, _args, acting, perform
from hpcnav.cli.output import fail, finish

RUN_HELP = "Do it. Without --run, only says what it would do."


@click.command("new")
@click.argument("name")
@click.option(
    "--scheduler",
    required=True,
    help="The scheduler's family, as its adapter or `hpcnav site probe` names it.",
)
@click.option("--display-name", help='The cluster and its institution, e.g. "Katana, UNSW".')
@click.option(
    "--out",
    type=click.Path(file_okay=False, path_type=Path),
    help="The folder to create (default: sites/NAME in a source checkout, else this machine's "
    "own site folders).",
)
@click.option("--run", "do_run", is_flag=True, help=RUN_HELP)
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def site_new(
    name: str,
    scheduler: str,
    display_name: str | None,
    out: Path | None,
    do_run: bool,
    as_json: bool,
) -> None:
    """Start a site folder for a cluster from the template (config, pack, questions).

    Writes site.yaml, an empty pack/ and questions.md, the questions only the site can answer.
    """
    from hpcnav.site import SiteConfigError, SiteError
    from hpcnav.site.kit import new_site

    try:
        r = new_site(name, scheduler, display_name=display_name, out=out, run=do_run)
    except (SiteError, SiteConfigError) as exc:
        fail(str(exc), as_json=as_json)
    data = {
        "site": r.site,
        "folder": str(r.folder),
        "where": r.where,
        "scheduler": r.family,
        "scheduler_type": r.scheduler_type,
        "connection": r.connection,
        "files": r.files,
        "created": r.created,
        "exists": r.exists,
        "run": do_run,
        "notes": r.notes,
        "next_steps": r.next_steps,
    }

    def text() -> str:
        if r.exists:
            head = f"{r.folder} is already a site folder; nothing was changed."
        elif r.created:
            head = f"Created {r.folder} ({len(r.files)} files)."
        else:
            head = (
                f"Would create {r.folder} ({len(r.files)} files: {', '.join(r.files)}). "
                "Nothing was written; add --run to write it."
            )
        if r.exists:
            return head
        lines = [head, *(f"Note: {n}" for n in r.notes)]
        lines += ["Next:", *(f"  {i}. {s}" for i, s in enumerate(r.next_steps, 1))]
        return "\n".join(lines)

    finish(data, as_json=as_json, text=text)


@click.command("probe")
@click.argument("name", required=False)
@click.option(
    "--scheduler",
    help="The scheduler's family, when the site's scheduler.type is none.",
)
@click.option("--run", "do_run", is_flag=True, help=RUN_HELP)
@acting(reason=False)
def site_probe(
    name: str | None,
    scheduler: str | None,
    do_run: bool,
    site: str | None,
    as_json: bool,
    agent: str | None,
) -> None:
    """Run read-only commands on a cluster and save the answers, for drafting its site.

    A fixed list per scheduler (versions, help text, partitions, your own jobs). The answers
    are saved with names removed, for drafting the site's config, pack and adapter.
    """
    from hpcnav.actions import probe as action

    if name and site and name != site:
        fail(f"{name!r} and --site {site!r} name different sites", as_json=as_json)
    site = name or site
    args = _args(scheduler=scheduler, run=do_run, site=site)
    o = perform(
        site,
        agent,
        as_json,
        lambda ctx: action.probe(ctx, family=scheduler, run=do_run, args=args),
    )

    def text() -> str:
        lines = [o.summary + "."]
        d = o.details
        if d["run"]:
            for r in d["probes"]:
                lines.append(f"  {r['status']:<9} {r['command']}")
        else:
            lines += [f"  {c['command']}   ({c['why']})" for c in d["commands"]]
        lines += [f"  left out: {s}" for s in d["skipped"]]
        return "\n".join(lines)

    finish(o.to_dict(), as_json=as_json, text=text, warnings=o.warnings)
