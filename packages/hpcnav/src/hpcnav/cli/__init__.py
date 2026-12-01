"""The ``hpcnav`` command. A thin layer: rules live in the core library, never here (§5A.7)."""

from __future__ import annotations

from pathlib import Path

import click

from hpcnav import __version__
from hpcnav.cli.output import fail, finish

JSON_HELP = "Print JSON (for agents and scripts)."


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="hpcnav")
def cli() -> None:
    """HPC Navigator: see what your cluster jobs, agents and data are doing."""


def main(argv: list[str] | None = None) -> None:
    """Entry point. Run under a site's command alias (a link named, say, ``apollo``), every
    command applies to that site: ``apollo doctor`` is ``hpcnav doctor --site apollo``."""
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    prog = Path(sys.argv[0]).name
    if prog not in ("hpcnav", "__main__.py") and _takes_site(args) and "--site" not in args:
        from hpcnav.site import configured_sites

        for c in configured_sites():
            if c.config is not None and c.config.command_alias == prog:
                args = [*args, "--site", c.name]
                break
    cli.main(args=args, prog_name=prog)


def _takes_site(args: list[str]) -> bool:
    """Whether the command these arguments name has a ``--site`` option."""
    cmd: click.Command = cli
    for a in args:
        if a.startswith("-") or not isinstance(cmd, click.Group) or a not in cmd.commands:
            break
        cmd = cmd.commands[a]
    return any("--site" in p.opts for p in cmd.params)


# Sites


@cli.group()
def site() -> None:
    """Configure the clusters (sites) you use."""


@site.command("list")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def site_list(as_json: bool) -> None:
    """Show your configured sites, and the sites you can add."""
    from hpcnav.site import available_sites, configured_sites, user_sites_dir

    configured = configured_sites()
    names = {c.name for c in configured}
    available = [s for s in available_sites() if s.name not in names]
    data = {
        "folder": str(user_sites_dir()),
        "configured": [
            {
                "site": c.name,
                "path": str(c.path),
                "ok": c.ok,
                "scheduler": c.config.scheduler.type if c.config else None,
                "connection": c.config.scheduler.connection if c.config else None,
                "trust": c.config.trust.label if c.config else None,
                "errors": c.errors,
                "warnings": c.warnings,
            }
            for c in configured
        ],
        "available": [{"site": s.name, "origin": s.origin, "where": s.where} for s in available],
    }

    def text() -> str:
        lines = []
        if configured:
            lines.append("Your sites:")
            for c in configured:
                if c.config:
                    cfg = c.config
                    lines.append(
                        f"  {c.name:<16} {cfg.display_name}  "
                        f"[{cfg.scheduler.type} via {cfg.scheduler.connection}, {cfg.trust.label}]"
                    )
                else:
                    lines.append(f"  {c.name:<16} not usable: {'; '.join(c.errors)}")
        else:
            lines.append(
                "No sites configured yet. hpcnav setup asks which institution you belong to "
                "and sets one up (what your university offers: hpcnav institutions)"
            )
        if available:
            lines.append(
                "You can add: " + ", ".join(s.name for s in available) + "  (hpcnav site add NAME)"
            )
        return "\n".join(lines)

    warnings = [f"{c.name}: {w}" for c in configured for w in c.warnings]
    errors = [f"{c.name}: {e}" for c in configured for e in c.errors]
    finish(data, as_json=as_json, text=text, warnings=warnings, errors=errors)


