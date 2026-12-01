"""GPU efficiency verdicts (WP1.5): a verdict, its evidence and one suggestion.

The judging is the onboarding guide's tested logic, in ``watch.py`` unchanged. This layer:

- maps its labels onto the design doc's six verdicts (working well, waiting on the CPU,
  waiting on data, too big a GPU, idle, held but not started);
- takes its input from whichever source exists: ``job.metrics`` events from the in-job
  sampler or the adapter's samples;
- gives **no verdict in a job's first 10 minutes** (start-up noise), and none when the evidence
  is unclear, saying why instead;
- records which threshold table produced each verdict, so tuning from use on Apollo stays traceable;
- judges a tool by its own standard (WP2.8): a job whose tool has a profile in a domain pack the
  researcher turned on, and whose GPU use is within that profile's range, reads "as expected for
  <tool>" (a ``working_well`` verdict, so no efficiency alert). A profile only ``inferred`` is
  shown in the evidence, never applied, until measured on the cluster or confirmed. An idle GPU
  or one held while stuck starting is never "as expected".

A GPU fraction shares one physical GPU with other jobs, and its busy figure and power are the
whole GPU's (seen on Apollo, 2026-11-05: 100 % busy while the job slept). That figure is only an
upper bound on the job's own use: "idle", the low-use verdicts and a tool's low profile still
hold, a high or uneven busy figure says nothing, and the job's own processes show whether it is
idle.

The job's processes come from a live ``top`` reading when one is taken (``--sample``), else from
the samples: ``hpcnav-run`` records each process's share of a core (``cpu_top_pct``, numbers
only), and the median of each rank over the window stands in for ``top``. That is what lets a
verdict over a run read "waiting on the CPU" when the busiest process is pinned to a core.

A crash loop or a non-finite loss streak is not an efficiency verdict here: the job's state
and the guards report those.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Literal

from hpcnav.events import Event, new
from hpcnav.jobs import Job
from hpcnav.states import State
from hpcnav.verdicts import watch

THRESHOLDS_VERSION = "gpu-watch-50290a1"
"""The thresholds in ``watch.py``, as ported from onboarding-guide commit 50290a1."""
START_UP_S = 600
WINDOW_S = 20 * 60
MIN_SAMPLES = 3
MIN_SPAN_S = 5 * 60
"""A verdict needs at least this much time covered by samples, not just a few readings."""
IDLE_PROCESS_CPU = 5.0
"""% of a core: a job whose processes together use less than this isn't driving its GPU."""

Name = Literal[
    "working_well", "waiting_on_cpu", "waiting_on_data", "too_big_a_gpu", "idle", "held_not_started"
]

TITLES: dict[str, str] = {
    "working_well": "Working well",
    "waiting_on_cpu": "Waiting on the CPU",
    "waiting_on_data": "Waiting on data",
    "too_big_a_gpu": "Too big a GPU",
    "idle": "Idle",
    "held_not_started": "Held but not started",
}

# watch.py label -> design verdict
MAP: dict[str, Name] = {
    "gpu-bound": "working_well",
    "host-bound": "waiting_on_cpu",
    "bursty": "waiting_on_cpu",
    "input-bound": "waiting_on_data",
    "idle-held": "idle",
}


@dataclass(frozen=True)
class Verdict:
    name: Name
    plain: str
    """One sentence: the number, the judgement and why."""
    suggestion: str | None
    evidence: dict[str, Any]
    thresholds_version: str = THRESHOLDS_VERSION

    @property
    def title(self) -> str:
        return title(self.name, self.evidence)


def title(name: str, evidence: Any) -> str:
    profile = evidence.get("profile") if isinstance(evidence, dict) else None
    if name == "working_well" and isinstance(profile, dict) and profile.get("applied"):
        return f"As expected for {profile.get('tool')}"
    return TITLES.get(name, name)


@dataclass(frozen=True)
class Expected:
    """A tool profile from a domain pack, as the verdicts use it."""

    profile: str
    tool: str
    domain: str
    busy_pct: tuple[float, float]
    memory_pct: tuple[float, float] | None = None
    fraction_enough: bool | None = None
    confirmed: bool = False
    """Measured on the cluster or confirmed by a person: only then may it change a verdict."""
    source: str = "inferred"


@dataclass(frozen=True)
class Assessment:
    verdict: Verdict | None
    reason: str | None = None
    """Why there is no verdict, in plain words."""


