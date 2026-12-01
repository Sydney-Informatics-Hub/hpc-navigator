"""``hpcnav domain``: the domain packs (WP2.8), support for each field of research. Each
researcher turns on their own; turning one on or off changes only templates, known errors, tool
profiles, progress readers, the glossary and the agent files."""

from __future__ import annotations

from typing import Any

import click

from hpcnav.cli.act import JSON_HELP
from hpcnav.cli.output import fail, finish


def _suggested() -> list[str]:
    from hpcnav import domains
    from hpcnav.site import configured_sites

    return domains.suggested([s.config for s in configured_sites() if s.config])


@click.group()
def domain() -> None:
    """Support for your field of research (domain packs): list, show, on, off."""


@domain.command("list")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def domain_list(as_json: bool) -> None:
    """The domain packs there are, which you turned on, and which your sites suggest."""
    from hpcnav import domains

    try:
        chosen = domains.chosen()
    except domains.DomainError as exc:
        fail(str(exc), as_json=as_json, fix=f"fix {domains.config_path()}")
    suggested = _suggested()
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for name, origin in domains.available().items():
        row: dict[str, Any] = {
            "name": name,
            "on": name in chosen,
            "suggested": name in suggested,
            "from": origin,
        }
        try:
            d = domains.load(name)
        except domains.DomainError as exc:
            problems.append(str(exc))
        else:
            row.update(title=d.info.title, about=d.info.about)
        rows.append(row)
    problems += [
        f"{n} is on but there is no such domain pack"
        for n in chosen
        if n not in {r["name"] for r in rows}
    ]

    def text() -> str:
        if not rows:
            return "No domain packs."
        lines = []
        for r in rows:
            state = "on" if r["on"] else "off"
            hint = "; suggested by your site" if r["suggested"] and not r["on"] else ""
            lines.append(f"{r['name']} ({state}{hint}): {r.get('about', '')}".rstrip())
        lines.append("Turn one on: hpcnav domain on NAME   (details: hpcnav domain show NAME)")
        return "\n".join(lines)

    finish(rows, as_json=as_json, text=text, warnings=problems)


@domain.command("show")
@click.argument("name")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def domain_show(name: str, as_json: bool) -> None:
    """What a domain pack holds: templates, tool profiles, known errors, images, glossary."""
    from hpcnav import domains

    try:
        d = domains.load(name)
    except domains.DomainError as exc:
        fail(str(exc), as_json=as_json)
    data = {
        "name": d.name,
        "title": d.info.title,
        "about": d.info.about,
        "owners": [o.model_dump(exclude_none=True) for o in d.info.owners],
        "on": name in domains.chosen(),
        "templates": [{"template": t.full_name, "about": t.about} for t in d.templates],
        "profiles": [
            {
                "id": p.id,
                "tool": p.tool,
                "busy_pct": [p.gpu.busy_pct.low, p.gpu.busy_pct.high],
                "fraction_enough": p.gpu.fraction_enough,
                "source": p.source.tag,
                "applied": p.source.drives_behaviour,
            }
            for p in d.profiles
        ],
        "known_errors": [
            {"id": e.id, "cause": e.cause, "fix": e.fix, "source": e.source.tag} for e in d.errors
        ],
        "images": [{"tool": i.tool, "image": i.image, "about": i.about} for i in d.images],
        "glossary": [{"word": t.word, "definition": t.definition} for t in d.glossary],
        "progress_readers": [
            {"reader": r.reader, "tool": r.tool, "files": r.files, "unit": r.unit}
            for r in d.readers
        ],
    }

    def text() -> str:
        lines = [f"{d.info.title} ({d.name}, {'on' if data['on'] else 'off'}): {d.info.about}"]
        lines.append("Templates (hpcnav new-job NAME):")
        lines += [f"  {t.full_name:<34} {t.about}" for t in d.templates]
        lines.append("Tool profiles (an inferred one is shown, not applied):")
        lines += [
            f"  {p.tool:<14} GPU busy {p.gpu.busy_pct.low:g}-{p.gpu.busy_pct.high:g} %"
            + ("; a fraction is enough" if p.gpu.fraction_enough else "")
            + f" ({p.source.tag})"
            for p in d.profiles
        ]
        lines.append("Suggested images:")
        lines += [f"  {i.tool:<14} {i.image}" for i in d.images]
        lines.append(f"Known errors: {len(d.errors)}; glossary terms: {len(d.glossary)}")
        return "\n".join(lines)

    finish(data, as_json=as_json, text=text)


def _after() -> str:
    from hpcnav.agentfiles import installed, reinstall_note
    from hpcnav.cli import cli

    if installed():
        return (
            reinstall_note(cli).removeprefix("; ").capitalize() or "Your agent's files are current."
        )
    return (
        "To update your agent's skill and AGENTS.md: hpcnav agent-files --install after "
        "hpcnav setup, or hpcnav agent-files --out DIR (see agent-settings/README.md)"
    )


@domain.command("on")
@click.argument("name")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def domain_on(name: str, as_json: bool) -> None:
    """Turn a domain pack on for you: its templates, tool profiles, known errors and more."""
    from hpcnav import domains

    try:
        d = domains.turn_on(name)
    except domains.DomainError as exc:
        fail(str(exc), as_json=as_json)
    finish(
        {"name": name, "on": True, "config": str(domains.config_path())},
        as_json=as_json,
        text=lambda: (
            f"{d.info.title} is on for you: {len(d.templates)} templates "
            f"(hpcnav new-job), {len(d.profiles)} tool profiles, {len(d.errors)} known errors.\n"
            + _after()
        ),
    )


@domain.command("off")
@click.argument("name")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def domain_off(name: str, as_json: bool) -> None:
    """Turn a domain pack off for you. Changes nothing else."""
    from hpcnav import domains

    try:
        changed = domains.turn_off(name)
    except domains.DomainError as exc:
        fail(str(exc), as_json=as_json)
    finish(
        {"name": name, "on": False, "changed": changed},
        as_json=as_json,
        text=lambda: f"{name} is off for you.\n" + _after() if changed else f"{name} was off.",
    )


DOMAIN_COMMANDS = [domain]