@site.command("add")
@click.argument("name")
@click.option("--force", is_flag=True, help="Replace your existing config for this site.")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def site_add(name: str, force: bool, as_json: bool) -> None:
    """Copy a site's config template to your sites folder, for you to edit."""
    from hpcnav.site import SiteConfigError, SiteError, add_site

    try:
        result = add_site(name, force=force)
    except SiteConfigError as exc:
        fail(f"the {name} template is broken: {exc}", as_json=as_json)
    except SiteError as exc:
        fail(str(exc), as_json=as_json)
    data = {
        "site": name,
        "path": str(result.path),
        "replaced": result.replaced,
        "template": str(result.source),
        "domains_suggested": result.domains_suggested,
    }
    suggest = (
        f"{name} suggests domain packs for fields of research: "
        f"{', '.join(result.domains_suggested)}. Turn one on for you with: hpcnav domain on NAME\n"
        if result.domains_suggested
        else ""
    )
    notice = (
        "HPC Navigator keeps its own files on the cluster's storage (under .hpcnav/, such as "
        "merged "
        "event files) and removes them after the retention period in this config (90 days by "
        "default). It never deletes anything else: job logs, checkpoints and research data "
        "stay yours."
    )
    finish(
        {**data, "retention_notice": notice},
        as_json=as_json,
        text=lambda: (
            f"{'Replaced' if result.replaced else 'Added'} {name}: {result.path}\n"
            f"Edit it to match your account, then check it with: hpcnav site list\n"
            + (
                f"For short commands like `{result.alias} doctor`: hpcnav site alias {name}\n"
                if result.alias
                else ""
            )
            + suggest
            + f"\n{notice}"
        ),
    )


@site.command("alias")
@click.argument("name")
@click.option("--remove", is_flag=True, help="Remove the link again.")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def site_alias(name: str, remove: bool, as_json: bool) -> None:
    """Make the site's short command, a link next to hpcnav: `apollo doctor` for the site."""
    from hpcnav.site import SiteError
    from hpcnav.site import site_alias as make

    try:
        r = make(name, remove=remove)
    except SiteError as exc:
        fail(str(exc), as_json=as_json)
    data = {"site": name, "alias": r.alias, "path": str(r.path), "changed": r.changed}
    if remove:
        words = f"Removed {r.path}" if r.changed else f"There was no {r.alias} link"
    elif r.changed:
        words = f"Added {r.path}: `{r.alias} doctor` now runs `hpcnav doctor --site {name}`"
    else:
        words = f"{r.alias} is already set up ({r.path})"
    finish({**data, "removed": remove}, as_json=as_json, text=lambda: words)


# Store


@cli.group()
def store() -> None:
    """The local store of events (SQLite, on this machine)."""


@store.command("rebuild")
@click.option(
    "--from",
    "source",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Recreate the store from the JSONL event files in this folder.",
)
@click.option(
    "--db",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Store file (default ~/.hpcnav/hpcnav.db).",
)
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def store_rebuild(source: Path | None, db: Path | None, as_json: bool) -> None:
    """Recompute job state from stored events, or recreate the store from event files."""
    from hpcnav.store import Store, rebuild_from_jsonl

    if source is None:
        with Store(db) as s:
            n = s.rebuild()
            jobs = len(s.workloads())
        finish(
            {"events": n, "jobs": jobs, "db": str(s.path)},
            as_json=as_json,
            text=lambda: f"Replayed {n} events into {jobs} jobs ({s.path})",
        )
    path, results = rebuild_from_jsonl(source, db)
    added = sum(r.added for r in results)
    bad = sum(r.bad_lines for r in results)
    warnings = [
        f"{r.path}: {r.bad_lines} lines were not valid events and were skipped"
        for r in results
        if r.bad_lines
    ]
    finish(
        {"db": str(path), "files": len(results), "events": added, "bad_lines": bad},
        as_json=as_json,
        text=lambda: (
            f"Rebuilt {path} from {len(results)} files: {added} events"
            + (
                f" (old store kept as {path.name}.bak)"
                if path.with_name(path.name + ".bak").exists()
                else ""
            )
        ),
        warnings=warnings,
    )


# Events


@cli.group()
def events() -> None:
    """Work with event files."""


