"""``hpcnav plugins enable`` and ``disable`` (WP2.7, part 3). Enabling a local plugin runs new
code as the researcher, so it always waits for their approval with the system dialog; what it
adds is read from its source, not run, before they decide. Disabling needs no approval."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from hpcnav import localplugins
from hpcnav.actions import (
    ActionRefused,
    Context,
    Outcome,
    _need_reason,
    _recorded,
    _request,
)
from hpcnav.adapt.additions import AdditionError, parse
from hpcnav.adapt.protect import addition_refusals


def _refusals(ctx: Context, inspection: localplugins.Inspection) -> list[str]:
    from hpcnav.actions.additions import _own_flags, _own_keys

    out = list(inspection.problems)
    family = ctx.site.scheduler.type
    for k in inspection.extension_keys:
        if k.get("family") != family:
            out.append(
                f"job setting {k.get('key')!r} is for {k.get('family')!r}, not this site's "
                f"scheduler ({family})"
            )
            continue
        try:
            addition = parse(
                {
                    "kind": "extension_key",
                    "name": "plugin-key",
                    "about": k.get("about") or "from a plugin",
                    "key": k.get("key"),
                    "value_schema": k.get("value_schema"),
                    "flag": k.get("flag"),
                    "example": k.get("example"),
                }
            )
        except AdditionError as exc:
            out.append(f"job setting {k.get('key')!r}: {exc}")
            continue
        out += [
            f"job setting {k['key']!r}: {r}"
            for r in addition_refusals(
                addition,
                site=ctx.site,
                own_keys=_own_keys(ctx.adapter),
                own_flags=_own_flags(ctx.adapter),
            )
        ]
    return out


def _words(inspection: localplugins.Inspection) -> str:
    parts = []
    if inspection.commands:
        parts.append(
            "read-only commands "
            + ", ".join(f"hpcnav local {c['name']}" for c in inspection.commands)
        )
    if inspection.extension_keys:
        parts.append(
            "job settings "
            + ", ".join(f"{k['key']} ({' '.join(k['flag'])})" for k in inspection.extension_keys)
        )
    return " and ".join(parts) or "nothing"


def enable(
    ctx: Context,
    name: str,
    reason: str | None,
    *,
    taken: Iterable[str] = (),
    args: Sequence[str] = (),
) -> Outcome:
    """Ask to enable a local plugin: it always waits for the researcher's approval."""
    with _recorded(ctx, "plugins enable", reason, args) as rec:
        reason = _need_reason(reason)
        try:
            inspection = localplugins.inspect(name, taken=taken)
        except localplugins.PluginRefused as exc:
            raise ActionRefused(str(exc)) from exc
        refused = _refusals(ctx, inspection)
        if refused:
            raise ActionRefused(
                f"plugin {name!r} can't be enabled: " + "; ".join(refused),
                fix=f"change {inspection.path}; plugins may only read and add job settings",
            )
        return _request(
            ctx,
            rec,
            action="plugin",
            stored={"plugin": inspection.to_dict()},
            gpus=0.0,
            gpu_hours=0.0,
            summary=f"enable the local plugin {name}, code that runs as you: it adds "
            f"{_words(inspection)}",
            why=["a local plugin is new code, so enabling it always needs your approval"],
            reason=reason,
        )


def carry_out(ctx: Context, stored: dict[str, Any]) -> Outcome:
    """After approval: enable exactly the file that was inspected, if it hasn't changed."""
    approved = stored["plugin"]
    name = approved["name"]
    path = localplugins.plugin_path(name)
    if not path.is_file() or localplugins.sha256(path) != approved["sha256"]:
        raise ActionRefused(
            f"{path} changed after the request, so it wasn't enabled",
            fix=f"ask again: hpcnav plugins enable {name} --reason ...",
        )
    localplugins.enable(
        {
            "name": name,
            "sha256": approved["sha256"],
            "about": approved.get("about", ""),
            "commands": approved["commands"],
            "extension_keys": approved["extension_keys"],
            "enabled_at": ctx.now().isoformat(timespec="seconds"),
        }
    )
    inspection = localplugins.Inspection(**approved)
    return Outcome(
        action="plugin",
        status="done",
        summary=f"Approved. The local plugin {name} is enabled: {_words(inspection)}; "
        f"disable it with: hpcnav plugins disable {name}",
        site=ctx.site.site,
        details={"plugin": name},
    )


def disable(ctx: Context, name: str, reason: str | None, *, args: Sequence[str] = ()) -> Outcome:
    with _recorded(ctx, "plugins disable", reason, args) as rec:
        reason = _need_reason(reason)
        try:
            localplugins.disable(name)
        except localplugins.PluginRefused as exc:
            raise ActionRefused(str(exc)) from exc
        rec.result = {"status": "disabled", "name": name}
        return Outcome(
            action="plugins disable",
            status="done",
            summary=f"The local plugin {name} is disabled; its file stays in "
            f"{localplugins.plugins_dir()}",
            site=ctx.site.site,
        )