def samples_csv(metrics: Iterable[tuple[datetime, Mapping[str, Any]]]) -> str:
    """``job.metrics`` payloads as the samples CSV ``watch.py`` reads, one time point each.
    A payload averages across a job's GPUs, so it becomes one row per GPU with that average."""
    rows = [",".join(watch.SAMPLE_FIELDS)]
    mib = 1024 * 1024
    for when, p in metrics:
        util = p.get("gpu_util_pct")
        if util is None:
            continue
        n = max(int(p.get("gpu_count") or 1), 1)
        used = p.get("gpu_mem_used_bytes")
        total = p.get("gpu_mem_total_bytes")
        power = p.get("power_w")
        for g in range(n):
            rows.append(
                ",".join(
                    str(x) if x is not None else ""
                    for x in (
                        when.isoformat(),
                        g,
                        util,
                        used / n / mib if used is not None else None,
                        total / n / mib if total is not None else None,
                        power / n if power is not None else None,
                    )
                )
            )
    return "\n".join(rows) + "\n"


RECORDED = "recorded"
"""The command name given to processes read from samples, which carry no names."""


def recorded_processes(
    metrics: Iterable[tuple[datetime, Mapping[str, Any]]],
) -> list[dict[str, Any]] | None:
    """The job's processes as ``watch.decide`` takes them, from the samples' ``cpu_top_pct``:
    the median of each rank (busiest, second busiest, ...) over the samples that have it, a
    process missing from a sample counting as idle. None when no sample has it."""
    tops = [
        [float(x) for x in p["cpu_top_pct"]]
        for _, p in metrics
        if isinstance(p.get("cpu_top_pct"), list)
    ]
    if not tops:
        return None
    ranks = max(len(t) for t in tops)
    out: list[dict[str, Any]] = []
    for i in range(ranks):
        values = sorted(t[i] if i < len(t) else 0.0 for t in tops)
        mid = len(values) // 2
        median = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
        out.append({"pid": "-", "cpu": median, "command": RECORDED})
    out.sort(key=lambda p: -p["cpu"])
    return out


def assess(
    job: Job,
    metrics: Iterable[tuple[datetime, Mapping[str, Any]]],
    now: datetime,
    *,
    top_text: str | None = None,
    train_log: str | None = None,
    expected: Expected | None = None,
    spot: bool = False,
) -> Assessment:
    """The verdict for one job from its recent GPU samples (``(time, job.metrics payload)``),
    judged by its tool's profile when ``expected`` gives one. With ``spot``, the samples are a
    few live readings just taken (``hpcnav verdict --sample``): judged as they are, without the
    start-up wait or the 5-minute span, and the verdict says so."""
    if job.state is State.STUCK_STARTING and (job.resources.gpu or 0) > 0:
        where = f" on node {job.node}" if job.node else ""
        return Assessment(
            Verdict(
                name="held_not_started",
                plain=f"The GPU is held while the job is stuck starting{where}",
                suggestion="Resubmit it, avoiding that node",
                evidence={"state": job.state.value, "node": job.node},
            )
        )
    if job.state not in (State.RUNNING, State.RESTARTING):
        return Assessment(None, "No verdict: the job is not running")
    # No start event (some schedulers, or a job submitted outside HPC Navigator): count from
    # submission, which can only make the job look older, and say so in the evidence
    started = job.started_at or job.submitted_at
    if spot:
        recent = list(metrics)
        if len(recent) < MIN_SAMPLES:
            return Assessment(None, "Not enough live readings: the job's GPUs couldn't be read")
    else:
        if started is None or (now - started).total_seconds() < START_UP_S:
            return Assessment(
                None,
                "Too early: no verdict in a job's first 10 minutes"
                + ("" if job.started_at else " (no start time known)")
                + "; hpcnav verdict --sample takes live readings now",
            )
        since = max(started + timedelta(seconds=START_UP_S), now - timedelta(seconds=WINDOW_S))
        recent = [(t, p) for t, p in metrics if t >= since]
        span = (
            (max(t for t, _ in recent) - min(t for t, _ in recent)).total_seconds() if recent else 0
        )
        if len(recent) < MIN_SAMPLES or span < MIN_SPAN_S:
            return Assessment(
                None, "Not enough GPU samples yet; hpcnav verdict --sample takes live readings now"
            )
    if top_text is not None:
        procs, procs_from = watch.parse_top(top_text), "a live reading"
    else:
        procs, procs_from = recorded_processes(recent), "samples"
    train = (
        watch.train_summary(watch.parse_train_log(train_log), watch.NONFINITE_STREAK)
        if train_log is not None
        else None
    )
    res = watch.decide(watch.parse_samples(samples_csv(recent)), procs, train)
    if procs and procs[0]["command"] == RECORDED:
        res["evidence"] = res["evidence"].replace(
            f"busiest process {RECORDED} (PID -)", "the job's busiest process (from its samples)"
        )
    verdict, reason = _mapped(res, len(recent))
    if expected is not None:
        verdict, reason = _by_tool(verdict, reason, res, len(recent), expected, job)
    if shared_gpu(job):
        verdict, reason = _on_shared_gpu(verdict, res, len(recent), procs)
    if verdict is not None:
        verdict.evidence["processes_read"] = procs is not None
        if procs is not None:
            verdict.evidence["processes_from"] = procs_from
        if spot:
            verdict.evidence["spot"] = True
            note = " (from a few readings just taken, not a long record)"
            verdict = replace(verdict, plain=verdict.plain + note)
        if job.started_at is None:
            verdict.evidence["start"] = "unknown: counted from submission"
    return Assessment(verdict, reason)


