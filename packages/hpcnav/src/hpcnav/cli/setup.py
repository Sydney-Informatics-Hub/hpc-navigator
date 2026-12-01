"""``hpcnav setup``: over ``hpcnav.setup``. It asks one question per run, for the agent to put to
the researcher in the chat, and acts only with ``--run``."""

from __future__ import annotations

import contextlib
import sqlite3
from dataclasses import asdict
from typing import Any

import click

from hpcnav.cli.output import fail, finish

JSON_HELP = "Print JSON (for agents and scripts)."

BUSY = (
    "setup is done, but doctor's results weren't kept: HPC Navigator's local store was busy for "
    "more than 5 s. Another hpcnav process using the same HPC Navigator home, such as a dashboard "
    "left running, may be stuck: stop it and start the dashboard again (hpcnav serve)"
)
"""Seen 2026-11-02: a dashboard left running while its home was deleted and made again held
the store's write lock, and setup ended in a traceback after writing everything."""

# What the agent running setup is told with each answer. Setup runs before any agent file is in
# place (a Codex thread, 2026-11-02, answered every question itself from a config it found), so
# the output itself says whose answers these are.
FOR_AGENT = {
    "question": "Ask the researcher this question in the chat, in plain words, with its "
    "choices, and wait for their reply. Don't answer it yourself, not from files or settings on "
    "this computer (another HPC Navigator home included), their email or what you guess. Then "
    "run `next` with their answer in place of VALUE.",
    "stopped": "Tell the researcher this in plain words. Setup can't go on until they have done "
    "it; don't do it for them.",
    "ready": "Tell the researcher in a sentence or two what this will change, then run `next` "
    "(their app asks them to allow it).",
    "done": "Tell the researcher it is set up, and relay any warnings in plain words: signing in "
    "and the VPN are their steps. Then follow `next_steps`.",
}


@click.command("setup")
@click.option("--institution", help="Your university or institute (hpcnav institutions), or none.")
@click.option("--site", help="The cluster to set up, when the institution has several.")
@click.option(
    "--has-access/--no-access",
    "has_access",
    default=None,
    help="Whether you already have an account on the cluster.",
)
@click.option(
    "--answer",
    "answers",
    multiple=True,
    metavar="ID=VALUE",
    help="An answer to one of the site's questions, such as project=NAME; repeat for more.",
)
@click.option(
    "--app",
    type=click.Choice(["claude", "codex", "none"]),
    help="The AI app to write the agent files for (default: the one running this).",
)
@click.option("--run", is_flag=True, help="Do it. Without this, only say what would be done.")
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def setup(
    institution: str | None,
    site: str | None,
    has_access: bool | None,
    answers: tuple[str, ...],
    app: str | None,
    run: bool,
    as_json: bool,
) -> None:
    """Set HPC Navigator up for you: asks your institution first, then what the cluster needs.

    For an AI agent: each run returns one question for the researcher. Ask them in the chat and
    run `next` with their answer; never answer a question yourself.
    """
    from hpcnav import agents
    from hpcnav.setup import Answers, SetupError, plan

    values: dict[str, str] = {}
    for item in answers:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            fail(f"--answer takes ID=VALUE, not {item!r}", as_json=as_json)
        values[key.strip()] = value
    try:
        p = plan(
            Answers(institution, site, has_access, values, app),
            detected_app=agents.detect().app,
        )
    except SetupError as exc:
        fail(str(exc), as_json=as_json)
    base: dict[str, Any] = {
        "answers": asdict(p.answers),
        "institution": p.institution.name if p.institution else None,
        "question": None,
        "stopped": None,
        "done": False,
    }
    if p.question is not None:
        q = p.question
        data = {
            **base,
            "question": asdict(q),
            "next": f"{p.command()} {q.answer_with}",
            "for_agent": FOR_AGENT["question"],
        }
        options = "".join(
            f"\n  {c.value}: {c.label}" + (f" ({c.about})" if c.about else "") for c in q.choices
        )
        hint = f"\n{q.help}" if q.help else ""
        suggested = f"\nSuggested: {q.suggested}" if q.suggested else ""
        finish(
            data,
            as_json=as_json,
            warnings=p.warnings,
            text=lambda: (
                f"{q.ask}{options}{hint}{suggested}\nThen: {data['next']}"
                f"\n(For an AI agent: {FOR_AGENT['question']})"
            ),
        )
    if p.stopped is not None:
        stopped = p.stopped
        finish(
            {**base, "stopped": stopped, "for_agent": FOR_AGENT["stopped"]},
            as_json=as_json,
            text=lambda: stopped,
        )
    _ready(p, run=run, as_json=as_json, base=base)


