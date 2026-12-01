"""Moving data (WP2.3), with the rules of every other action: each call is recorded, planning
sends nothing, starting always waits for the researcher's approval (as the onboarding guide's
scripts need ``--yes``), and checking compares the copy with the source's manifest.

A transfer can be queued behind a job (``start --after JOB``): the researcher approves it once,
up front, and it waits as ``queued`` until the job finishes. Then ``run_queued`` (the collector
each round while ``hpcnav serve`` runs, or ``hpcnav sync``) starts it as approved: an automatic
route runs, a route with the researcher's own steps becomes theirs to run, with an alert. If the
job fails or is stopped instead, the transfer goes back to ``planned``, saying why."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from hpcnav import plugins
from hpcnav.actions import (
    ActionRefused,
    Context,
    Outcome,
    _find,
    _need_reason,
    _recorded,
    _request,
    _subject,
)
from hpcnav.adapters.base import AdapterError, NotSupported
from hpcnav.events import format_time, new
from hpcnav.jobs import Job
from hpcnav.jobspec import expand, unexpanded
from hpcnav.mover import (
    ROUTE_GROUP,
    SPACE_KEY,
    Endpoint,
    MoveRefused,
    choose,
    list_on_cluster,
    manifest_path,
    measure_space,
    parse_endpoint,
    size_words,
)
from hpcnav.mover.manifest import Manifest, ManifestError, build, compare, parse
from hpcnav.mover.routes import InPodDownload
from hpcnav.states import ENDED, State

DOWNLOAD_TIMEOUT_S = 2 * 3600


def _refused(exc: MoveRefused | ManifestError) -> ActionRefused:
    return ActionRefused(str(exc), fix=getattr(exc, "fix", None))


def plan(
    ctx: Context,
    src: str,
    dst: str,
    *,
    route: str | None = None,
    manifest_file: str | None = None,
    user: str | None = None,
    sha256: str | None = None,
    unchecked: bool = False,
    hashed: bool = True,
    args: Sequence[str] = (),
) -> dict[str, Any]:
    """Pick the route, make the source's manifest where it can be read, store the plan with
    its exact steps. Nothing is sent."""
    with _recorded(ctx, "move plan", None, args) as rec:
        site = ctx.site
        try:
            a, b = parse_endpoint(src, site), parse_endpoint(dst, site)
            r, notes = choose(a, b, site, route)
        except MoveRefused as exc:
            raise _refused(exc) from exc
        if a.kind == "url":
            if sha256:
                sha256 = sha256.lower()
                if not re.fullmatch(r"[0-9a-f]{64}", sha256):
                    raise ActionRefused("--sha256 must be the 64 hex digits the publisher gives")
            elif not unchecked:
                raise ActionRefused(
                    "a download is checked against the publisher's sha256",
                    fix="give it with --sha256, or say --unchecked to download without a check",
                )
        manifest = _source_manifest(ctx, a, manifest_file, hashed)
        if manifest is None and a.kind == "remote":
            notes.append(
                f"no manifest of the source, so the copy can only be listed, not checked: build "
                f"one where {a.remote} is readable (such as mounted on this computer) with "
                "`hpcnav move manifest FOLDER -o FILE`, and give it with --manifest"
            )
        if b.kind == "cluster" and r.name == "sftp":
            notes.append(f"files already in {b.path} with the same names are replaced: check first")
        options = {"user": user, "sha256": sha256}
        data: dict[str, Any] = {
            "route": r.name,
            "about": r.about,
            "automatic": r.automatic,
            "src": a.label,
            "dst": b.label,
            "steps": [s.to_dict() for s in r.steps(a, b, site, options)],
            "files": len(manifest.files) if manifest else None,
            "bytes": manifest.bytes if manifest else None,
            "hashed": manifest.hashed if manifest else None,
            "notes": notes,
        }
        if a.kind == "url":
            data |= {"url": a.path, "target": InPodDownload.target(a, b), "sha256": sha256}
        now = format_time(ctx.now())
        tid = ctx.store.add_transfer(
            {
                "site": site.site,
                "created_at": now,
                "updated_at": now,
                "state": "planned",
                "route": r.name,
                "src": a.label,
                "dst": b.label,
                "agent": ctx.actor.app,
                "plan": data,
            }
        )
        if manifest is not None:
            path = manifest_path(tid)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(manifest.to_text(), encoding="utf-8")
            ctx.store.update_transfer(tid, manifest=str(path))
        _progress(ctx, tid, data, "planned")
        rec.result = {"status": "planned", "transfer_id": tid}
        row = ctx.store.transfer(tid)
        assert row is not None
        return row


def _source_manifest(
    ctx: Context, a: Endpoint, manifest_file: str | None, hashed: bool
) -> Manifest | None:
    try:
        if manifest_file:
            with open(manifest_file, encoding="utf-8") as fh:
                return parse(fh.read())
        if a.kind == "local":
            return build(a.path, hashed=hashed)
        if a.kind == "cluster":
            return list_on_cluster(ctx.adapter, a.path, hashed=hashed)
    except OSError as exc:
        raise ActionRefused(f"cannot read {manifest_file}: {exc}") from exc
    except (MoveRefused, ManifestError) as exc:
        raise _refused(exc) from exc
    return None


def _progress(ctx: Context, tid: int, data: dict[str, Any], state: str, **extra: Any) -> None:
    ctx.store.add(
        new(
            "transfer.progress",
            site=ctx.site.site,
            source="mover",
            payload={
                "transfer_id": str(tid),
                "route": data["route"],
                "src": data["src"],
                "dst": data["dst"],
                "files_total": data.get("files"),
                "bytes_total": data.get("bytes"),
                "state": state,
                **extra,
            },
        )
    )


def _done(ctx: Context, tid: int, data: dict[str, Any], *, ok: bool, **extra: Any) -> None:
    ctx.store.add(
        new(
            "transfer.done",
            site=ctx.site.site,
            source="mover",
            severity="info" if ok else "warning",
            payload={
                "transfer_id": str(tid),
                "route": data["route"],
                "src": data["src"],
                "dst": data["dst"],
                "files_total": data.get("files"),
                "bytes_total": data.get("bytes"),
                **extra,
            },
        )
    )


def _row(ctx: Context, transfer_id: int) -> dict[str, Any]:
    row = ctx.store.transfer(transfer_id)
    if row is None or row["site"] != ctx.site.site:
        raise ActionRefused(f"there is no transfer {transfer_id} at {ctx.site.site}")
    return row


def summary(row: dict[str, Any]) -> str:
    p = row["plan"]
    what = f"{p['files']} files, {size_words(p['bytes'])}," if p.get("files") is not None else "it"
    if p["route"] == "in_pod_download":
        what = "the file"
    after = f", once {p['after']['name']} finishes" if p.get("after") else ""
    return (
        f"Copy {what} from {p['src']} to {p['dst']} by {p['route']} (transfer {row['id']}){after}"
    )


QUEUE_WHEN = "while hpcnav serve runs, or at the next hpcnav sync"


def start(
    ctx: Context,
    transfer_id: int,
    reason: str | None,
    *,
    after: str | None = None,
    args: Sequence[str] = (),
) -> Outcome:
    """Ask to start a planned transfer: it always waits for the researcher's approval. With
    ``after``, the approved transfer waits for that job to finish, then starts by itself."""
    with _recorded(ctx, "move start", reason, args) as rec:
        reason = _need_reason(reason)
        row = _row(ctx, transfer_id)
        rec.subject = None
        if row["state"] != "planned":
            raise ActionRefused(
                f"transfer {transfer_id} is {row['state']}, not planned",
                fix="plan it again with hpcnav move plan",
            )
        why = ["starting a transfer always needs your approval"]
        plan = {k: v for k, v in row["plan"].items() if k != "after"}
        if after is not None:
            job = _find(ctx, after).job
            if job.state is State.FINISHED:
                raise ActionRefused(
                    f"{job.name} has already finished",
                    fix=f"start the transfer now: hpcnav move start {transfer_id} --reason ...",
                )
            if job.state in ENDED:
                raise ActionRefused(
                    f"{job.name} has ended ({job.plain()}), so it will never finish",
                    fix=f"start the transfer without --after, or rerun {job.name} first",
                )
            plan["after"] = {"job_id": job.id, "name": job.name}
            rec.subject = _subject(job.name, job.id)
            why.append(
                f"once approved, it starts by itself when {job.name} finishes ({QUEUE_WHEN}), "
                "without asking again"
            )
        ctx.store.update_transfer(transfer_id, plan=plan)
        row["plan"] = plan
        out = _request(
            ctx,
            rec,
            action="move",
            stored={"transfer_id": transfer_id},
            gpus=0.0,
            gpu_hours=0.0,
            summary=summary(row),
            why=why,
            reason=reason,
        )
        ctx.store.update_transfer(transfer_id, state="waiting", request_id=out.request_id)
        return out


def carry_out(ctx: Context, transfer_id: int) -> Outcome:
    """After approval: run an automatic route, or hand the researcher the steps; a transfer
    queued behind a job that hasn't finished waits for it."""
    row = _row(ctx, transfer_id)
    after = row["plan"].get("after")
    if after:
        job = _after_job(ctx, after)
        if job is None or job.state is not State.FINISHED:
            if job is not None and job.state not in ENDED:
                ctx.store.update_transfer(transfer_id, state="queued")
                _progress(ctx, transfer_id, row["plan"], "queued", after=after["name"])
                return Outcome(
                    action="move",
                    status="done",
                    summary=f"Approved. Transfer {transfer_id} starts when {after['name']} "
                    f"finishes ({QUEUE_WHEN}); cancel it with hpcnav move cancel {transfer_id}",
                    site=ctx.site.site,
                    details={"after": after},
                )
            return _not_started(ctx, row, job)
    return _begin(ctx, transfer_id)