SHARED_NOTE = "a shared GPU: busy and power are the whole GPU's, other jobs' included"


def shared_gpu(job: Job) -> bool:
    """A GPU fraction, sharing one physical GPU with other jobs."""
    gpu = job.resources.gpu or 0
    return gpu > 0 and gpu != int(gpu)


def _on_shared_gpu(
    verdict: Verdict | None,
    res: Mapping[str, Any],
    n: int,
    procs: list[dict[str, Any]] | None,
) -> tuple[Verdict | None, str | None]:
    """The verdict for a job on a shared GPU: kept where the whole GPU's busy figure bounds the
    job's own from above, from the job's processes (``procs``, a live reading or the samples')
    where they are idle, else none, saying why."""
    m = res["metrics"]
    busy = m.get("util_median")
    pct = f"{busy:.0f} %" if busy is not None else "unknown"
    if verdict is not None and verdict.name == "idle":
        text = f"{verdict.evidence.get('text')}; {SHARED_NOTE}"
        return replace(
            verdict, evidence={**verdict.evidence, "text": text, "gpu_shared": True}
        ), None
    if procs:
        cpu = sum(p["cpu"] for p in procs)
        if cpu < IDLE_PROCESS_CPU:
            base = verdict.evidence if verdict else _evidence(res, n)
            evidence = {
                **base,
                "text": f"{base['text']}; {SHARED_NOTE}; the job's processes at {cpu:.0f} % "
                "of a core together",
                "detail": "processes-idle",
                "gpu_shared": True,
                "processes_cpu": cpu,
            }
            plain = (
                f"The job's processes are idle ({cpu:.0f} % of a core together), so it isn't "
                f"using its share of the GPU; the GPU's {pct} busy is other jobs' work"
            )
            stop = watch.VERDICTS["idle-held"] + "; some sites end jobs whose GPUs stay idle"
            return Verdict("idle", plain, stop, evidence), None
    # "Working well" and "bursty" rest on a high or uneven busy figure, which may be others'
    if verdict is None or verdict.evidence.get("detail") in ("gpu-bound", "bursty"):
        why = (
            f"The GPU is shared with other jobs, so its {pct} busy includes their "
            "work and this job's own use can't be read"
        )
        if procs:
            top = procs[0]
            name = (
                " (from its samples)"
                if top["command"] == RECORDED
                else f", {top['command'].split()[0]},"
            )
            why += (
                f"; its busiest process{name} is at {top['cpu']:.0f} % of a core, so it is working"
            )
        elif procs is None:
            why += "; hpcnav verdict --sample also reads its processes"
        mem = m.get("mem_peak_frac")
        if mem is not None:
            why += f"; it uses {100 * mem:.0f} % of its GPU memory"
        return None, why
    suggestion = verdict.suggestion
    if verdict.name == "too_big_a_gpu":
        suggestion = "Ask for a smaller fraction, or use a larger batch"
    text = f"{verdict.evidence.get('text')}; {SHARED_NOTE}"
    evidence = {**verdict.evidence, "text": text, "gpu_shared": True}
    plain = verdict.plain.replace("GPU busy ", "GPU busy at most ", 1)
    return replace(verdict, plain=plain, suggestion=suggestion, evidence=evidence), None


def _evidence(res: Mapping[str, Any], n: int) -> dict[str, Any]:
    m = res["metrics"]
    return {
        "detail": res["verdict"],
        "text": res["evidence"],
        "samples": n,
        "util_median": m.get("util_median"),
        "util_stdev": m.get("util_stdev"),
        "mem_peak_frac": m.get("mem_peak_frac"),
    }


