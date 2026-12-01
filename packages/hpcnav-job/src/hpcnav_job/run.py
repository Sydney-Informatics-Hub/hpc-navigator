"""``python -m hpcnav_job.run [options] -- COMMAND ...``: run any command as a protected job.

``wrappers/hpcnav-run`` hands over to this when the image has Python 3.9 or later with this
package installed. It does what ``train_wrapper.sh`` from the onboarding guide does, plus the
guards and events:

- TERM, INT and HUP are forwarded to the command, and the wrapper waits until it has exited,
  so a checkpoint handler can finish; then it exits 143 (an interruption).
- Output is copied to ``--log`` on shared storage, so it outlives the pod (P5).
- ``--done-marker``: if it exists, do nothing; written only on a clean, uninterrupted success.
- After a normal end it exits 0, logging the real code, so a scheduler that re-creates failed
  pods does not loop (P1); ``--exit real`` passes the real code on.
- Guards: crash loop (``--max-failures``, default 3), time cap (``--expected-hours``), idle GPU
  (``--idle-minutes``, off by default). Each that fires writes ``job.guard``. With
  ``--shared-gpu`` (a GPU fraction), whose busy figure is the whole GPU's, the idle guard judges
  the command's own CPU use instead.
- Events: ``job.record`` at start, ``job.metrics`` each minute when there is a GPU, ``job.exit``.

Every line it prints starts with ``[hpcnav-run]``.
"""

import argparse
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from typing import IO, Any, Callable, Dict, List, Optional

from hpcnav_job import guards
from hpcnav_job.cpu import TreeCpu
from hpcnav_job.gpu import GpuSampler
from hpcnav_job.record import write_record
from hpcnav_job.reporter import Reporter