def _after_job(ctx: Context, after: dict[str, Any]) -> Job | None:
    """The job a transfer waits for, read afresh; None when the cluster no longer lists it.
    A cluster that can't be read raises, so a queued transfer is never dropped for that."""
    ctx.view.forget()
    listed = next(
        (j for j in ctx.view.refresh() if j.id == after.get("job_id") or j.name == after["name"]),
        None,
    )
    if listed is None:
        return None
    try:
        return ctx.view.find(listed.id).job
    except (AdapterError, NotSupported):
        return listed


def _not_started(ctx: Context, row: dict[str, Any], job: Any) -> Outcome:
    """The job it waited for ended without finishing (or is gone): back to planned."""
    after = row["plan"]["after"]
    how = f"{after['name']} {job.plain().lower()}" if job else f"{after['name']} is gone"
    words = f"not started: {how}, not finished"
    tid = int(row["id"])
    plan = {k: v for k, v in row["plan"].items() if k != "after"}
    ctx.store.update_transfer(
        tid, state="planned", plan=plan, result={"not_started": True, "words": words}
    )
    _progress(ctx, tid, plan, "not_started", after=after["name"], words=words)
    return Outcome(
        action="move",
        status="done",
        summary=f"Transfer {tid} was {words}. It is planned again: start it with "
        f"hpcnav move start {tid} --reason ...",
        site=ctx.site.site,
        details={"after": after},
    )


