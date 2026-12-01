"""``hpcnav adapt`` (WP2.7, part 1): adapt to a cluster change with one approval.

``start`` records the cluster's read-only answers and hands the agent a work folder with a
candidate dialect to edit; ``test`` checks the candidate (schema, the protected core, the shared
contract suite on the recordings, every recorded workload read without an unknown field or
state, and one free CPU-only job submitted and stopped where those are free); ``apply`` asks
for the researcher's approval, and approving installs it as a local override; ``undo`` goes
back to the released dialect, with no approval: it only returns to what was released.
``share`` writes the dialect and recordings into a branch of a checkout, never pushing.

Part 2: ``start --kind KIND --name NAME`` makes a work folder for a data addition instead (a
known error, a fact, a template, a GPU preset, transfer settings, a job setting); the same
``test``, ``apply``, ``undo`` and ``share`` handle it (``hpcnav.actions.additions``).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

import hpcnav
from hpcnav import adapt
from hpcnav.actions import (
    ActionRefused,
    Context,
    Outcome,
    _need_reason,
    _recorded,
    _request,
)
from hpcnav.adapt.additions import KIND_WORDS
from hpcnav.adapt.protect import dialect_refusals, file_refusals
from hpcnav.adapt.scrub import ScrubRefused
from hpcnav.adapters.base import AdapterError, NotSupported, SchedulerAdapter
from hpcnav.contract import Harness, run_contract
from hpcnav.dialects import (
    ACTING_FLAGS,
    Dialect,
    DialectAdapter,
    load_dialect,
    load_dialects,
    pick_dialect,
)
from hpcnav.jobspec import JobSpec, load_spec, parse_spec
from hpcnav.resources import schema_dir, templates_dir
from hpcnav.states import State
from hpcnav.yamlio import YAMLError, dump_yaml, load_yaml

SCHEMA = schema_dir() / "dialect" / "v1" / "dialect.schema.json"
LIVE_FIND_TRIES = 10
LIVE_FIND_WAIT_S = 3.0
LIVE_SETTLE_TRIES = 20
"""After the stop, how often to look (3 s apart) for the job to settle: a scheduler may read a
phase of its own, such as Stopping, for about 20 s first (seen live 2026-10-26)."""
HALTED = (State.STOPPED, State.SUSPENDED)


def _adapter(ctx: Context) -> DialectAdapter:
    a = ctx.adapter
    if not isinstance(a, DialectAdapter) or not hasattr(a, "record"):
        raise ActionRefused(
            f"the {ctx.site.scheduler.type} adapter can't record the cluster's answers, so it "
            "can't adapt itself; a new dialect for it comes through review"
        )
    return a


def _folder(ctx: Context, name: str | None) -> Path:
    folder = adapt.work_dir(ctx.site.site, name) if name else adapt.latest_work(ctx.site.site)
    if folder is None or not adapt.is_work(folder):
        raise ActionRefused(
            f"no adaptation {name + ' ' if name else ''}is under way for {ctx.site.site}",
            fix="start one with: hpcnav adapt start --reason ...",
        )
    return folder


def _meta(folder: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((folder / "recordings" / "meta.json").read_text())
    return data


def _released(adapter: DialectAdapter, version: str) -> Dialect:
    """The bundled dialect a candidate grew from: never a local one, so steps can't add up."""
    return pick_dialect(load_dialects(adapter.dialect_folder), version)[0]


# Recording


