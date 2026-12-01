"""``hpcnav institutions``: which clusters and other facilities your university or institute
offers, and how to get in, before you have set anything up. It reads pages on this machine
(``hpcnav.institutions``) and sends nothing anywhere."""

from __future__ import annotations

import datetime as _dt
from typing import Any

import click

from hpcnav import institutions as inst
from hpcnav.cli.act import JSON_HELP
from hpcnav.cli.output import fail, finish
from hpcnav.site.pack import Source


def _site_state(site: str | None, configured: set[str], available: set[str]) -> str | None:
    if site is None:
        return None
    if site in configured:
        return "configured"
    return "available" if site in available else "missing"


def _source_words(s: Source) -> str:
    if s.tag == "docs":
        return f"docs, {s.url}"
    if s.tag == "observed":
        return f"observed {s.date}" + (f" ({s.command})" if s.command else "")
    if s.tag == "confirmed":
        return f"confirmed by {s.by}, {s.date}"
    return "a guess"


def _facility(f: inst.Facility, configured: set[str], available: set[str]) -> dict[str, Any]:
    data: dict[str, Any] = f.model_dump(mode="json")
    data["site_state"] = _site_state(f.site, configured, available)
    data["confirmed"] = f.source.drives_behaviour
    return data


@click.command("institutions")
@click.argument("institution", required=False)
@click.option("--json", "as_json", is_flag=True, help=JSON_HELP)
def institutions(institution: str | None, as_json: bool) -> None:
    """Which clusters your university offers and how to get in; no setup needed.

    Without a name, lists the institutions that have a page. With one, shows its facilities:
    what each is, who may use it, the route in, and the HPC Navigator site to add.
    """
    pages = inst.listed()
    if institution is None:
        _list(pages, as_json)
    found = next((p for p in pages if p.id == institution), None)
    if found is None:
        known = ", ".join(p.id for p in pages) or "none"
        fail(
            f"no institution page called {institution!r} (available: {known})",
            as_json=as_json,
            fix="write yours: see institutions/README.md in the HPC Navigator repository",
        )
    if found.institution is None:
        fail(found.error or f"{institution} cannot be read", as_json=as_json)
    _show(found.institution, as_json)


def _list(pages: list[inst.Listed], as_json: bool) -> None:
    today = _dt.date.today()
    rows = [
        {
            "institution": p.id,
            "name": p.institution.name if p.institution else None,
            "facilities": len(p.institution.facilities) if p.institution else None,
            "updated": str(p.institution.updated) if p.institution else None,
            "stale": p.institution.stale(today) if p.institution else None,
            "origin": p.origin,
            "error": p.error,
        }
        for p in pages
    ]

    def text() -> str:
        if not rows:
            return "No institution pages yet. To add yours: institutions/README.md"
        lines = ["Institutions with a page:"]
        for r in rows:
            if r["error"]:
                lines.append(f"  {r['institution']:<12} not readable: {r['error']}")
                continue
            old = ", may be out of date" if r["stale"] else ""
            lines.append(
                f"  {r['institution']:<12} {r['name']}  "
                f"({r['facilities']} facilities, last reviewed {r['updated']}{old})"
            )
        lines.append(
            "Show one: hpcnav institutions NAME   (yours not here? institutions/README.md)"
        )
        return "\n".join(lines)

    warnings = [f"{r['institution']}: may be out of date" for r in rows if r["stale"]]
    errors = [f"{r['institution']}: {r['error']}" for r in rows if r["error"]]
    finish(rows, as_json=as_json, text=text, warnings=warnings, errors=errors)


def _show(page: inst.Institution, as_json: bool) -> None:
    from hpcnav.site import configured_sites

    configured = {c.name for c in configured_sites()}
    available = inst.known_sites()
    stale = page.stale(_dt.date.today())
    data: dict[str, Any] = {
        "institution": page.institution,
        "name": page.name,
        "updated": str(page.updated),
        "stale": stale,
        "facilities": [_facility(f, configured, available) for f in page.facilities],
        "contacts": [c.model_dump(mode="json") for c in page.contacts],
        "text": page.text,
    }

    def text() -> str:
        lines = [f"{page.name} (last reviewed {page.updated})"]
        if stale:
            lines.append(
                f"This page has not been reviewed for over {inst.STALE_AFTER_DAYS} days: access "
                "routes and rates change, so check it against the institution's own pages."
            )
        for f in data["facilities"]:
            guess = "" if f["confirmed"] else "  [unconfirmed: a guess]"
            lines += ["", f"{f['name']} ({f['kind']}){guess}", f"  {f['about']}"]
            if f["eligible"]:
                lines.append(f"  Who can use it: {f['eligible']}")
            if f["access"]:
                lines.append(f"  How to get in: {f['access']}")
            if f["site"]:
                state = f["site_state"]
                lines.append(
                    f"  In HPC Navigator: hpcnav access --site {f['site']}"
                    if state == "configured"
                    else f"  In HPC Navigator: hpcnav site add {f['site']}"
                    if state == "available"
                    else f"  In HPC Navigator: no site called {f['site']} is installed here"
                )
            if f["url"]:
                lines.append(f"  More: {f['url']}")
            lines.append(f"  Source: {_source_words(Source.model_validate(f['source']))}")
        if page.contacts:
            lines += ["", "Contacts:"]
            lines += [f"  {c.name}: {c.about} ({c.url or c.email})" for c in page.contacts]
        lines += ["", page.text.rstrip("\n")]
        return "\n".join(lines)

    unconfirmed = [f"{e.id}: a guess, not confirmed" for e in page.unconfirmed()]
    finish(
        data,
        as_json=as_json,
        text=text,
        warnings=unconfirmed + (["may be out of date"] if stale else []),
    )