def run_queued(ctx: Context) -> list[Outcome]:
    """Start the queued transfers whose job has finished, as approved; put back those whose
    job ended any other way. The collector calls this each round, ``hpcnav sync`` too."""
    out = []
    for row in ctx.store.transfers(site=ctx.site.site):
        if row["state"] != "queued":
            continue
        job = _after_job(ctx, row["plan"]["after"])  # can't read the cluster: try next round
        if job is not None and job.state not in ENDED:
            continue
        if job is None or job.state is not State.FINISHED:
            out.append(_not_started(ctx, row, job))
            continue
        try:
            out.append(_begin(ctx, int(row["id"]), queued=True))
        except ActionRefused as exc:
            out.append(
                Outcome(
                    action="move",
                    status="done",
                    summary=f"Transfer {row['id']} failed to start: {exc}",
                    site=ctx.site.site,
                )
            )
    return out


def cancel(
    ctx: Context, transfer_id: int, reason: str | None, *, args: Sequence[str] = ()
) -> Outcome:
    """Take a queued transfer off its queue: planned again, as before ``start``. No approval."""
    with _recorded(ctx, "move cancel", reason, args) as rec:
        reason = _need_reason(reason)
        row = _row(ctx, transfer_id)
        if row["state"] != "queued":
            raise ActionRefused(
                f"transfer {transfer_id} is {row['state']}, not queued",
                fix="a request still waiting for approval is declined with hpcnav decline",
            )
        plan = {k: v for k, v in row["plan"].items() if k != "after"}
        ctx.store.update_transfer(transfer_id, state="planned", plan=plan)
        _progress(ctx, transfer_id, plan, "cancelled")
        rec.result = {"status": "cancelled", "transfer_id": transfer_id}
        return Outcome(
            action="move cancel",
            status="done",
            summary=f"Transfer {transfer_id} is no longer queued; it is planned again",
            site=ctx.site.site,
        )