def record(ctx: Context, *, name: str | None = None) -> dict[str, Any]:
    """Record the cluster's read-only answers, names removed (``hpcnav site record``)."""
    a = _adapter(ctx)
    detected: str | None = None
    note: str | None = None
    try:
        detected = a.version()
    except AdapterError as exc:
        note = f"the version couldn't be read: {exc}"
    name = name or (adapt.dialect_name(detected) if detected else a.dialect.name)
    folder = adapt.work_dir(ctx.site.site, name) / "recordings"
    rec = a.record()  # type: ignore[attr-defined]
    if note:
        rec.notes.append(note)
    try:
        meta = adapt.record_into(
            rec,
            folder,
            {
                "site": ctx.site.site,
                "family": a.family,
                "version": detected,
                "dialect": a.dialect.name,
                "dialect_origin": a.dialect.origin,
                "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
        )
    except ScrubRefused as exc:
        raise ActionRefused(str(exc)) from exc
    adapt.note(ctx.store, ctx.site.site, a.drift.take(), ctx.now())
    return {"name": name, "folder": str(folder.parent), "recordings": str(folder), **meta}


def _replay(
    a: DialectAdapter, folder: Path, dialects: list[Dialect]
) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    """Read the recordings with these dialects: the contract suite's results, what wasn't
    understood, and the workloads that couldn't be read."""
    meta = _meta(folder)
    with tempfile.TemporaryDirectory(prefix="hpcnav-replay-") as tmp:
        replay = a.replaying(  # type: ignore[attr-defined]
            folder / "recordings", Path(tmp), meta.get("projects") or []
        )
        replay.use_dialects(dialects)
        replay.drift.take()
        results = [
            {"name": c.name, "ok": c.ok, "detail": c.detail}
            for c in run_contract(Harness(name=folder.name, adapter=replay, acting=False))
        ]
        errors = []
        for rel in meta.get("files", []):
            if rel.startswith("describe/") and rel.endswith(".json"):
                job = rel.removeprefix("describe/").removesuffix(".json")
                try:
                    replay.describe(job)
                except (AdapterError, NotSupported) as exc:
                    errors.append(f"describe {job}: {exc}")
        return results, replay.drift.take(), errors


def start(
    ctx: Context,
    reason: str | None,
    *,
    name: str | None = None,
    kind: str | None = None,
    args: Sequence[str] = (),
) -> Outcome:
    """Record, compare with the dialect in use, and hand the agent a candidate to edit; or,
    with ``kind``, start a data addition."""
    with _recorded(ctx, "adapt start", reason, args) as rec:
        reason = _need_reason(reason)
        if kind is not None:
            from hpcnav.actions import additions

            folder, made = additions.start(ctx, kind, name)
            rec.result = {"status": "started", "name": folder.name, "kind": kind}
            return Outcome(
                action="adapt start",
                status="done",
                summary=f"{'Started' if made else 'Carrying on with'} {folder.name} in {folder}. "
                f"Fill in addition.yaml as TASK.md says, then run hpcnav adapt test --name "
                f"{folder.name}",
                site=ctx.site.site,
                details={
                    "folder": str(folder),
                    "addition": str(folder / "addition.yaml"),
                    "task": str(folder / "TASK.md"),
                    "schema": str(schema_dir() / "addition" / "v1" / "addition.schema.json"),
                    "next": f"hpcnav adapt test --name {folder.name} --reason ...",
                },
            )
        a = _adapter(ctx)
        before = adapt.current(ctx.store, ctx.site.site)
        recorded = record(ctx, name=name)
        folder = Path(recorded["folder"])
        name = recorded["name"]
        _, unknown, errors = _replay(a, folder, [a.dialect])
        unknown.pop("version_checked", None)
        drift = adapt.current(ctx.store, ctx.site.site) or before
        candidate = folder / "candidate.yaml"
        if not candidate.exists():
            today = ctx.now().date().isoformat()
            candidate.write_text(
                adapt.draft_candidate(a.dialect, name, today, recorded["version"]),
                encoding="utf-8",
            )
        found = {
            "noticed": adapt.drift_words(drift),
            "with_dialect": a.dialect.name,
            "in_recordings": adapt.drift_words(unknown),
            "unread": errors,
            "notes": recorded["notes"],
            "fields_not_found": unknown.get("fields") or {},
            "unknown_states": unknown.get("states") or [],
            "unexplained_errors": unknown.get("errors") or [],
        }
        (folder / "differences.json").write_text(json.dumps(found, indent=2) + "\n")
        (folder / "TASK.md").write_text(_task(ctx, name, folder, a.dialect, found))
        nothing = not (found["noticed"] or found["in_recordings"] or errors or recorded["notes"])
        rec.result = {"status": "recorded", "name": name, "folder": str(folder)}
        summary = (
            f"Recorded {ctx.site.display_name} ({recorded['version'] or 'version unknown'}) into "
            f"{folder}. "
            + (
                f"The {a.dialect.name} dialect read everything recorded: nothing to adapt"
                if nothing
                else "Edit candidate.yaml as TASK.md says, then run hpcnav adapt test"
            )
        )
        return Outcome(
            action="adapt start",
            status="done",
            summary=summary,
            site=ctx.site.site,
            details={
                "folder": str(folder),
                "candidate": str(candidate),
                "task": str(folder / "TASK.md"),
                "schema": str(SCHEMA),
                "recordings": recorded["recordings"],
                "differences": found,
                "next": "hpcnav adapt test --reason ...",
            },
        )


def _task(ctx: Context, name: str, folder: Path, current: Dialect, found: dict[str, Any]) -> str:
    lines = [
        f"# Adapt HPC Navigator to {ctx.site.display_name}, version {name}",
        "",
        "What HPC Navigator noticed: " + ("; ".join(found["noticed"]) or "nothing yet") + ".",
        f"Reading the fresh recordings with the {current.name} dialect: "
        + ("; ".join(found["in_recordings"] + found["unread"]) or "everything was understood")
        + ".",
        "",
        "1. Read `recordings/` (what the cluster answers now, names removed) and "
        "`differences.json`.",
        "2. Edit `candidate.yaml`: data only, within the dialect schema "
        f"(`{SCHEMA}`). Change field paths (alternatives separated by `|`), states, error "
        "patterns or command spellings as the recordings show. Never add a command that "
        "deletes, never make a reading command act; submit must still submit and suspend must "
        "still suspend. Approvals, limits and transfer roots aren't in a dialect and can't be.",
        '3. Run `hpcnav adapt test --reason "..."`. It replays the recordings and, where '
        "CPU-only jobs are free, submits and stops one CPU-only job.",
        '4. When it passes, run `hpcnav adapt apply --reason "..."` and show the researcher '
        "the summary. Only if they say yes, run the `hpcnav approve` command it prints: it asks "
        "for their fingerprint or password.",
        "",
        "Undo at any time: `hpcnav adapt undo`. Offer it upstream: `hpcnav adapt share`.",
        "",
    ]
    return "\n".join(lines)


# Testing


def _test_spec() -> JobSpec:
    """The starter CPU check, made a short sleep that is stopped as soon as it is listed."""
    data = load_spec(templates_dir() / "cpu-check.yaml").to_dict()
    data.pop("workdir", None)
    return parse_spec(
        data
        | {
            "name": "adapt-check",
            "command": ["bash", "-c", "echo hpcnav adapt test; sleep 600"],
            "gpu": 0,
            "cpu": 1,
            "memory": "2G",
            "expected_hours": 0.2,
        }
    )


def _live(ctx: Context, candidate: Dialect, reason: str) -> dict[str, Any]:
    """Submit and stop one CPU-only job with the candidate dialect (free where it runs)."""
    real = ctx.open_adapter(ctx.site)
    assert isinstance(real, DialectAdapter)
    real.use_dialects([candidate])
    detected = real.version()
    if real.version_warning:
        return _check(
            "submit and stop one CPU-only job",
            False,
            f"the cluster's version {detected} is outside the candidate's {candidate.versions}",
        )
    real.drift.take()
    try:
        return _submit_and_stop(ctx, real, reason)
    finally:
        _keep_drift(ctx, real.drift.take())


def _keep_drift(ctx: Context, found: dict[str, Any]) -> None:
    """What the live job met that the dialect *in use* doesn't know goes into the drift record
    (not the version: the candidate's view of it says nothing about the installed dialects)."""
    installed = ctx.adapter
    known = installed.dialect.states if isinstance(installed, DialectAdapter) else {}
    found = {**found, "version": None, "version_checked": False}
    found["states"] = [st for st in found.get("states", []) if st not in known]
    adapt.note(ctx.store, ctx.site.site, found, ctx.now())


def _submit_and_stop(
    ctx: Context, real: SchedulerAdapter, reason: str, spec: JobSpec | None = None
) -> dict[str, Any]:
    from hpcnav import actions

    sub = Context(ctx.site, ctx.store, lambda _site: real, ctx.actor, ctx.source, ctx.now)
    out = actions.submit(sub, spec or _test_spec(), f"hpcnav adapt test: {reason}")
    if out.waiting or not out.job_id:
        return _check("submit and stop one CPU-only job", False, f"not submitted: {out.summary}")
    job_id = out.job_id
    for i in range(LIVE_FIND_TRIES):
        sub.view.forget()
        try:
            sub.view.find(job_id)
            break
        except (AdapterError, NotSupported, LookupError):
            if i == LIVE_FIND_TRIES - 1:
                return _check(
                    "submit and stop one CPU-only job",
                    False,
                    f"{out.job} was submitted but never listed: stop it in the scheduler's web "
                    "page",
                )
            time.sleep(LIVE_FIND_WAIT_S)
    actions.stop(sub, job_id, f"hpcnav adapt test: {reason}")
    # the scheduler may pass through a phase of its own on the way (such as Stopping)
    started = time.monotonic()
    for i in range(LIVE_SETTLE_TRIES):
        sub.view.forget()
        job = sub.view.find(job_id).job
        if job.state in HALTED or i == LIVE_SETTLE_TRIES - 1:
            break
        time.sleep(LIVE_FIND_WAIT_S)
    waited = round(time.monotonic() - started)
    drift = getattr(real, "drift", None)
    unknown = drift.states if drift is not None else set()
    if job.state not in HALTED:
        detail = f"{out.job} still reads {job.plain().lower()} {waited} s after stopping"
    else:
        detail = f"{out.job} submitted, listed and stopped ({job.state.value} after {waited} s)"
    if unknown:
        detail += (
            f"; on the way it read {', '.join(sorted(unknown))}, which the candidate doesn't "
            "map: add it to states"
        )
    return _check(
        "submit and stop one CPU-only job",
        job.state in HALTED and not unknown,
        detail,
        job=out.job,
    )


def _check(name: str, ok: bool, detail: str = "", **extra: Any) -> dict[str, Any]:
    return {"name": name, "ok": ok, "detail": detail, **extra}


def test(
    ctx: Context,
    reason: str | None,
    *,
    name: str | None = None,
    live: bool = True,
    args: Sequence[str] = (),
) -> Outcome:
    """Test the candidate; write ``test.json`` and a plain summary."""
    with _recorded(ctx, "adapt test", reason, args) as rec:
        reason = _need_reason(reason)
        folder = _folder(ctx, name)
        if (folder / "addition.yaml").is_file():
            from hpcnav.actions import additions

            report = additions.test(
                ctx, folder, reason, live=live, check=_check, submit_and_stop=_submit_and_stop
            )
            (folder / "test.json").write_text(json.dumps(report, indent=2) + "\n")
            rec.result = {"status": "passed" if report["passed"] else "failed", "name": folder.name}
            return Outcome(
                action="adapt test",
                status="done",
                summary=report["summary"],
                site=ctx.site.site,
                warnings=[]
                if report["passed"]
                else ["the addition didn't pass; it can't be applied"],
                details=report,
            )
        a = _adapter(ctx)
        path = folder / "candidate.yaml"
        if not path.is_file():
            raise ActionRefused(f"{path} is missing", fix="run hpcnav adapt start again")
        digest = adapt.sha256(path)
        checks: list[dict[str, Any]] = []
        candidate, released, changes = None, None, []
        try:
            data = load_yaml(path.read_text(encoding="utf-8"))
        except YAMLError as exc:
            data = None
            checks.append(_check("the candidate is a YAML file", False, str(exc)[:300]))
        if data is not None:
            schema = json.loads(SCHEMA.read_text())
            errors = [
                f"{'.'.join(str(p) for p in e.absolute_path) or 'top'}: {e.message}"
                for e in Draft202012Validator(schema).iter_errors(data)
            ]
            checks.append(_check("fits the dialect schema", not errors, "; ".join(errors[:5])))
            refused = file_refusals(data)
            if not errors:
                try:
                    candidate = load_dialect(path)
                except AdapterError as exc:
                    checks.append(_check("loads as a dialect", False, str(exc)))
            if candidate is not None:
                released = _released(a, str(candidate.lowest))
                refused += dialect_refusals(candidate, released, a.acting_commands)
                changes = adapt.differences(released, candidate)
            checks.append(
                _check("leaves the protected safety core alone", not refused, "; ".join(refused))
            )
        replayed = candidate is not None and all(c["ok"] for c in checks)
        unknown: dict[str, Any] = {}
        if replayed and candidate is not None:
            results, unknown, unread = _replay(a, folder, [candidate])
            failed = [f"{r['name']}: {r['detail']}" for r in results if not r["ok"]]
            checks.append(
                _check(
                    "the shared contract suite passes on the recordings",
                    not failed,
                    "; ".join(failed) or f"{len(results)} checks",
                )
            )
            unknown.pop("version_checked", None)
            words = adapt.drift_words(unknown) + unread
            checks.append(
                _check(
                    "every recorded workload reads without an unknown field or state",
                    not words,
                    "; ".join(words),
                )
            )
        acting = bool(candidate and any(candidate.capabilities.get(f) for f in ACTING_FLAGS))
        acting_tested, untested = False, []
        if not acting:
            untested.append("this dialect doesn't act")
        elif not live:
            untested.append("submitting and stopping (skipped: --no-live)")
        elif not ctx.site.scheduler.free_cpu_jobs:
            untested.append(
                f"submitting and stopping: CPU-only jobs aren't free at {ctx.site.display_name}"
            )
        elif not all(c["ok"] for c in checks):
            untested.append("submitting and stopping (not tried: the checks above failed)")
        elif candidate is not None:
            try:
                result = _live(ctx, candidate, reason)
            except (ActionRefused, AdapterError, NotSupported) as exc:
                result = _check(
                    "submit and stop one CPU-only job",
                    False,
                    f"{exc}; if an adapt-check job is still running, stop it in the scheduler's "
                    "web page",
                )
            checks.append(result)
            acting_tested = result["ok"]
        passed = bool(checks) and all(c["ok"] for c in checks)
        summary = _summary(ctx, candidate, released, changes, checks, untested, acting_tested)
        report = {
            "name": folder.name,
            "sha256": digest,
            "tested_at": ctx.now().isoformat(timespec="seconds"),
            "passed": passed,
            "acting_tested": acting_tested,
            "released": released.name if released else None,
            "changes": changes,
            "checks": checks,
            "untested": untested,
            "summary": summary,
        }
        (folder / "test.json").write_text(json.dumps(report, indent=2) + "\n")
        rec.result = {"status": "passed" if passed else "failed", "name": folder.name}
        return Outcome(
            action="adapt test",
            status="done",
            summary=summary,
            site=ctx.site.site,
            warnings=[] if passed else ["the candidate didn't pass; it can't be applied"],
            details=report,
        )


def _summary(
    ctx: Context,
    candidate: Dialect | None,
    released: Dialect | None,
    changes: list[str],
    checks: list[dict[str, Any]],
    untested: list[str],
    acting_tested: bool,
) -> str:
    failed = [c for c in checks if not c["ok"]]
    if candidate is None or released is None:
        return "The candidate isn't a dialect yet: " + "; ".join(
            f"{c['name']}: {c['detail']}" for c in failed
        )
    what = (
        f"{len(changes)} change{'' if len(changes) == 1 else 's'} from the released "
        f"{released.name} dialect"
        if changes
        else f"the same as the released {released.name} dialect"
    )
    acting = (
        "submitting and stopping tested with a free CPU-only job"
        if acting_tested
        else "submitting and stopping untested, so they stay off"
    )
    result = (
        f"all {len(checks)} checks pass"
        if not failed
        else f"{len(failed)} of {len(checks)} checks fail ("
        + "; ".join(f"{c['name']}: {c['detail'][:120]}" for c in failed)
        + ")"
    )
    return f"Dialect {candidate.name} for {ctx.site.display_name}: {what}; {acting}; {result}"


# Applying


def apply(
    ctx: Context, reason: str | None, *, name: str | None = None, args: Sequence[str] = ()
) -> Outcome:
    """Ask the researcher to approve the tested candidate: it always waits."""
    with _recorded(ctx, "adapt apply", reason, args) as rec:
        reason = _need_reason(reason)
        folder = _folder(ctx, name)
        report = _tested(ctx, folder)
        out = _request(
            ctx,
            rec,
            action="adapt",
            stored={
                "folder": str(folder),
                "name": report["name"],
                "kind": report.get("kind", "dialect"),
                "sha256": report["sha256"],
                "acting_tested": report["acting_tested"],
                "summary": report["summary"],
            },
            gpus=0.0,
            gpu_hours=0.0,
            summary=f"apply as a local override: {report['summary']}",
            why=["changing how HPC Navigator works with the cluster always needs your approval"],
            reason=reason,
        )
        return out


def _tested(ctx: Context, folder: Path) -> dict[str, Any]:
    path, report_path = adapt.work_file(folder), folder / "test.json"
    what = "the addition" if path.name == "addition.yaml" else "the candidate"
    if not report_path.is_file():
        raise ActionRefused(f"{what} hasn't been tested", fix="run hpcnav adapt test --reason ...")
    report: dict[str, Any] = json.loads(report_path.read_text())
    if not report.get("passed"):
        raise ActionRefused(
            f"{what} didn't pass its test: {report.get('summary')}",
            fix=f"fix {path.name}, then run hpcnav adapt test again",
        )
    if not path.is_file() or adapt.sha256(path) != report.get("sha256"):
        raise ActionRefused(
            f"{path.name} changed after it was tested",
            fix="run hpcnav adapt test again",
        )
    return report


def carry_out(ctx: Context, stored: dict[str, Any]) -> Outcome:
    """After approval: check once more that it is what was tested, then install it."""
    folder = Path(stored["folder"])
    report = _tested(ctx, folder)
    if report["sha256"] != stored["sha256"]:
        raise ActionRefused("it was tested again with changes since the request")
    if stored.get("kind", "dialect") != "dialect":
        from hpcnav.actions import additions

        kind, target = additions.carry_out(ctx, stored, folder)
        adds = {"template": "hpcnav new-job lists it", "known_error": "hpcnav logs explains it"}
        return Outcome(
            action="adapt",
            status="done",
            summary=f"Approved. Added the {KIND_WORDS[kind]} {report['name']} for "
            f"{ctx.site.display_name} ({target})"
            + (f"; {adds[kind]}" if kind in adds else "")
            + _agent_files(ctx)
            + f"; undo with: hpcnav adapt undo {report['name']}",
            site=ctx.site.site,
            details={"kind": kind, "file": str(target)},
        )
    a = _adapter(ctx)
    path = folder / "candidate.yaml"
    candidate = load_dialect(path)
    refused = dialect_refusals(candidate, _released(a, str(candidate.lowest)), a.acting_commands)
    refused += file_refusals(load_yaml(path.read_text(encoding="utf-8")))
    if refused:
        raise ActionRefused("; ".join(refused))
    text = path.read_text(encoding="utf-8")
    if not stored["acting_tested"] and any(candidate.capabilities.get(f) for f in ACTING_FLAGS):
        data = load_yaml(text)
        data["capabilities"] = {
            **data.get("capabilities", {}),
            **dict.fromkeys(ACTING_FLAGS, False),
        }
        text = (
            "# Adapted locally; submitting and stopping weren't tested, so they are off.\n"
            + dump_yaml(data)
        )
    target = adapt.install(
        ctx.site.site,
        candidate.name,
        text,
        {
            "applied_at": ctx.now().isoformat(timespec="seconds"),
            "sha256": stored["sha256"],
            "acting_tested": stored["acting_tested"],
            "from": report.get("released"),
            "summary": report["summary"],
        },
    )
    adapt.clear(ctx.store, ctx.site.site)
    return Outcome(
        action="adapt",
        status="done",
        summary=f"Approved. {ctx.site.display_name} is now read with the adapted "
        f"{candidate.name} dialect ({target}); undo with: hpcnav adapt undo {candidate.name}",
        site=ctx.site.site,
        details={"dialect": candidate.name, "file": str(target)},
    )


def undo(
    ctx: Context, reason: str | None, *, name: str | None = None, args: Sequence[str] = ()
) -> Outcome:
    with _recorded(ctx, "adapt undo", reason, args) as rec:
        reason = _need_reason(reason)
        try:
            row = adapt.undo(ctx.site.site, name)
        except LookupError as exc:
            raise ActionRefused(str(exc)) from exc
        rec.result = {"status": "undone", "name": row["name"]}
        return Outcome(
            action="adapt undo",
            status="done",
            summary=f"{ctx.site.display_name} no longer uses the locally adapted "
            f"{row['name']} dialect: it is back to the released dialects"
            if row["kind"] == "dialect"
            else f"Removed the {row['kind'].replace('_', ' ')} {row['name']} added for "
            f"{ctx.site.display_name}: back to what was released" + _agent_files(ctx),
            site=ctx.site.site,
            details=row,
        )


def _agent_files(ctx: Context) -> str:
    """Bring the installed agent files up to date after an addition changes what they say."""
    from hpcnav.agentfiles import reinstall_note
    from hpcnav.cli import cli

    return reinstall_note(cli, ctx.site.site)


# Sharing


def share(
    ctx: Context,
    reason: str | None,
    *,
    repo: Path,
    name: str | None = None,
    args: Sequence[str] = (),
) -> Outcome:
    """Write the tested dialect and its recordings (or a tested data addition) into a new
    branch of a checkout of HPC Navigator, for a pull request. Never pushes: proposing it is
    the researcher's step."""
    with _recorded(ctx, "adapt share", reason, args) as rec:
        reason = _need_reason(reason)
        folder = _folder(ctx, name)
        report = _tested(ctx, folder)
        repo = repo.expanduser().resolve()
        if not (repo / ".git").exists() or not (repo / "packages" / "hpcnav").is_dir():
            raise ActionRefused(f"{repo} isn't a checkout of HPC Navigator")
        if report.get("kind", "dialect") != "dialect":
            from hpcnav.actions import additions

            branch = f"adapt/{ctx.site.site}-{report['name']}"
            what = f"the {KIND_WORDS[report['kind']]} {report['name']}"

            def write(tree: Path) -> list[str]:
                return additions.share_files(ctx.site.site, folder, tree)

            todo = "a maintainer's review, and confirming its source"
        else:
            a = _adapter(ctx)
            package = Path(hpcnav.__file__).resolve().parent
            try:
                dialects = Path(a.dialect_folder).resolve().relative_to(package)
            except ValueError as exc:
                raise ActionRefused(
                    f"the {a.family} adapter isn't part of HPC Navigator; offer the dialect to "
                    "its authors instead"
                ) from exc
            branch = f"adapt/{ctx.site.site}-{a.family}-{report['name']}"
            what = f"the {report['name']} dialect and its recordings"
            dialect_rel = Path("packages/hpcnav/src/hpcnav") / dialects / f"{report['name']}.yaml"
            fixtures_rel = Path("tests/fixtures") / a.family / report["name"]

            def write(tree: Path) -> list[str]:
                (tree / dialect_rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(folder / "candidate.yaml", tree / dialect_rel)
                if (tree / fixtures_rel).exists():
                    shutil.rmtree(tree / fixtures_rel)
                shutil.copytree(folder / "recordings", tree / fixtures_rel)
                return [str(dialect_rel), str(fixtures_rel)]

            todo = (
                "expected states for the new fixtures in the contract test, and verification "
                "on the cluster by a person"
            )
        with tempfile.TemporaryDirectory(prefix="hpcnav-share-") as tmp:
            tree = Path(tmp) / "tree"
            _git(repo, "worktree", "add", "-b", branch, str(tree), "HEAD")
            try:
                _git(tree, "add", *write(tree))
                _git(
                    tree,
                    "commit",
                    "-q",
                    "-m",
                    f"{what[4:].capitalize()}, from {ctx.site.site}\n\n{report['summary']}.\n\n"
                    f"Tested with hpcnav adapt; still to do by hand: {todo}.",
                )
            finally:
                _git(repo, "worktree", "remove", "--force", str(tree))
        rec.result = {"status": "shared", "branch": branch}
        return Outcome(
            action="adapt share",
            status="done",
            summary=f"Wrote branch {branch} in {repo} with {what}. Nothing was pushed: to "
            "propose it, push the branch and open a pull request (your step)",
            site=ctx.site.site,
            details={"branch": branch, "repo": str(repo)},
        )


def _git(where: Path, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(where), *args], check=True, capture_output=True, text=True
        )
    except FileNotFoundError as exc:
        raise ActionRefused("git isn't installed") from exc
    except subprocess.CalledProcessError as exc:
        raise ActionRefused(f"git {args[0]} failed: {(exc.stderr or exc.stdout).strip()}") from exc
    return done.stdout
