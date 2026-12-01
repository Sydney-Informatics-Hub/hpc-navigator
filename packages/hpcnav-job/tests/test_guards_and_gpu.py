import json

from hpcnav_job import guards
from hpcnav_job.cpu import CpuReading
from hpcnav_job.gpu import GpuReading, GpuSampler, parse_nvidia_smi
from hpcnav_job.record import build_record
from hpcnav_job.reporter import Reporter

MIB = 1024 * 1024


def lines(*items: "tuple[float, str, str]") -> "list[tuple[float, str, str]]":
    return [(float(t), w, d) for t, w, d in items]


def test_failed_starts_in_a_row() -> None:
    w = 7200
    assert guards.failed_in_a_row([], w) == 0
    assert (
        guards.failed_in_a_row(
            lines((0, "start", ""), (5, "end", "1"), (10, "start", ""), (15, "end", "1")), w
        )
        == 2
    )
    # a start with no end (killed outright) counts as failed
    assert (
        guards.failed_in_a_row(lines((0, "start", ""), (10, "start", ""), (15, "end", "137")), w)
        == 2
    )
    # a success, a signal or a guard breaks the run
    assert (
        guards.failed_in_a_row(
            lines(
                (0, "start", ""),
                (1, "end", "1"),
                (2, "start", ""),
                (3, "end", "0"),
                (4, "start", ""),
                (5, "end", "1"),
            ),
            w,
        )
        == 1
    )
    assert (
        guards.failed_in_a_row(
            lines((0, "start", ""), (1, "end", "sig-TERM"), (2, "start", ""), (3, "end", "2")), w
        )
        == 1
    )
    # a resubmission long after the last failure starts afresh
    assert (
        guards.failed_in_a_row(
            lines((0, "start", ""), (1, "end", "1"), (100000, "start", ""), (100001, "end", "1")), w
        )
        == 1
    )


def test_attempt_file_round_trip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    d = str(tmp_path / "guard")
    guards.append_attempt(d, "start", when=1.0)
    guards.append_attempt(d, "end", "3", when=2.0)
    with open(guards.attempts_path(d), "a") as fh:
        fh.write("garbage line\n")
    assert guards.read_attempts(d) == [(1.0, "start", ""), (2.0, "end", "3")]