@events.command("validate")
@click.argument(
    "files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def events_validate(files: tuple[Path, ...], as_json: bool) -> None:
    """Check JSONL event files against hpcnav.event/1 (for anyone writing events)."""
    from hpcnav.events import check_lines

    reports = []
    for f in files:
        with f.open(encoding="utf-8", errors="replace") as fh:
            reports.append(check_lines(fh, path=str(f)))
    data = [
        {
            "path": r.path,
            "lines": r.lines,
            "valid": r.valid,
            "problems": [{"line": n, "errors": e} for n, e in r.problems],
        }
        for r in reports
    ]

    def text() -> str:
        lines = []
        for r in reports:
            lines.append(f"{r.path}: {r.valid} of {r.lines} events valid")
            for n, errs in r.problems[:20]:
                lines.extend(f"  line {n}: {e}" for e in errs)
            if len(r.problems) > 20:
                lines.append(f"  ... and {len(r.problems) - 20} more lines with problems")
        return "\n".join(lines)

    errors = [f"{r.path}: {len(r.problems)} invalid lines" for r in reports if r.problems]
    finish(data, as_json=as_json, text=text, errors=errors)


from hpcnav.cli.act import ACT_COMMANDS  # noqa: E402
from hpcnav.cli.adapt import ADAPT_COMMANDS, site_record  # noqa: E402
from hpcnav.cli.doctor import doctor, env  # noqa: E402
from hpcnav.cli.domains import DOMAIN_COMMANDS  # noqa: E402
from hpcnav.cli.institutions import institutions  # noqa: E402
from hpcnav.cli.kit import site_new, site_probe  # noqa: E402
from hpcnav.cli.plugins import PLUGIN_COMMANDS  # noqa: E402
from hpcnav.cli.read import READ_COMMANDS  # noqa: E402
from hpcnav.cli.serve import serve  # noqa: E402
from hpcnav.cli.setup import setup  # noqa: E402
from hpcnav.cli.sync import sync  # noqa: E402

cli.add_command(doctor)
cli.add_command(env)
cli.add_command(serve)
cli.add_command(setup)
cli.add_command(institutions)
cli.add_command(sync)
site.add_command(site_record)
site.add_command(site_new)
site.add_command(site_probe)
for _command in [
    *READ_COMMANDS,
    *ACT_COMMANDS,
    *ADAPT_COMMANDS,
    *PLUGIN_COMMANDS,
    *DOMAIN_COMMANDS,
]:
    cli.add_command(_command)


@cli.command("agent-files")
@click.option("--site", help="The site (default: the only one configured).")
@click.option(
    "--out",
    type=click.Path(file_okay=False, path_type=Path),
    help="Folder to write into: claude/ (skill, how-to pages, settings) and codex/ (AGENTS.md, "
    "how-to pages, rules).",
)
@click.option(
    "--install",
    is_flag=True,
    help="Install them again where hpcnav setup put them, for each app it set up.",
)
@click.option(
    "--no-domains",
    is_flag=True,
    help="Leave out the domain packs you turned on (for files shared with others).",
)
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def agent_files(
    site: str | None, out: Path | None, install: bool, no_domains: bool, as_json: bool
) -> None:
    """Write the Claude skill, AGENTS.md for Codex, how-to pages and recommended settings."""
    from hpcnav import domains
    from hpcnav.agentfiles import build, installed, reinstall, write
    from hpcnav.site import SiteError, resolve_sites, site_pack

    if install:
        if not installed():
            fail(
                "hpcnav setup hasn't installed agent files on this computer yet",
                as_json=as_json,
                fix="run hpcnav setup, or write them with --out DIR",
            )
        changes, problems = reinstall(cli, site)
        finish(
            {"files": [{"path": str(c.path), "action": c.action} for c in changes]},
            as_json=as_json,
            warnings=problems,
            text=lambda: "\n".join(f"{c.action}: {c.path}" for c in changes) or "Nothing to do.",
        )
    if out is None:
        fail("say where: --out DIR, or --install", as_json=as_json)
    on, problems = ([], []) if no_domains else domains.enabled()
    try:
        [cfg] = resolve_sites(site, acting=True)
        files = build(cfg, site_pack(cfg.site), cli, on)
    except SiteError as exc:
        fail(str(exc), as_json=as_json)
    paths = write(files, out)
    finish(
        {"site": cfg.site, "files": [str(p) for p in paths], "domains": [d.name for d in on]},
        as_json=as_json,
        warnings=problems,
        text=lambda: (
            "Wrote:\n"
            + "\n".join(f"  {p}" for p in paths)
            + "\nInstall: see agent-settings/README.md in the repository."
        ),
    )
