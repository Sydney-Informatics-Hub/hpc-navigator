"""GPU-hours from Run:ai ``describe -o json``: the allocation window and the GPU amount.

Ported unchanged from the onboarding guide's ``ai-agents/scripts/gpu_ledger.py`` (commit
50290a1, where these functions are tested against real Run:ai 2.25 output), so both tools count
the same way: the window runs from the first ``Scheduled`` or ``Bound`` event to the last
terminal event, or the union of pod windows when every pod has both times; a pod stuck starting
or re-created after a crash holds the GPU too. Only this header and the imports are new.
"""
# ruff: noqa
# mypy: ignore-errors

import math
import re
from datetime import datetime, timezone

START_REASONS = ("Scheduled", "Bound")
END_REASONS = ("Completed", "Succeeded", "Failed", "BackoffLimitExceeded")  # + any "delet..."
RUNNING_PHASES = (
    "Pending",
    "Initializing",
    "Creating",
    "ContainerCreating",
    "Running",
    "Resuming",
    "Restarting",
)
TERMINAL_PHASES = ("Completed", "Succeeded", "Failed", "Stopped", "Deleted", "Deleting")
EVENT_PATHS = ("events", "status.events")
PHASE_PATHS = ("general.phase", "phase", "status.phase", "status")
NAME_PATHS = ("general.name", "name", "metadata.name", "workloadName")
POD_PATHS = ("podsInfo.pods", "pods", "status.pods")
POD_START_KEYS = ("startedAt", "startTime", "scheduledAt", "createdAt", "creationTimestamp")
POD_END_KEYS = (
    "completedAt",
    "finishedAt",
    "endTime",
    "completionTime",
    "deletedAt",
    "deletionTimestamp",
)
GPU_PATHS = (  # (path, kind): allocated first, then requested
    ("compute.allocatedResources.gpuCompute", "allocated"),
    ("compute.allocatedResources.gpu", "allocated"),
    ("compute.allocated.gpu", "allocated"),
    ("allocatedResources.gpuCompute", "allocated"),
    ("allocatedResources.gpu", "allocated"),
    ("compute.requestedResources.gpuCompute", "requested"),
    ("compute.requestedResources.gpu", "requested"),
    ("compute.requested.gpu", "requested"),
    ("requestedResources.gpuCompute", "requested"),
    ("requestedResources.gpu", "requested"),
    ("compute", "requested"),  # flat submit-style fields such as gpuDevicesRequest
    ("spec.compute", "requested"),
)
DEVICE_KEYS = ("devices", "gpuDevices", "gpuDevicesRequest", "deviceCount", "count", "gpus")
PORTION_KEYS = ("portion", "gpuPortion", "gpuPortionRequest", "fraction")
AMOUNT_KEYS = ("requested", "amount", "value", "request", "total", "gpu", "gpuCompute")
DEFAULT_EVENT_LIMIT = 50  # describe's default caps: hitting one means the list may be cut
DEFAULT_POD_LIMIT = 10


class LedgerError(Exception):
    """Bad input; the message says what was expected. Exit status 2."""


class Refused(Exception):
    """A valid request that is refused. Exit status 1."""


