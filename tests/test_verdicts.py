from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from hpcnav.events import validate_event
from hpcnav.jobs import Job, Resources
from hpcnav.states import State
from hpcnav.verdicts import THRESHOLDS_VERSION, assess, feedback_event, samples_csv, verdict_event

from tests.test_verdicts_ported import HOST_UTILS, ONE_CORE, jsonl

NOW = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)
GIB = 1024**3


def job(
    state: State = State.RUNNING, started_min: int = 60, gpu: float = 1, node: str | None = None
) -> Job:
    return Job(
        site="apollo",
        id="w1",
        name="esm2",
        state=state,
        node=node,
        started_at=NOW - timedelta(minutes=started_min),
        resources=Resources(gpu=gpu),
    )


def metrics(
    utils: Sequence[float],
    *,
    mem_gib: float = 17,
    total_gib: float = 141,
    gpus: int = 1,
    end_min_ago: int = 0,
    cpu_top: Sequence[float] | None = None,
) -> list[tuple[datetime, dict[str, Any]]]:
    """``cpu_top``: each process's % of a core, as ``hpcnav-run`` records it in every sample."""
    out = []
    for i, u in enumerate(reversed(utils)):
        t = NOW - timedelta(minutes=end_min_ago + i)
        payload: dict[str, Any] = {
            "gpu_util_pct": u,
            "gpu_mem_used_bytes": int(mem_gib * GIB * gpus),
            "gpu_mem_total_bytes": int(total_gib * GIB * gpus),
            "power_w": 200.0 * gpus,
            "gpu_count": gpus,
            "origin": "nvml",
        }
        if cpu_top is not None:
            payload.update(
                cpu_top_pct=list(cpu_top), cpu_cores_used=sum(cpu_top) / 100, origin="nvidia-smi"
            )
        out.append((t, payload))
    return list(reversed(out))


def test_no_verdict_in_the_first_ten_minutes() -> None:
    a = assess(job(started_min=8), metrics([0] * 8), NOW)
    assert a.verdict is None and a.reason and "first 10 minutes" in a.reason


def test_samples_from_the_start_up_window_are_ignored() -> None:
    a = assess(job(started_min=12), metrics([0] * 12), NOW)  # only 2 samples after minute 10
    assert a.verdict is None and a.reason and a.reason.startswith("Not enough GPU samples yet")


def test_not_running_and_held_not_started() -> None:
    assert (
        assess(job(State.FINISHED), metrics([95] * 10), NOW).reason
        == "No verdict: the job is not running"
    )
    held = assess(job(State.STUCK_STARTING, node="node-c"), [], NOW).verdict
    assert held is not None and held.name == "held_not_started"
    assert held.plain == "The GPU is held while the job is stuck starting on node node-c"
    assert assess(job(State.STUCK_STARTING, gpu=0), [], NOW).verdict is None  # CPU job: no GPU held


def test_a_cpu_job_stuck_starting_is_not_said_to_hold_a_gpu() -> None:
    # found live 2026-10-29: a CPU-only check job pulling its image read "and the GPU is held"
    stuck = job(State.STUCK_STARTING, gpu=0, node="node-c")
    assert stuck.plain() == "Stuck starting on node node-c"
    assert job(State.STUCK_STARTING, gpu=0.1).plain().endswith(", and the GPU is held")
    assert job(State.STUCK_STARTING, gpu=1, node="node-c").plain() == (
        "Stuck starting on node node-c, and the GPU is held"
    )


def test_working_well_with_spare_memory_suggests_a_bigger_batch() -> None:
    v = assess(job(), metrics([95, 97, 99, 96, 98, 94], mem_gib=120), NOW).verdict
    assert v is not None and v.name == "working_well" and v.suggestion is None
    assert v.plain == "GPU busy 96 %: working well"
    v2 = assess(job(), metrics([95, 97, 99, 96, 98, 94], mem_gib=17), NOW).verdict
    assert v2 is not None and v2.suggestion and "larger batch" in v2.suggestion


def test_the_real_h200_pattern() -> None:
    """35-51 % busy, 17 of 141 GB: with `top` showing Python pinned to a core it is waiting on
    the CPU; from GPU samples alone, too big a GPU."""
    v = assess(job(), metrics(HOST_UTILS), NOW, top_text=ONE_CORE).verdict
    assert v is not None and v.name == "waiting_on_cpu"
    assert v.plain == "GPU busy 44 %, low: the GPU waits on the Python process"
    alone = assess(job(), metrics(HOST_UTILS), NOW).verdict
    assert (
        alone is not None
        and alone.name == "too_big_a_gpu"
        and "fraction" in (alone.suggestion or "")
    )