def _ready(p: Any, *, run: bool, as_json: bool, base: dict[str, Any]) -> None:
    from hpcnav import agentfiles, domains
    from hpcnav.cli import cli
    from hpcnav.setup import SetupError, remember_institution, site_config_text, write_site_config
    from hpcnav.site import site_pack
    from hpcnav.site.config import parse_site_config
    from hpcnav.yamlio import load_yaml

    site: str = p.answers.site
    warnings: list[str] = list(p.warnings)
    try:
        if run:
            config = write_site_config(site, p.fields, dry=False)
            cfg, _ = parse_site_config(load_yaml(config.path.read_text(encoding="utf-8")))
        else:
            config = write_site_config(site, p.fields, dry=True)
            _, _, text = site_config_text(site, p.fields)
            cfg, _ = parse_site_config(load_yaml(text))
    except SetupError as exc:
        fail(str(exc), as_json=as_json)
    remembered = remember_institution(p.answers.institution, dry=not run)
    on, problems = domains.enabled()
    warnings += problems
    changes: list[agentfiles.Change] = []
    if p.answers.app in agentfiles.APPS_HOMES:
        files = agentfiles.build(cfg, site_pack(site), cli, on)
        home = agentfiles.APPS_HOMES[p.answers.app]()
        try:
            changes = agentfiles.install(files, p.answers.app, site, dry=not run)
            if run:
                agentfiles.remember_installed(p.answers.app, site)
        except OSError as exc:
            warnings.append(
                f"couldn't write the agent files in {home}: {exc}. Write them to a folder with "
                f"`hpcnav agent-files --site {site} --out FOLDER` and copy them in"
            )
    warnings += [f"{c.path}: {c.note}" for c in changes if c.action == "skip" and c.note]
    files_list = [
        {"path": str(config.path), "action": config.action, "note": ", ".join(config.changed)}
        if config.changed
        else {"path": str(config.path), "action": config.action, "note": None},
        *({"path": str(c.path), "action": c.action, "note": c.note} for c in changes),
    ]
    data: dict[str, Any] = {
        **base,
        "site": site,
        "fields": p.fields,
        "defaults_used": p.used_defaults,
        "institution_remembered": remembered,
        "files": files_list,
    }
    if not run:
        data["next"] = f"{p.command()} --run"
        data["for_agent"] = FOR_AGENT["ready"]

        def preview() -> str:
            lines = [f"Ready to set up {cfg.display_name}. With --run, setup will:"]
            for f in files_list:
                if f["action"] != "unchanged":
                    note = f" ({f['note']})" if f["note"] else ""
                    lines.append(f"  {f['action']} {f['path']}{note}")
            for field_, value in p.fields.items():
                lines.append(f"  set {field_}: {value}")
            lines.append("  run hpcnav doctor")
            lines.append(f"Then: {data['next']}")
            return "\n".join(lines)

        finish(data, as_json=as_json, warnings=warnings, text=preview)

    data["doctor"] = _doctor(site)
    if not data["doctor"]["stored"]:
        warnings.append(BUSY)
    warnings += [
        f"doctor: {c['title']}: {c['message']}" + (f" (fix: {c['fix']})" if c["fix"] else "")
        for c in data["doctor"]["problems"]
    ]
    data["done"] = True
    data["next_steps"] = _next_steps(cfg, p.answers.app, on)
    data["for_agent"] = FOR_AGENT["done"]
    _record(site, p)

    def done() -> str:
        lines = [f"{cfg.display_name} is set up."]
        for f in files_list:
            if f["action"] in ("create", "update"):
                lines.append(f"  {'Wrote' if f['action'] == 'create' else 'Updated'} {f['path']}")
        if data["doctor"]["worst"] == "pass":
            lines.append("Doctor: everything is in place.")
        lines += [f"Next: {s}" for s in data["next_steps"]]
        return "\n".join(lines)

    finish(data, as_json=as_json, warnings=warnings, text=done)


def _doctor(site: str) -> dict[str, Any]:
    """``hpcnav doctor`` for the site, recorded as doctor records it; its problems, in short."""
    from hpcnav import adapt
    from hpcnav.cluster import open_adapter
    from hpcnav.doctor import result_events, run_configured, stored_storage
    from hpcnav.site import configured_sites
    from hpcnav.store import Store

    entries = [c for c in configured_sites() if c.name == site]
    stored = True
    with Store() as store:
        report = run_configured(entries, open_adapter=open_adapter, storage=stored_storage(store))
        try:
            store.add_many(ev for r in report.sites for ev in result_events(r))
            for r in report.sites:
                if r.drift is not None:
                    adapt.note(store, r.site, r.drift)
        except sqlite3.OperationalError:  # "database is locked": see BUSY
            stored = False
    [r] = report.sites
    return {
        "stored": stored,
        "worst": r.worst,
        "problems": [
            {"title": c.title, "status": c.status, "message": c.message, "fix": c.fix}
            for c in r.checks
            if c.status != "pass"
        ],
    }


def _next_steps(cfg: Any, app: str | None, on: list[Any]) -> list[str]:
    steps = [
        "Start the dashboard: hpcnav serve --no-open (in the background), and open "
        "http://127.0.0.1:8765/ beside the chat."
    ]
    if app == "claude":
        steps.append(
            f"If Claude doesn't list the hpcnav-{cfg.site} skill yet, start a new conversation."
        )
    elif app == "codex":
        steps.append("Restart Codex so it reads the new rules.")
    names = {d.name for d in on}
    for d in cfg.domains_suggested:
        if d not in names:
            steps.append(
                f"{cfg.display_name} suggests the {d} pack: if that's your field, "
                f"hpcnav domain on {d}, then run setup again to add it to the agent files."
            )
    return steps


def _record(site: str, p: Any) -> None:
    """Every setup that acts is recorded as an ``agent.action``, names removed."""
    from hpcnav import agents
    from hpcnav.events import new
    from hpcnav.redact import redact
    from hpcnav.store import Store

    who = agents.detect()
    with Store() as store, contextlib.suppress(sqlite3.OperationalError):
        store.add(
            new(
                "agent.action",
                site=site,
                source="cli",
                payload={
                    "command": "hpcnav setup",
                    "args": [redact(a) for a in p.command().split()[2:]] + ["--run"],
                    "agent": who.app,
                    "session": who.session,
                    "result": "ok",
                },
            )
        )
