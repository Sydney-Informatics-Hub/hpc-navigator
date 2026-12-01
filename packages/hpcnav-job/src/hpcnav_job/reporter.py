"""The in-job reporter: progress and other events, appended to a JSON Lines file on shared
storage (``$HPCNAV_EVENTS_DIR/<workload>/<part>.jsonl``). The job needs no network access."""

import threading
import time
from typing import Any, Callable, Dict, Optional

from hpcnav_job._events import JsonlWriter, make_event
from hpcnav_job.identity import Identity, detect

PROGRESS_EVERY_S = 30.0


class Reporter:
    def __init__(
        self,
        identity: Optional[Identity] = None,
        *,
        events_dir: Optional[str] = None,
        source: str = "hpcnav-job",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.identity = identity or detect()
        self.source = source
        self.clock = clock
        self.writer = JsonlWriter(self.identity.events_file(events_dir))
        self._last_progress = -1e18
        self._progress_started: Optional[float] = None
        self._lock = threading.Lock()

    @property
    def path(self) -> Optional[str]:
        return self.writer.path

    def emit(self, kind: str, payload: Dict[str, Any], *, severity: str = "info") -> bool:
        ident = self.identity
        event = make_event(
            kind,
            payload,
            site=ident.site,
            source=self.source,
            subject=ident.subject(),
            project=ident.project,
            user=ident.user,
            severity=severity,
            when=self.clock(),
        )
        return self.writer.write(event)

    def progress(self, done: float, total: Optional[float] = None, unit: str = "samples") -> bool:
        """Report work done, in the job's own units. At most one event per 30 s, except the
        last one (``done >= total``), which is always written."""
        now = self.clock()
        finished = total is not None and done >= total
        with self._lock:
            if self._progress_started is None:
                self._progress_started = now
            if not finished and now - self._last_progress < PROGRESS_EVERY_S:
                return False
            self._last_progress = now
            started = self._progress_started
        eta = None
        if total and done > 0 and not finished:
            eta = round((now - started) / done * (total - done), 1)
        payload: Dict[str, Any] = {"done": done, "total": total, "unit": unit, "eta_s": eta}
        return self.emit("progress", payload)


_default: Optional[Reporter] = None


def default_reporter() -> Reporter:
    global _default
    if _default is None:
        _default = Reporter()
    return _default


def progress(done: float, total: Optional[float] = None, unit: str = "samples") -> bool:
    """``hpcnav_job.progress(31, 48, unit="samples")``: report progress from anywhere."""
    return default_reporter().progress(done, total, unit)