def test_the_h200_run_reads_waiting_on_the_cpu_from_its_samples() -> None:
    """The same run, judged over its run (no ``top``): with the CPU the wrapper records, the
    busiest process at 100 % of a core makes it waiting on the CPU; without, too big a GPU."""
    v = assess(job(), metrics(HOST_UTILS, cpu_top=[100.0, 3.1, 0.0]), NOW).verdict
    assert v is not None and v.name == "waiting_on_cpu"
    assert v.evidence["processes_read"] is True and v.evidence["processes_from"] == "samples"
    assert "the job's busiest process (from its samples) at 100 % of a core" in v.evidence["text"]
    assert "recorded" not in v.evidence["text"] and "PID" not in v.evidence["text"]
    alone = assess(job(), metrics(HOST_UTILS), NOW).verdict
    assert alone is not None and alone.name == "too_big_a_gpu"
    assert alone.evidence["processes_read"] is False and "processes_from" not in alone.evidence


def test_recorded_processes_take_the_median_of_each_rank() -> None:
    from hpcnav.verdicts import recorded_processes

    samples = metrics([40] * 5, cpu_top=[0.0])
    for (_, p), top in zip(samples, ([100, 2], [99, 4], [0], [101, 3, 1], [98]), strict=True):
        p["cpu_top_pct"] = top
    procs = recorded_processes(samples)
    assert procs is not None and [p["cpu"] for p in procs] == [99, 2, 0]
    assert recorded_processes(metrics([40] * 5)) is None


def test_waiting_on_data_from_the_training_log() -> None:
    log = jsonl(*[{"loss": 1.5, "data_wait_share": 0.35} for _ in range(10)])
    v = assess(job(), metrics(HOST_UTILS), NOW, train_log=log).verdict
    assert v is not None and v.name == "waiting_on_data"
    assert v.plain.endswith("waits on data loading")


def test_bursty_and_idle_and_unclear() -> None:
    bursty = assess(job(), metrics([0, 95, 0, 95, 5, 98, 0, 96]), NOW).verdict
    assert bursty is not None and bursty.name == "waiting_on_cpu" and "uneven" in bursty.plain
    idle = assess(job(), metrics([0, 1, 0, 2, 0, 0], mem_gib=30), NOW).verdict
    assert idle is not None and idle.name == "idle" and "idle" in (idle.suggestion or "")
    unclear = assess(job(), metrics([68, 72, 70, 75, 71, 69], mem_gib=80), NOW)
    assert unclear.verdict is None and unclear.reason and "step_profile.py" in unclear.reason


def test_only_the_last_twenty_minutes_count() -> None:
    old_idle = metrics([0] * 30, end_min_ago=21)
    busy_now = metrics([95] * 20, mem_gib=120)
    v = assess(job(started_min=120), old_idle + busy_now, NOW).verdict
    assert v is not None and v.name == "working_well"


def test_multi_gpu_payloads_become_one_row_per_gpu() -> None:
    text = samples_csv(metrics([90], gpus=4))
    assert len(text.strip().splitlines()) == 1 + 4


def test_events_are_valid_and_record_the_thresholds() -> None:
    j = job()
    v = assess(j, metrics(HOST_UTILS), NOW, top_text=ONE_CORE).verdict
    assert v is not None
    ev = verdict_event(j, v)
    assert validate_event(ev.to_dict()) == []
    assert (
        ev.payload["thresholds_version"] == THRESHOLDS_VERSION
        and ev.payload["evidence"]["detail"] == "host-bound"
    )
    fb = feedback_event(j, v, note="this tool is CPU-bound by design")
    assert validate_event(fb.to_dict()) == [] and fb.payload["agrees"] is False


TOP_HOST_BOUND = """top - 10:00:00 up 3 days,  0 users,  load average: 1.02, 1.01, 1.00
Tasks:   4 total,   1 running,   3 sleeping,   0 stopped,   0 zombie

    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND
      1 1000      20   0   30.1g   9.2g 512.0m R 100.0   0.4  41:07.33 python
     88 1000      20   0    1.1g   0.1g  12.0m S   0.7   0.0   0:01.02 bash
"""


def test_a_spot_check_judges_a_few_live_readings_and_says_so() -> None:
    """``hpcnav verdict --sample`` (E1, 2026-11-05): no 10-minute wait, no 5-minute span."""
    a = assess(job(started_min=3), metrics([0, 1, 0], mem_gib=2), NOW, spot=True)
    assert a.verdict and a.verdict.evidence["spot"] is True
    assert "from a few readings just taken" in a.verdict.plain
    assert assess(job(), metrics([0]), NOW, spot=True).verdict is None