def _by_tool(
    verdict: Verdict | None,
    reason: str | None,
    res: Mapping[str, Any],
    n: int,
    expected: Expected,
    job: Job,
) -> tuple[Verdict | None, str | None]:
    """The verdict judged by the tool's own standard, or as it was with the profile noted."""
    m = res["metrics"]
    busy = m.get("util_median")
    mem = m.get("mem_peak_frac")
    mem_pct = 100 * mem if mem is not None else None
    lo, hi = expected.busy_pct
    info: dict[str, Any] = {
        "id": expected.profile,
        "tool": expected.tool,
        "domain": expected.domain,
        "busy_pct": [lo, hi],
        "memory_pct": list(expected.memory_pct) if expected.memory_pct else None,
        "source": expected.source,
        "applied": False,
    }
    within = busy is not None and lo <= busy <= hi
    if expected.memory_pct:
        within = (
            within
            and mem_pct is not None
            and (expected.memory_pct[0] <= mem_pct <= expected.memory_pct[1])
        )

    def noted(why: str) -> tuple[Verdict | None, str | None]:
        if verdict is None:
            return None, reason
        evidence = {**verdict.evidence, "profile": {**info, "why": why}}
        return Verdict(verdict.name, verdict.plain, verdict.suggestion, evidence), None

    if verdict is not None and verdict.name in ("idle", "held_not_started"):
        return noted("an idle GPU is never expected, whatever the tool")
    if not expected.confirmed:
        return noted("inferred: shown, not applied, until measured on the cluster or confirmed")
    if not within:
        range_text = f"busy {lo:g}-{hi:g} %"
        return noted(f"outside what {expected.tool} usually shows ({range_text})")
    if verdict is not None and verdict.name == "working_well":
        return noted("working well by the general standard too")
    pct = f"{busy:.0f} %" if busy is not None else "unknown"
    suggestion = None
    if expected.fraction_enough and (job.resources.gpu or 0) >= 1:
        suggestion = f"A GPU fraction is enough for {expected.tool}: ask for one next time"
    evidence = {
        **(verdict.evidence if verdict else _evidence(res, n)),
        "profile": {**info, "applied": True},
        "without_profile": verdict.name if verdict else None,
    }
    plain = f"GPU busy {pct}: as expected for {expected.tool}"
    return Verdict("working_well", plain, suggestion, evidence), None


def _mapped(res: Mapping[str, Any], n: int) -> tuple[Verdict | None, str | None]:
    label = res["verdict"]
    m = res["metrics"]
    busy = m.get("util_median")
    mem = m.get("mem_peak_frac")
    headroom = any(a["label"] == "memory-headroom" for a in res["advisories"])
    evidence = _evidence(res, n)
    name: Name | None = MAP.get(label)
    if label == "unclear" and busy is not None and busy < watch.LOW_UTIL_MEDIAN and headroom:
        name = "too_big_a_gpu"
    if name is None:
        return None, "No clear verdict from these samples; measure the step (step_profile.py)"
    pct = f"{busy:.0f} %" if busy is not None else "unknown"
    plain = {
        "working_well": f"GPU busy {pct}: working well",
        "waiting_on_cpu": (
            f"GPU busy {pct} but uneven: it waits between steps"
            if label == "bursty"
            else f"GPU busy {pct}, low: the GPU waits on the Python process"
        ),
        "waiting_on_data": f"GPU busy {pct}, low: the GPU waits on data loading",
        "too_big_a_gpu": (
            f"GPU busy {pct} and memory {100 * (mem or 0):.0f} % used: "
            "less than a whole GPU would do"
        ),
        "idle": f"GPU idle (at most {m.get('util_max', 0) or 0:.0f} %) over the last {n} samples",
    }[name]
    suggestion = (
        res["action"]
        if name != "too_big_a_gpu"
        else "Ask for a GPU fraction, or use a larger batch"
    )
    if name == "idle":
        suggestion += "; some sites end jobs whose GPUs stay idle"
    if name == "working_well" and headroom:
        suggestion = "Nothing needed; a larger batch could use the spare GPU memory"
    elif name == "working_well":
        suggestion = None
    return Verdict(name=name, plain=plain, suggestion=suggestion, evidence=evidence), None


def verdict_event(job: Job, verdict: Verdict, *, source: str = "collector") -> Event:
    return new(
        "job.verdict",
        site=job.site,
        source=source,
        project=job.project,
        user=job.user,
        subject=job.subject(),
        severity="info" if verdict.name == "working_well" else "notice",
        payload={
            "verdict": verdict.name,
            "evidence": verdict.evidence,
            "suggestion": verdict.suggestion,
            "thresholds_version": verdict.thresholds_version,
            "plain": verdict.plain,
        },
    )


def feedback_event(
    job: Job, verdict: Verdict, *, note: str | None = None, source: str = "ui"
) -> Event:
    """ "This is wrong": kept as an event, for tuning the thresholds per tool from use."""
    return new(
        "verdict.feedback",
        site=job.site,
        source=source,
        project=job.project,
        user=job.user,
        subject=job.subject(),
        payload={
            "verdict": verdict.name,
            "detail": verdict.evidence.get("detail"),
            "thresholds_version": verdict.thresholds_version,
            "agrees": False,
            "note": note,
        },
    )
