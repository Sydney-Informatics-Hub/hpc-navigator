"""The job list of each site, read from the cluster at most every ``ttl_s`` seconds, so many page
loads don't each poll the scheduler. A site that can't be reached keeps its last list, marked
stale with the reason, and never blocks the others (§5A.5).

The collector's loop (``hpcnav.collector.loop``) refreshes these on its own schedule while
``hpcnav serve`` runs; a page or the stream asking for an older list refreshes it too.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from hpcnav.adapters.base import SchedulerAdapter
from hpcnav.connect import ConnectError
from hpcnav.jobs import Job
from hpcnav.queries import SiteView
from hpcnav.site.config import SiteConfig
from hpcnav.store import Store

TTL_S = 30.0


@dataclass
class Snapshot:
    jobs: list[Job] = field(default_factory=list)
    fetched_at: datetime | None = None
    error: str | None = None
    fix: str | None = None
    tried_at: datetime | None = None

    def freshness(self, site: str, now: datetime) -> dict[str, object]:
        return {
            "site": site,
            "fetched_at": self.fetched_at.isoformat() if self.fetched_at else None,
            "age_s": round((now - self.fetched_at).total_seconds(), 1) if self.fetched_at else None,
            "ok": self.error is None and self.fetched_at is not None,
            "error": self.error,
            "fix": self.fix,
        }


class Live:
    def __init__(
        self,
        open_adapter: Callable[[SiteConfig], SchedulerAdapter],
        *,
        ttl_s: float = TTL_S,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._open = open_adapter
        self.ttl_s = ttl_s
        self.now = now
        self._adapters: dict[str, SchedulerAdapter] = {}
        self._signatures: dict[str, tuple[tuple[str, int], ...]] = {}
        self._snaps: dict[str, Snapshot] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def adapter(self, site: SiteConfig) -> SchedulerAdapter:
        """One adapter per site, kept (finding the CLI and its version costs a few calls), and
        opened again once a locally adapted dialect is applied or undone (WP2.7)."""
        from hpcnav import adapt

        with self._guard:
            signature = adapt.signature(site.site)
            if site.site not in self._adapters or self._signatures.get(site.site) != signature:
                self._adapters[site.site] = self._open(site)
                self._signatures[site.site] = signature
            return self._adapters[site.site]

    def _lock(self, site: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(site, threading.Lock())

    def snapshot(
        self, site: SiteConfig, store: Store, *, max_age_s: float | None = None
    ) -> Snapshot:
        """The site's job list, read again if older than ``max_age_s`` (default: the TTL)."""
        limit = self.ttl_s if max_age_s is None else max_age_s
        with self._lock(site.site):
            snap = self._snaps.get(site.site, Snapshot())
            now = self.now()
            last = snap.tried_at
            if last is not None and (now - last).total_seconds() < limit:
                return snap
            view = SiteView(site, store, self.adapter, now=self.now)
            try:
                jobs = view.refresh()
            except ConnectError as exc:
                snap = Snapshot(snap.jobs, snap.fetched_at, str(exc), exc.fix, now)
            except Exception as exc:  # shown as stale with the reason, never a crash
                snap = Snapshot(snap.jobs, snap.fetched_at, str(exc), None, now)
            else:
                snap = Snapshot(jobs, now, None, None, now)
            self._snaps[site.site] = snap
            return snap

    def view(self, site: SiteConfig, store: Store) -> tuple[SiteView, Snapshot]:
        snap = self.snapshot(site, store)
        return SiteView.with_jobs(site, store, self.adapter, snap.jobs, now=self.now), snap

    def forget(self, site: str) -> None:
        """Read the site again on the next request (after "Check now", say)."""
        with self._guard:
            snap = self._snaps.get(site)
            if snap is not None:
                snap.tried_at = None
