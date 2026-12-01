"""Ending cleanly on SIGTERM (GPU_EFFICIENCY_GUIDE.md §7.7).

A scheduler that preempts a job, or (with Slurm's ``--signal``) warns that the time limit is
near, sends SIGTERM. The handler only sets a flag: the training loop finishes its step, saves a
checkpoint, and calls ``stop.exit()``, which records ``job.exit`` and exits 143.

    stop = hpcnav_job.graceful_stop()
    for step, batch in enumerate(loader):
        train_step(batch)
        if stop:
            ckpt.save_torch(state(), step)
            stop.exit()
"""

import signal
import sys
from types import FrameType
from typing import Any, NoReturn, Optional

from hpcnav_job.reporter import Reporter, default_reporter


class GracefulStop:
    def __init__(
        self, reporter: Optional[Reporter] = None, signals: Any = (signal.SIGTERM,)
    ) -> None:
        self.reporter = reporter
        self.signal_name: Optional[str] = None
        self._previous = {}
        for sig in signals:
            self._previous[sig] = signal.signal(sig, self._handle)

    def _handle(self, signum: int, frame: Optional[FrameType]) -> None:
        self.signal_name = signal.Signals(signum).name.replace("SIG", "")
        print(
            "[hpcnav-job] {} received: finishing this step, then saving".format(self.signal_name),
            flush=True,
        )

    def __bool__(self) -> bool:
        return self.signal_name is not None

    @property
    def requested(self) -> bool:
        return bool(self)

    def exit(self, code: int = 143) -> NoReturn:
        """Record the ending and leave with 143: interrupted, not finished."""
        reporter = self.reporter or default_reporter()
        reporter.emit(
            "job.exit",
            {"exit_code": code, "signal": self.signal_name or "TERM", "wrapped_exit": None},
        )
        sys.stdout.flush()
        sys.exit(code)

    def restore(self) -> None:
        for sig, handler in self._previous.items():
            signal.signal(sig, handler)


def graceful_stop(reporter: Optional[Reporter] = None) -> GracefulStop:
    return GracefulStop(reporter)
