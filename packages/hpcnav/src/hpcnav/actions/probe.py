"""``hpcnav site probe`` (§5B.4): run the fixed read-only commands for a scheduler and save what
they answer, for drafting a site's config, its pack and an adapter. Dry run unless ``run``."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from hpcnav.actions import ActionRefused, Context, Outcome, _recorded
from hpcnav.connect import open_connection
from hpcnav.site import probes


def _family(ctx: Context, family: str | None) -> str:
    family = (family or ctx.site.scheduler.type).strip().lower()
    if family not in probes.families():
        known = ", ".join(probes.families())
        if family == "none":
            raise ActionRefused(
                f"{ctx.site.site} has scheduler.type none, so there is no family to probe",
                fix=f"say which scheduler it is: --scheduler {{{known}}}",
            )
        raise ActionRefused(
            f"there is no list of read-only commands for {family!r} yet (known: {known})",
            fix="add a module for it in hpcnav/adapters/probes/, as part of an adapter for it",
        )
    return family


def probe(
    ctx: Context, *, family: str | None = None, run: bool = False, args: Sequence[str] = ()
) -> Outcome:
    """Plan the probes, or with ``run`` run them and save the answers."""
    with _recorded(ctx, "site probe", None, args) as rec:
        fam = _family(ctx, family)
        commands, skipped = probes.plan(fam, ctx.site)
        details: dict[str, Any] = {
            "site": ctx.site.site,
            "family": fam,
            "run": run,
            "commands": [{"id": p.id, "command": p.command, "why": p.why} for p in commands],
            "skipped": skipped,
        }
        if not run:
            rec.result = {"status": "planned", "family": fam}
            return Outcome(
                action="site probe",
                status="done",
                summary=(
                    f"Would run {len(commands)} read-only {fam} commands on {ctx.site.site}. "
                    "Nothing was run; add --run to run them"
                ),
                site=ctx.site.site,
                details=details,
            )
        conn = open_connection(ctx.site)
        if conn is None:
            raise ActionRefused(
                f"{ctx.site.site} has no connection (scheduler.connection is none)",
                fix="set scheduler.connection in your site config: local_cli or ssh",
            )
        found = probes.run_probes(fam, ctx.site, conn, now=ctx.now)
        counts: dict[str, int] = {}
        for r in found["probes"]:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        said = ", ".join(f"{n} {s.replace('_', ' ')}" for s, n in sorted(counts.items()))
        warnings = [
            f"{r['id']}: {r['status'].replace('_', ' ')}"
            + (f" ({r['detail']})" if r.get("detail") else "")
            for r in found["probes"]
            if r["status"] in ("withheld", "timed_out")
        ]
        rec.result = {"status": "probed", "family": fam, "answers": counts}
        return Outcome(
            action="site probe",
            status="done",
            summary=(
                f"Ran {len(found['probes'])} read-only {fam} commands on {ctx.site.site} ({said}); "
                f"the answers, with names removed, are in {found['folder']}"
            ),
            site=ctx.site.site,
            warnings=warnings,
            details={**details, **found},
        )