def test_the_processes_turn_a_too_big_gpu_into_host_bound() -> None:
    """The H200 run (2026-09-29): 35-51 % busy, 17 of 141 GB, one core at 100 %. From GPU
    samples alone it reads as too big a GPU; with ``top`` it reads as waiting on the host."""
    samples = metrics([35, 51, 42, 38], mem_gib=17)
    without = assess(job(), samples, NOW, spot=True)
    with_top = assess(job(), samples, NOW, top_text=TOP_HOST_BOUND, spot=True)
    assert with_top.verdict and with_top.verdict.evidence["processes_read"] is True
    assert with_top.verdict.evidence["detail"] == "host-bound"
    assert not without.verdict or without.verdict.evidence["detail"] != "host-bound"


def test_no_start_event_counts_from_submission_and_says_so() -> None:
    j = job()
    j = j.model_copy(update={"started_at": None, "submitted_at": NOW - timedelta(minutes=60)})
    a = assess(j, metrics([0] * 20, mem_gib=2), NOW)
    assert a.verdict and a.verdict.evidence["start"] == "unknown: counted from submission"


# Apollo, 2026-11-05: a 0.1-GPU job asleep while the shared H200 was busy with other jobs.
TOP_ASLEEP = """top - 08:50:45 up 27 days,  7:46,  0 user,  load average: 111.96, 108.03, 104.24
Tasks:   6 total,   1 running,   5 sleeping,   0 stopped,   0 zombie

    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND
      1 547926    20   0    6572   4120   3504 S   0.0   0.0   0:00.14 bash
    591 547926    20   0    4680   1332   1148 S   0.0   0.0   0:00.00 tee
    597 547926    20   0   18.0g 725024 343636 S   0.0   0.0   4:01.93 python
    600 547926    20   0    6572   2516   1896 S   0.0   0.0   0:00.00 bash
    670 547926    20   0    4672   1332   1148 S   0.0   0.0   0:00.00 sleep
    698 547926    20   0   11056   6152   3900 R   0.0   0.0   0:00.03 top
"""


def test_a_busy_shared_gpu_is_not_this_jobs_work() -> None:
    """A GPU fraction reads the whole GPU's busy figure: 100 % says nothing about this job."""
    samples = metrics([100, 100, 100], mem_gib=0.8, total_gib=14)
    whole = assess(job(gpu=1), samples, NOW, spot=True)
    assert whole.verdict and whole.verdict.name == "working_well"
    a = assess(job(gpu=0.1), samples, NOW, spot=True)
    assert a.verdict is None and a.reason
    assert "shared with other jobs" in a.reason and "--sample" in a.reason
    working = assess(job(gpu=0.1), samples, NOW, top_text=TOP_HOST_BOUND, spot=True)
    assert working.verdict is None and working.reason
    assert "python, is at 100 % of a core" in working.reason


def test_a_job_asleep_on_a_busy_shared_gpu_is_idle() -> None:
    samples = metrics([100, 100, 100], mem_gib=0.8, total_gib=14)
    v = assess(job(gpu=0.1), samples, NOW, top_text=TOP_ASLEEP, spot=True).verdict
    assert v and v.name == "idle" and v.evidence["detail"] == "processes-idle"
    assert v.evidence["gpu_shared"] is True and "other jobs' work" in v.plain
    assert "shared GPU" in v.evidence["text"] and "0 % of a core" in v.evidence["text"]
    assert validate_event(verdict_event(job(gpu=0.1), v).to_dict()) == []


def test_a_fraction_whose_processes_are_idle_reads_idle_from_its_samples() -> None:
    """Over the run, not only on demand: the samples' CPU shows the job asleep while the shared
    GPU is busy with other jobs; the same samples with a busy process give no verdict."""
    asleep = metrics([100] * 20, mem_gib=0.8, total_gib=14, cpu_top=[0.4, 0.0, 0.0])
    v = assess(job(gpu=0.1), asleep, NOW).verdict
    assert v and v.name == "idle" and v.evidence["detail"] == "processes-idle"
    assert v.evidence["processes_from"] == "samples"
    assert validate_event(verdict_event(job(gpu=0.1), v).to_dict()) == []
    working = metrics([100] * 20, mem_gib=0.8, total_gib=14, cpu_top=[100.0, 1.0])
    a = assess(job(gpu=0.1), working, NOW)
    assert a.verdict is None and a.reason
    assert "busiest process (from its samples) is at 100 % of a core, so it is working" in a.reason


def test_low_use_on_a_shared_gpu_still_holds_as_an_upper_bound() -> None:
    idle = assess(job(gpu=0.5), metrics([0] * 20, mem_gib=2, total_gib=70), NOW).verdict
    assert idle and idle.name == "idle" and idle.evidence["gpu_shared"] is True
    low = assess(job(gpu=0.5), metrics([35, 51, 42, 38]), NOW, top_text=TOP_HOST_BOUND, spot=True)
    assert low.verdict and low.verdict.evidence["detail"] == "host-bound"
    assert "busy at most" in low.verdict.plain
