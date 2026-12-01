"""``hpcnav plugins`` and ``hpcnav local`` (WP2.7, part 3): the researcher's own read-only
commands. Enabling one waits for approval (exit 3); running one only reads."""

from __future__ import annotations

from typing import Any

import click

from hpcnav.cli.act import JSON_HELP, _args, acting, run
from hpcnav.cli.output import finish


def _taken() -> set[str]:
    from hpcnav.cli import cli

    return set(cli.commands)


@click.group()
def plugins() -> None:
    """Your own read-only commands (local plugins): list, enable (needs approval), disable."""


@plugins.command("list")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def plugins_list(as_json: bool) -> None:
    """Plugins in ~/.hpcnav/plugins/: enabled or not, and what each adds (read, not run)."""
    from hpcnav import localplugins

    rows: list[dict[str, Any]] = []
    approved = {r["name"]: r for r in localplugins.enabled()}
    folder = localplugins.plugins_dir()
    names = sorted({p.stem for p in folder.glob("*.py")} | set(approved)) if folder.is_dir() else []
    names = names or sorted(approved)
    for name in names:
        row: dict[str, Any] = {"name": name, "enabled": name in approved}
        if name in approved:
            row["state"] = localplugins.state(approved[name])
        try:
            found = localplugins.inspect(name, taken=_taken())
        except localplugins.PluginRefused as exc:
            row["problems"] = [str(exc)]
        else:
            row.update(
                about=found.about,
                commands=[c["name"] for c in found.commands],
                extension_keys=[k.get("key") for k in found.extension_keys],
                problems=found.problems,
            )
        rows.append(row)

    def text() -> str:
        if not rows:
            return f"No local plugins (put one in {folder}; see hpcnav.plugin_api)."
        lines = []
        for r in rows:
            state = (
                "enabled"
                if r.get("state") == "ok"
                else f"enabled, but {r['state']}: not loaded"
                if r["enabled"]
                else "not enabled"
            )
            adds = ", ".join(f"local {c}" for c in r.get("commands", []))
            lines.append(f"{r['name']} ({state}): {r.get('about') or ''} [{adds}]".rstrip())
            lines += [f"  problem: {p}" for p in r.get("problems", [])]
        return "\n".join(lines)

    finish(rows, as_json=as_json, text=text)


@plugins.command("enable")
@click.argument("name")
@acting()
def plugins_enable(
    name: str, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Ask to enable a local plugin; waits for the researcher's approval."""
    from hpcnav.actions import plugins as p

    args = [name, *_args(site=site)]
    taken = _taken()
    run(site, agent, as_json, lambda ctx: p.enable(ctx, name, reason, taken=taken, args=args))


@plugins.command("disable")
@click.argument("name")
@acting()
def plugins_disable(
    name: str, reason: str, site: str | None, as_json: bool, agent: str | None
) -> None:
    """Disable a local plugin; no approval needed."""
    from hpcnav.actions import plugins as p

    args = [name, *_args(site=site)]
    run(site, agent, as_json, lambda ctx: p.disable(ctx, name, reason, args=args))


@click.command("local", context_settings={"ignore_unknown_options": True})
@click.argument("command")
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
@click.option("--site", help="One site (default: every configured site).")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
@click.option("--agent", help="The agent app running this (default: detected).")
def local(
    command: str, args: tuple[str, ...], site: str | None, as_json: bool, agent: str | None
) -> None:
    """Run a read-only command from an enabled local plugin (hpcnav plugins list)."""
    from hpcnav import localplugins
    from hpcnav.cli.read import Out, execute
    from hpcnav.queries import SiteView

    taken = _taken()

    def body(view: SiteView, out: Out) -> None:
        try:
            result = localplugins.run_command(command, view, list(args), taken=taken)
        except localplugins.PluginRefused as exc:
            out.errors.append(str(exc))
            return
        out.data.append({"site": view.site.site, "command": command, "result": result})
        out.text.append(result if isinstance(result, str) else _text(result))

    execute(
        f"local {command}", {"args": " ".join(args)}, body, site=site, as_json=as_json, agent=agent
    )


def _text(result: Any) -> str:
    import json

    return json.dumps(result, indent=2, default=str)


PLUGIN_COMMANDS = [plugins, local]