def _begin(ctx: Context, transfer_id: int, *, queued: bool = False) -> Outcome:
    row = _row(ctx, transfer_id)
    data = row["plan"]
    try:
        route = plugins.load(ROUTE_GROUP, row["route"])()
    except plugins.PluginError as exc:
        raise ActionRefused(str(exc)) from exc
    if not route.automatic:
        ctx.store.update_transfer(transfer_id, state="started")
        _progress(ctx, transfer_id, data, "started")
        steps = [s for s in data["steps"] if s.get("command")]
        first = (
            f"{data['after']['name']} has finished, so transfer {transfer_id}"
            if queued and data.get("after")
            else f"Approved. Transfer {transfer_id}"
        )
        return Outcome(
            action="move",
            status="done",
            summary=f"{first} is yours to run now: "
            + "; then ".join(f"{s['text'].lower()}: {s['command']}" for s in steps[:2])
            + f". Afterwards check it: hpcnav move check {transfer_id}",
            site=ctx.site.site,
            details={"steps": data["steps"]},
        )
    ctx.store.update_transfer(transfer_id, state="running")
    _progress(ctx, transfer_id, data, "running")
    try:
        result = route.run(ctx.adapter, data, DOWNLOAD_TIMEOUT_S)
    except MoveRefused as exc:
        ctx.store.update_transfer(transfer_id, state="failed", result={"error": str(exc)})
        _done(ctx, transfer_id, data, ok=False, error=str(exc))
        raise _refused(exc) from exc
    return _finish_download(ctx, transfer_id, data, result)


def _finish_download(
    ctx: Context, transfer_id: int, data: dict[str, Any], result: dict[str, Any]
) -> Outcome:
    state = result["state"]
    ctx.store.update_transfer(transfer_id, state=state, result=result)
    if state == "running":
        words = f"Approved. Transfer {transfer_id} is still downloading ({result.get('job')})"
    else:
        ok = state == "done"
        _done(
            ctx,
            transfer_id,
            data,
            ok=ok,
            checksum=result.get("checksum"),
            bytes_done=result.get("bytes"),
            files_done=1 if ok else 0,
        )
        words = (
            f"Downloaded {data['target']}"
            + (" and checked its sha256" if result.get("checksum") == "match" else " (unchecked)")
            if ok
            else f"The download of {data['url']} doesn't match: {result.get('words')}"
        )
    return Outcome(action="move", status="done", summary=words, site=ctx.site.site, details=result)


def check(
    ctx: Context,
    transfer_id: int,
    *,
    at: str | None = None,
    manifest_file: str | None = None,
    args: Sequence[str] = (),
) -> dict[str, Any]:
    """Compare the copy with the source's manifest, where it landed (``at``: a folder on this
    computer holding it, such as a mounted network drive)."""
    with _recorded(ctx, "move check", None, args) as rec:
        row = _row(ctx, transfer_id)
        data = row["plan"]
        if row["route"] == "in_pod_download":
            return _check_download(ctx, row)
        if row["state"] in ("planned", "waiting", "declined"):
            raise ActionRefused(
                f"transfer {transfer_id} is {row['state']}: start it first (hpcnav move start)"
            )
        expected = _expected(ctx, row, manifest_file)
        try:
            if at:
                found = build(expand(at, {}), hashed=expected.hashed)
            else:
                dst = parse_endpoint(row["dst"], ctx.site)
                if dst.kind == "cluster":
                    found = list_on_cluster(ctx.adapter, dst.path, hashed=expected.hashed)
                elif dst.kind == "local":
                    found = build(dst.path, hashed=expected.hashed)
                else:
                    raise ActionRefused(
                        f"{dst.label} can't be read from here",
                        fix="mount it on this computer and give the folder: --at PATH",
                    )
        except (MoveRefused, ManifestError) as exc:
            raise _refused(exc) from exc
        c = compare(expected, found)
        result = {
            "ok": c.ok,
            "words": c.words(),
            "mode": c.mode,
            "digest": c.digest,
            "source_digest": expected.digest(sizes_only=c.mode == "size"),
            "files_expected": c.files_expected,
            "files_found": c.files_found,
            "missing": c.missing[:50],
            "size": c.size[:50],
            "hash": c.hash[:50],
            "unexpected": len(c.unexpected),
            "checked_at": format_time(ctx.now()),
        }
        ctx.store.update_transfer(transfer_id, state="done" if c.ok else "failed", result=result)
        _done(
            ctx,
            transfer_id,
            data,
            ok=c.ok,
            checksum="match" if c.ok else "mismatch",
            mode=c.mode,
            files_done=c.files_expected - len(c.missing) - len(c.size) - len(c.hash),
            files_total=c.files_expected,
            bytes_total=c.bytes_expected,
        )
        rec.result = {"status": "match" if c.ok else "mismatch", "transfer_id": transfer_id}
        out = ctx.store.transfer(transfer_id)
        assert out is not None
        return out