TAG = "[hpcnav-run]"
FORWARDED = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def parse_args(argv: List[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="hpcnav-run", description="Run a command as a protected job.")
    p.add_argument("--log", help="also append all output to this file (put it on shared storage)")
    p.add_argument("--done-marker", help="skip if this file exists; write it after a clean success")
    p.add_argument("--exit", choices=("zero", "real"), default="zero", dest="exit_mode")
    p.add_argument("--expected-hours", type=float, help="time cap at 1.5 x this (plus extensions)")
    p.add_argument(
        "--grace", type=float, default=120.0, help="seconds after TERM before KILL (default 120)"
    )
    p.add_argument(
        "--max-failures", type=int, default=3, help="refuse to start after this many failed starts"
    )
    p.add_argument("--failure-window", type=float, default=7200.0, help=argparse.SUPPRESS)
    p.add_argument(
        "--idle-minutes", type=float, help="stop when the GPU is idle this long (after 10 min)"
    )
    p.add_argument("--idle-below", type=float, default=5.0, help=argparse.SUPPRESS)
    p.add_argument(
        "--shared-gpu",
        action="store_true",
        help="the GPU is a fraction, shared with other jobs: judge idleness by the command's CPU",
    )
    p.add_argument(
        "--idle-after",
        type=float,
        default=float(os.environ.get("HPCNAV_RUN_IDLE_AFTER_S") or 600),
        help=argparse.SUPPRESS,
    )
    p.add_argument(
        "--guard-dir", help="where the guards keep their files (default: beside the job's events)"
    )
    p.add_argument(
        "--check-every",
        type=float,
        default=float(os.environ.get("HPCNAV_RUN_CHECK_S") or 60),
        help=argparse.SUPPRESS,
    )
    p.add_argument("--no-record", action="store_true", help="skip the reproducibility record")
    p.add_argument("command", nargs=argparse.REMAINDER)
    args = p.parse_args(argv)
    if args.command[:1] == ["--"]:
        args.command = args.command[1:]
    if not args.command:
        p.error("no command given; put it after --")
    return args


def say(msg: str, out: Optional[IO[str]] = None) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    print("{} {} {}".format(TAG, stamp, msg), file=out or sys.stdout, flush=True)


class Tee:
    """Copies the command's output to stdout and, if given, the log file."""

    def __init__(self, log_path: Optional[str], out: IO[str]) -> None:
        self.out = out
        self.log: Optional[IO[str]] = None
        if log_path:
            try:
                os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
                self.log = open(log_path, "a", encoding="utf-8", errors="replace")  # noqa: SIM115 - open for the whole run
            except OSError as exc:
                out.write(
                    "{} cannot write --log {}: {}; logging to stdout only\n".format(
                        TAG, log_path, exc
                    )
                )

    def write(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()
        if self.log:
            try:
                self.log.write(text)
                self.log.flush()
            except OSError:
                pass

    def pump(self, stream: IO[bytes]) -> None:
        for raw in iter(stream.readline, b""):
            self.write(raw.decode("utf-8", errors="replace"))

    def close(self) -> None:
        if self.log:
            self.log.close()


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    reporter = Reporter(source="hpcnav-run")
    ident = reporter.identity
    guard_dir = args.guard_dir or (
        os.path.join(ident.job_dir() or "", "guard") if ident.job_dir() else None
    )
    original_stdout = sys.stdout
    tee = Tee(args.log, original_stdout)

    class _ToTee:
        def write(self, s: str) -> int:
            tee.write(s)
            return len(s)

        def flush(self) -> None:
            pass

    sys.stdout = _ToTee()
    try:
        return _run(args, reporter, guard_dir, tee)
    finally:
        sys.stdout = original_stdout
        tee.close()


def _run(args: argparse.Namespace, reporter: Reporter, guard_dir: Optional[str], tee: Tee) -> int:
    ident = reporter.identity
    if args.done_marker and os.path.exists(args.done_marker):
        say("done-marker {} exists; nothing to do".format(args.done_marker))
        return 0
    if reporter.path is None:
        say("HPCNAV_EVENTS_DIR is not set: no events, and the crash-loop guard is off")

    # Crash-loop guard
    if guard_dir:
        failed = guards.failed_in_a_row(guards.read_attempts(guard_dir), args.failure_window)
        if failed >= args.max_failures:
            say(
                "crash-loop guard: the last {} starts failed; not starting again. Read the log, "
                "fix the cause, then resubmit under a new name (or remove {})".format(
                    failed, guards.attempts_path(guard_dir)
                )
            )
            reporter.emit(
                "job.guard",
                {
                    "guard": "crash_loop",
                    "limit": args.max_failures,
                    "observed": failed,
                    "action": "stopped",
                },
                severity="warning",
            )
            reporter.emit("job.exit", {"exit_code": None, "signal": None, "wrapped_exit": 0})
            return 0
        guards.append_attempt(guard_dir, "start")

    if not args.no_record:
        try:
            write_record(reporter, args.command)
        except Exception as exc:  # the record must never stop the job
            say("could not write the run record: {}".format(exc))

    say(
        "start on {} ({} {}): {}".format(
            os.environ.get("HOSTNAME", "?"), ident.workload, ident.part, " ".join(args.command)
        )
    )
    try:
        child = subprocess.Popen(args.command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as exc:
        say("cannot start the command: {}".format(exc))
        if guard_dir:
            guards.append_attempt(guard_dir, "end", "127")
        reporter.emit(
            "job.exit",
            {"exit_code": 127, "signal": None, "wrapped_exit": _wrapped(127, args)},
            severity="warning",
        )
        return _wrapped(127, args)

    state: Dict[str, Any] = {"signal": None, "guard": None}
    lock = threading.Lock()

    def forward(signum: int, frame: object) -> None:
        name = signal.Signals(signum).name.replace("SIG", "")
        with lock:
            state["signal"] = state["signal"] or name
        say("{} received; forwarding it to the command (PID {})".format(name, child.pid))
        with contextlib.suppress(OSError):
            child.send_signal(signum)

    for sig in FORWARDED:
        signal.signal(sig, forward)

    pump = threading.Thread(target=tee.pump, args=(child.stdout,), daemon=True)
    pump.start()

    def stop_child(guard: str, limit: object, observed: object) -> None:
        with lock:
            if state["guard"] or state["signal"]:
                return
            state["guard"] = (guard, limit, observed)
        say(
            "{} guard fired (limit {}, observed {}); sending TERM so it can save".format(
                guard, limit, observed
            )
        )
        try:
            child.terminate()
        except OSError:
            return
        deadline = time.monotonic() + args.grace
        while child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.2)
        if child.poll() is None:
            say("the command did not stop within {:.0f} s; killing it".format(args.grace))
            child.kill()

    sampler = _idle_watch(args, reporter, stop_child, child.pid)
    started = time.monotonic()
    while child.poll() is None:
        cap = guards.time_cap_s(args.expected_hours, guard_dir)
        if cap is not None and time.monotonic() - started > cap:
            threading.Thread(
                target=stop_child,
                daemon=True,
                args=(
                    "time_cap",
                    round(cap / 3600, 3),
                    round((time.monotonic() - started) / 3600, 3),
                ),
            ).start()
        _wait(child, args.check_every)
    rc = child.wait()
    pump.join(timeout=10)
    if sampler is not None:
        sampler.stop()

    sig, guard = state["signal"], state["guard"]
    if guard:
        name, limit, observed = guard
        stopped_by_term = rc in (0, 143, -signal.SIGTERM)
        reporter.emit(
            "job.guard",
            {
                "guard": name,
                "limit": limit,
                "observed": observed,
                "action": "checkpointed_and_stopped" if stopped_by_term else "stopped",
            },
            severity="warning",
        )
    if guard_dir:
        guards.append_attempt(
            guard_dir, "end", "sig-" + sig if sig else ("guard" if guard else str(rc))
        )
    if sig:
        say(
            "exit {} ({} received: exiting 143 so the scheduler sees an interruption)".format(
                rc, sig
            )
        )
        reporter.emit(
            "job.exit", {"exit_code": rc, "signal": sig, "wrapped_exit": 143}, severity="notice"
        )
        return 143
    if guard:
        say(
            "exit {} after the {} guard; exiting 0 so the job is not restarted".format(rc, guard[0])
        )
        reporter.emit(
            "job.exit", {"exit_code": rc, "signal": "TERM", "wrapped_exit": 0}, severity="warning"
        )
        return 0
    say("exit {}".format(rc))
    if rc == 0 and args.done_marker:
        _write_marker(args.done_marker, args.command)
    wrapped = _wrapped(rc, args)
    if rc != 0 and wrapped == 0:
        say(
            "exiting 0 (--exit zero) so a scheduler that re-creates failed pods does not loop; "
            "the real code is {}, above".format(rc)
        )
    reporter.emit(
        "job.exit",
        {"exit_code": rc, "signal": None, "wrapped_exit": wrapped},
        severity="info" if rc == 0 else "warning",
    )
    return wrapped


def _wrapped(rc: int, args: argparse.Namespace) -> int:
    return rc if args.exit_mode == "real" else 0


def _wait(child: "subprocess.Popen[bytes]", seconds: float) -> None:
    with contextlib.suppress(subprocess.TimeoutExpired):
        child.wait(timeout=seconds)


def _write_marker(path: str, command: List[str]) -> None:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = "{}.tmp.{}".format(path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(
                "completed {}: {}\n".format(
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), " ".join(command)
                )
            )
        os.replace(tmp, path)
        say("wrote done-marker {}".format(path))
    except OSError as exc:
        say("could not write done-marker {}: {}".format(path, exc))


def _idle_watch(
    args: argparse.Namespace,
    reporter: Reporter,
    stop_child: Callable[[str, object, object], None],
    child_pid: int,
) -> Optional[GpuSampler]:
    """GPU samples each minute; with --idle-minutes, the idle guard watches them. On a shared
    GPU it watches the command's own CPU, as the GPU's busy figure includes other jobs'."""
    started = time.monotonic()
    idle_since: Dict[str, Optional[float]] = {"t": None}
    cpu = TreeCpu(child_pid)
    if args.shared_gpu and args.idle_minutes and not cpu.available:
        say("the GPU is shared and the job's CPU use can't be read, so the idle guard is off")

    def on_report(util: float, own: Optional[float]) -> None:
        busy = util
        if args.shared_gpu:
            if own is None:
                return
            busy = own
        if not args.idle_minutes or time.monotonic() - started < args.idle_after:
            return  # no judging in the first 10 min
        if busy >= args.idle_below:
            idle_since["t"] = None
            return
        since = idle_since["t"] = idle_since["t"] or time.monotonic()
        idle_min = (time.monotonic() - since) / 60
        if idle_min >= args.idle_minutes:
            threading.Thread(
                target=stop_child, daemon=True, args=("idle", args.idle_minutes, round(idle_min, 1))
            ).start()

    report = min(60.0, args.check_every)
    sampler = GpuSampler(
        reporter,
        on_report=on_report,
        sample_every_s=min(15.0, report / 4),
        report_every_s=report,
        cpu=cpu if cpu.available else None,
    )
    if not sampler.available:
        if args.idle_minutes:
            say("no GPU visible, so the idle guard is off")
        return None
    return sampler.start()


if __name__ == "__main__":
    sys.exit(main())