def test_time_cap_with_extension(tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert guards.time_cap_s(None, None) is None
    assert guards.time_cap_s(2, None) == 3 * 3600
    (tmp_path / guards.EXTEND).write_text("4\n")
    assert guards.time_cap_s(2, str(tmp_path)) == 7 * 3600
    (tmp_path / guards.EXTEND).write_text("lots")
    assert guards.time_cap_s(2, str(tmp_path)) == 3 * 3600


def test_parse_nvidia_smi() -> None:
    text = "34, 17000, 143771, 201.5\n90, 80000, 143771, [N/A]\nbad line\n"
    assert parse_nvidia_smi(text) == [
        GpuReading(34.0, 17000 * MIB, 143771 * MIB, 201.5),
        GpuReading(90.0, 80000 * MIB, 143771 * MIB, None),
    ]


class FakeGpu:
    origin = "nvidia-smi"

    def __init__(self, utils: "list[float]") -> None:
        self.utils = list(utils)

    def read(self) -> "list[GpuReading]":
        return [GpuReading(self.utils.pop(0), 10 * MIB, 100 * MIB, 50.0)]


def test_sampler_averages_a_window_into_one_event(job_env) -> None:  # type: ignore[no-untyped-def]
    seen: "list[float]" = []
    reporter = Reporter()
    sampler = GpuSampler(
        reporter, source=FakeGpu([20, 40, 60]), on_report=lambda util, cpu: seen.append(util)
    )
    for _ in range(3):
        sampler.sample()
    sampler.flush()
    sampler.flush()  # nothing new: no event
    assert reporter.path
    with open(reporter.path) as fh:
        [event] = [json.loads(line) for line in fh]
    p = event["payload"]
    assert (event["kind"], p["gpu_util_pct"], p["gpu_count"], p["origin"]) == (
        "job.metrics",
        40.0,
        1,
        "nvidia-smi",
    )
    assert p["gpu_mem_used_bytes"] == 10 * MIB and p["power_w"] == 50.0
    assert "cpu_cores_used" not in p and "cpu_top_pct" not in p  # no CPU reader given
    assert seen == [40.0]


class FakeCpu:
    def read(self) -> "CpuReading":
        return CpuReading(152.04, [100.0, 50.04, 2.0])


def test_sampler_adds_the_jobs_cpu_like_the_bash_wrapper(job_env) -> None:  # type: ignore[no-untyped-def]
    seen: "list[tuple[float, object]]" = []
    reporter = Reporter()
    sampler = GpuSampler(
        reporter,
        source=FakeGpu([10]),
        cpu=FakeCpu(),  # type: ignore[arg-type]
        on_report=lambda util, cpu: seen.append((util, cpu)),
    )
    sampler.sample()
    sampler.flush()
    assert reporter.path
    with open(reporter.path) as fh:
        [event] = [json.loads(line) for line in fh]
    assert event["payload"]["cpu_cores_used"] == 1.52
    assert event["payload"]["cpu_top_pct"] == [100.0, 50.0, 2.0]
    assert seen == [(10.0, 152.04)]


class NoPowerGpu(FakeGpu):
    def read(self) -> "list[GpuReading]":
        return [GpuReading(self.utils.pop(0), 10 * MIB, 100 * MIB, None)]


def test_power_is_left_out_when_no_gpu_reports_it(job_env) -> None:  # type: ignore[no-untyped-def]
    reporter = Reporter()
    sampler = GpuSampler(reporter, source=NoPowerGpu([20]))
    sampler.sample()
    sampler.flush()
    assert reporter.path
    with open(reporter.path) as fh:
        [event] = [json.loads(line) for line in fh]
    assert "power_w" not in event["payload"]


def test_no_gpu_means_no_sampler(job_env) -> None:  # type: ignore[no-untyped-def]
    sampler = GpuSampler(Reporter(), source=None)
    sampler.source = None
    assert not sampler.available


def test_record_keeps_env_names_not_values(tmp_path) -> None:  # type: ignore[no-untyped-def]
    rec = build_record(
        ["python", "train.py"],
        env={"HF_TOKEN": "secret", "OMP_NUM_THREADS": "8"},
        cwd=str(tmp_path),
    )
    assert rec["env_names"] == ["HF_TOKEN", "OMP_NUM_THREADS"]
    assert rec["env_values"] == {"OMP_NUM_THREADS": "8"}
    assert "secret" not in json.dumps(rec)
    assert rec["git_commit"] is None  # not a git checkout


def test_tree_ticks_sums_the_command_and_everything_it_started(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from hpcnav_job.cpu import TreeCpu, tree_ticks

    def stat(pid: int, comm: str, ppid: int, utime: int, stime: int) -> None:
        d = tmp_path / str(pid)
        d.mkdir()
        rest = ["S", str(ppid)] + ["0"] * 9 + [str(utime), str(stime)] + ["0"] * 5
        (d / "stat").write_text("{} ({}) {}\n".format(pid, comm, " ".join(rest)))

    stat(1, "bash", 0, 1, 1)  # the pod's shell: not ours
    stat(10, "python", 1, 300, 20)  # the command
    stat(11, "pt_data_worker (0)", 10, 50, 5)  # a child with spaces and parentheses
    stat(12, "sh", 11, 2, 0)  # a grandchild
    stat(20, "tee", 1, 7, 0)  # a sibling: not ours
    (tmp_path / "self").mkdir()
    assert tree_ticks(10, str(tmp_path)) == 300 + 20 + 50 + 5 + 2
    assert tree_ticks(99, str(tmp_path)) is None
    assert tree_ticks(10, str(tmp_path / "missing")) is None

    cpu = TreeCpu(10, str(tmp_path))
    cpu.hz, cpu._at = 100.0, cpu._at - 2  # two seconds since the first reading
    stat_path = tmp_path / "10" / "stat"
    stat_path.write_text(stat_path.read_text().replace(" 300 20 ", " 500 20 "))  # 1 core for 2 s
    (tmp_path / "11" / "stat").unlink()  # the worker ended (its child 12 is no longer ours)
    stat(13, "worker", 10, 100, 0)  # a new one: all its ticks are in this window
    reading = cpu.read()
    assert reading is not None
    assert [round(x, 1) for x in reading.top] == [100.0, 50.0]
    assert round(reading.percent, 1) == (520 + 100 - (320 + 55 + 2)) / 2