def _expected(ctx: Context, row: dict[str, Any], manifest_file: str | None) -> Manifest:
    try:
        if manifest_file:
            with open(manifest_file, encoding="utf-8") as fh:
                text = fh.read()
            m = parse(text)
            path = manifest_path(row["id"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(m.to_text(), encoding="utf-8")
            ctx.store.update_transfer(row["id"], manifest=str(path))
            return m
        if row.get("manifest"):
            with open(row["manifest"], encoding="utf-8") as fh:
                return parse(fh.read())
    except OSError as exc:
        raise ActionRefused(f"the source's manifest can't be read: {exc}") from exc
    except ManifestError as exc:
        raise _refused(exc) from exc
    raise ActionRefused(
        f"transfer {row['id']} has no manifest of its source to check against",
        fix="build one where the source is readable (hpcnav move manifest FOLDER -o FILE), "
        "then: hpcnav move check ID --manifest FILE",
    )


def _check_download(ctx: Context, row: dict[str, Any]) -> dict[str, Any]:
    """A download still running when approving returned: read its job's log for the outcome."""
    result = row.get("result") or {}
    if row["state"] == "running" and result.get("job"):
        log = ctx.adapter.logs(str(result["job"])).text
        last = [ln for ln in log.splitlines() if ln.startswith("[hpcnav] ")]
        sha = next((ln.split()[2] for ln in last if ln.startswith("[hpcnav] sha256 ")), None)
        if any(ln.startswith("[hpcnav] ok") for ln in last):
            result = {
                **result,
                "state": "done",
                "checksum": "match" if row["plan"].get("sha256") else None,
                "sha256": sha,
            }
        elif any(ln == "[hpcnav] mismatch" for ln in last):
            result = {**result, "state": "failed", "checksum": "mismatch", "sha256": sha}
        else:
            return row
        _finish_download(ctx, row["id"], row["plan"], result)
    out = ctx.store.transfer(row["id"])
    assert out is not None
    return out


def space(ctx: Context, *, refresh: bool = False, args: Sequence[str] = ()) -> dict[str, Any]:
    """Room on the cluster's storage, by folder under your own one (two levels), measured by a
    free CPU job; the last measurement unless ``refresh``."""
    with _recorded(ctx, "space", None, args) as rec:
        key = SPACE_KEY.format(site=ctx.site.site)
        cached = ctx.store.get_setting(key)
        if cached and not refresh:
            rec.result = {"status": "ok", "cached": True}
            return dict(cached)
        st = ctx.site.storage
        root = expand(st.workdir or st.mount or "", st.env())
        if not root or unexpanded(root):
            raise ActionRefused(
                "your folder on the cluster's storage isn't known",
                fix="fill in storage.workdir in the site config",
            )
        mount = expand(st.mount, st.env()) if st.mount else None
        try:
            measured = measure_space(ctx.adapter, root, mount=mount)
        except MoveRefused as exc:
            raise _refused(exc) from exc
        ctx.store.set_setting(key, measured)
        rec.result = {"status": "ok", "cached": False}
        return measured