def parse_iso(text, what="time"):
    """An aware UTC datetime from ISO 8601 (Z, offsets, any fractional digits; naive is UTC)."""
    if isinstance(text, (int, float)):
        raise LedgerError("{}: expected an ISO 8601 string, got {!r}".format(what, text))
    s = str(text).strip()
    if s.lower() == "now":
        return datetime.now(timezone.utc).replace(microsecond=0)
    s = re.sub(r"[zZ]$", "+00:00", s)
    s = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", s)
    # fromisoformat before Python 3.11 accepts only 3 or 6 fractional digits; Kubernetes may give 0-9.
    m = re.match(r"^(.*?[T ]\d\d:\d\d(?::\d\d)?)(?:\.(\d+))?(.*)$", s)
    if m and m.group(2):
        s = m.group(1) + "." + (m.group(2) + "000000")[:6] + m.group(3)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        raise LedgerError(
            "{}: cannot read {!r} as an ISO 8601 time (e.g. 2026-10-01T09:00:00Z)".format(
                what, text
            )
        )
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def as_number(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    if isinstance(v, str):
        try:
            f = float(v.strip())
        except ValueError:
            return None
        return f if math.isfinite(f) else None
    return None


def get_path(data, path):
    """The value at a dotted path, or None."""
    cur = data
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def interpret_gpu(value):
    """(devices, fraction or None) from a GPU field, 'zero', or None if unrecognised."""
    n = as_number(value)
    if n is not None:
        if n <= 0:
            return "zero"
        if n < 1:
            return 1, n
        if n == int(n):
            return int(n), None
        devices = int(math.ceil(n))
        return devices, n / devices
    if isinstance(value, dict):
        devices = next(
            (
                as_number(value[k])
                for k in DEVICE_KEYS
                if k in value and as_number(value[k]) is not None
            ),
            None,
        )
        portion = next(
            (
                as_number(value[k])
                for k in PORTION_KEYS
                if k in value and as_number(value[k]) is not None
            ),
            None,
        )
        if devices is None and portion is None:
            for k in AMOUNT_KEYS:
                if k in value:
                    inner = interpret_gpu(value[k])
                    if inner is not None:
                        return inner
            return None
        if portion is not None and portion <= 0:
            portion = None
        if devices is None or devices <= 0:
            if portion is None:
                return "zero"
            devices = 1
        frac = portion if portion is not None and portion < 1 else None
        return int(round(devices)), frac
    return None


def find_gpu(data):
    """(devices, fraction, path, kind, notes) from the describe JSON."""
    notes = []
    req = get_path(data, "compute.requestedResources.gpuCompute")
    if req is not None and interpret_gpu(req) == "zero":
        raise Refused(
            "this workload requested no GPU (compute.requestedResources.gpuCompute is "
            "0): it is CPU-only and used no GPU-hours, so there is nothing to record"
        )
    for path, kind in GPU_PATHS:
        v = get_path(data, path)
        if v is None:
            continue
        got = interpret_gpu(v)
        if got is None:
            continue
        if got == "zero":
            notes.append("{} reads 0 (released after the job ended?)".format(path))
            continue
        return got[0], got[1], path, kind, notes
    compute = data.get("compute") if isinstance(data, dict) else None
    seen = (
        (" `compute` has keys: " + ", ".join(sorted(compute)))
        if isinstance(compute, dict)
        else " There is no `compute` object."
    )
    raise LedgerError(
        "no GPU amount found. Looked for a number or {{devices, portion}} at: {}.{}{} "
        "Pass --gpus (and --fraction) to record it.".format(
            ", ".join(p for p, _ in GPU_PATHS),
            seen,
            (" " + "; ".join(notes) + ".") if notes else "",
        )
    )


def _first(data, paths):
    for p in paths:
        v = get_path(data, p)
        if v is not None:
            return v, p
    return None, None


def merge_windows(windows):
    """Total seconds covered by a set of (start, end) windows, counting overlaps once."""
    total = 0.0
    cur_s = cur_e = None
    for s, e in sorted(windows):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += (cur_e - cur_s).total_seconds()
            cur_s, cur_e = s, e
        elif e > cur_e:
            cur_e = e
    if cur_e is not None:
        total += (cur_e - cur_s).total_seconds()
    return total


def runai_window(data, now=None):
    """The allocation window from describe JSON, as a dict; raises LedgerError on a shape it
    does not recognise."""
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise LedgerError(
            "expected a JSON object from `runai training standard describe JOB -p PROJECT -o json`"
        )
    events, epath = _first(data, EVENT_PATHS)
    if not isinstance(events, list):
        raise LedgerError(
            "expected an `events` list of {{reason, createdAt}} (looked at {}); "
            "top-level keys are: {}. Is this `describe ... -o json` output?".format(
                ", ".join(EVENT_PATHS), ", ".join(sorted(data)) or "none"
            )
        )
    evs = []
    for e in events:
        if isinstance(e, dict) and e.get("reason") and e.get("createdAt"):
            evs.append((parse_iso(e["createdAt"], "event createdAt"), str(e["reason"])))
    if not evs:
        raise LedgerError(
            "{} has {} entries but none with both `reason` and `createdAt`".format(
                epath, len(events)
            )
        )
    evs.sort()
    warnings = []
    if len(events) == DEFAULT_EVENT_LIMIT:
        warnings.append(
            "exactly {} events: describe may have cut the list; re-run it with "
            "--event-limit -1".format(DEFAULT_EVENT_LIMIT)
        )
    starts = [t for t, r in evs if r in START_REASONS]
    if not starts:
        raise LedgerError(
            "no {} event among: {}. Was it ever scheduled? (or re-run describe "
            "with --event-limit -1)".format(
                " or ".join(START_REASONS), ", ".join(sorted(set(r for _, r in evs)))
            )
        )
    first_start = starts[0]

    def is_end(reason):
        return reason in END_REASONS or "delet" in reason.lower()

    ends = [(t, r) for t, r in evs if is_end(r)]
    phase, _ = _first(data, PHASE_PATHS)
    phase = phase if isinstance(phase, str) else None
    restarted_after_end = bool(ends) and any(t > ends[-1][0] for t in starts)
    if phase in TERMINAL_PHASES and not ends:
        # Run:ai does not always emit a terminal event (a Completed job with none was seen
        # 2026-10-14): end at the last pod's completedAt, else at general.updatedAt.
        pods_, _ = _first(data, POD_PATHS)
        done = [
            parse_iso(p["completedAt"], "pod completedAt")
            for p in (pods_ or [])
            if isinstance(p, dict) and p.get("completedAt")
        ]
        upd = get_path(data, "general.updatedAt")
        if done:
            ends = [(max(done), "last pod completedAt (phase {}, no terminal event)".format(phase))]
        elif upd:
            ends = [
                (
                    parse_iso(upd, "general.updatedAt"),
                    "general.updatedAt (phase {}, no terminal event)".format(phase),
                )
            ]
        else:
            raise LedgerError(
                "phase is {} but there is no {} or deletion event, and no pod "
                "completedAt; re-run describe with --event-limit -1, or record it "
                "with `add manual`".format(phase, "/".join(END_REASONS))
            )
        restarted_after_end = False
    if phase in RUNNING_PHASES or not ends or restarted_after_end:
        if now is None:
            raise LedgerError(
                "the workload is still running (phase {}, no terminal event "
                "after the last {}); pass --now ISO (or --now now) to record it "
                "up to then".format(phase or "unknown", "/".join(START_REASONS))
            )
        end, end_how, running = now, "--now (still running)", True
    else:
        end, end_how, running = ends[-1][0], ends[-1][1], False
    if end <= first_start:
        raise LedgerError(
            "the window ends ({}) before it starts ({})".format(iso(end), iso(first_start))
        )
    first_reason = next(r for t, r in evs if t == first_start and r in START_REASONS)
    res = {
        "start": first_start,
        "end": end,
        "running": running,
        "warnings": warnings,
        "workload_s": (end - first_start).total_seconds(),
        "method": "events {} -> {}".format(first_reason, end_how),
    }

    pods, ppath = _first(data, POD_PATHS)
    if isinstance(pods, list) and pods:
        if len(pods) == DEFAULT_POD_LIMIT:
            warnings.append(
                "exactly {} pods: describe may have cut the list; re-run it with "
                "--pod-limit -1".format(DEFAULT_POD_LIMIT)
            )
        windows, keys = [], set()
        for p in pods:
            if not isinstance(p, dict):
                windows = None
                break
            sk = next((k for k in POD_START_KEYS if p.get(k)), None)
            ek = next((k for k in POD_END_KEYS if p.get(k)), None)
            if sk is None:
                windows = None
                break
            ps = parse_iso(p[sk], "pod " + sk)
            if ek is not None:
                pe = parse_iso(p[ek], "pod " + ek)
            elif running and str(p.get("phase", "")) in RUNNING_PHASES:
                pe, ek = now, "--now"
            else:
                windows = None
                break
            keys.add("{}/{}".format(sk, ek))
            windows.append((ps, max(pe, ps)))
        if windows:
            res["pod_s"] = merge_windows(windows)
            res["method"] = "union of {} pod window{} ({}, {})".format(
                len(windows), "" if len(windows) == 1 else "s", ppath, ", ".join(sorted(keys))
            )
            res["start"] = min(s for s, _ in windows)
            res["end"] = max(e for _, e in windows)
    res["seconds"] = res.get("pod_s", res["workload_s"])
    return res
