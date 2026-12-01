"""The collector's loop while ``hpcnav serve`` runs: one thread per site, so a site that is down
(VPN off) shows as stale without holding up the others (§5A.5).

- **Job list:** every 30 s while a job is active, every 5 minutes otherwise (§5 "Polling").
- **Event sync:** every 10 minutes while a job is active or one has ended since the last good
  sync (perhaps while this machine was off); none while nothing runs, as nothing new is
  written, except when asked (``sync_now``). Each sync is a free CPU job on a laptop.
- **Verdicts:** each round, active jobs are assessed from their GPU samples, and a changed
  verdict is stored, so job lists and "needs your attention" show it.
- **Cluster changes (WP2.7):** the scheduler's version is read once an hour, and whatever the
  adapter met that its dialect doesn't know is kept for the "the cluster changed" alert.
- **Queued transfers:** each round, an approved transfer waiting for a job starts once that
  job has finished (``hpcnav.actions.move.run_queued``).
- **Errors:** the wait doubles after each failure, up to an hour, and resets after a success.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime

from hpcnav import adapt, alerts
from hpcnav.actions import ActionRefused, Context
from hpcnav.actions import move as move_actions
from hpcnav.agents import AgentInfo
from hpcnav.collector import SyncResult, state_key, sync_events
from hpcnav.collector.live import Live
from hpcnav.mover import SPACE_KEY
from hpcnav.queries import SiteView
from hpcnav.site import resolve_sites
from hpcnav.site.config import SiteConfig
from hpcnav.states import ACTIVE
from hpcnav.store import Store

log = logging.getLogger("hpcnav.collector")

LIST_ACTIVE_S = 30.0
LIST_IDLE_S = 300.0
SYNC_ACTIVE_S = 600.0
VERSION_EVERY_S = 3600.0
BACKOFF_MAX_S = 3600.0


class Collector:
    def __init__(
        self,
        live: Live,
        *,
        store_path: str | None = None,
        sites: Callable[[], list[SiteConfig]] = lambda: resolve_sites(None),
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        list_active_s: float = LIST_ACTIVE_S,
        list_idle_s: float = LIST_IDLE_S,
        sync_active_s: float = SYNC_ACTIVE_S,
    ) -> None:
        self.live = live
        self.store_path = store_path
        self.sites = sites
        self.now = now
        self.list_active_s, self.list_idle_s = list_active_s, list_idle_s
        self.sync_active_s = sync_active_s
        self._stop = threading.Event()
        self._threads: dict[str, threading.Thread] = {}
        self._sync_locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self._last_sync: dict[str, float] = {}
        self._last_version: dict[str, float] = {}
        self._failures: dict[str, int] = {}

    # Running

    def start(self) -> None:
        try:
            names = [c.site for c in self.sites()]
        except Exception as exc:  # no site yet: the pages say how to add one
            log.warning("collector: %s", exc)
            names = []
        for name in names:
            t = threading.Thread(target=self._run, args=(name,), name=f"collector-{name}")
            t.daemon = True
            self._threads[name] = t
            t.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self, name: str) -> None:
        while not self._stop.is_set():
            wait = self.tick(name)
            self._stop.wait(wait)

    def _site(self, name: str) -> SiteConfig | None:
        return next((c for c in self.sites() if c.site == name), None)

    def tick(self, name: str) -> float:
        """One round for one site; returns the seconds to wait before the next."""
        try:
            site = self._site(name)
            if site is None:
                return self.list_idle_s
            with Store(self.store_path) as store:
                snap = self.live.snapshot(site, store, max_age_s=0)
                active = any(j.state in ACTIVE for j in snap.jobs)
                if snap.error:
                    return self._failed(name)
                t = self.now().timestamp()
                due = t - self._last_sync.get(name, 0.0) >= self.sync_active_s
                # a job ended since the last good sync (perhaps while this machine was off)
                last_ok = (store.get_setting(state_key(name), {}) or {}).get("last_ok")
                ended = any(
                    j.ended_at and (last_ok is None or j.ended_at.isoformat() > last_ok)
                    for j in snap.jobs
                )
                if (active and due) or (ended and due):
                    result = self._sync(site, store)
                    if not result.ok and result.via != "none":
                        return self._failed(name)
                view = SiteView.with_jobs(site, store, self.live.adapter, snap.jobs, self.now)
                if active:
                    view.update_verdicts()
                self._drift(site, store, t)
                self._queued(site, store)
                alerts.update(view)
                self._space(site, store)
            self._failures[name] = 0
            return self.list_active_s if active else self.list_idle_s
        except Exception as exc:  # the loop must never die
            log.warning("collector %s: %s", name, exc)
            return self._failed(name)

    def _drift(self, site: SiteConfig, store: Store, t: float) -> None:
        """Keep what the adapter met that its dialect doesn't know; read the version hourly."""
        adapter = self.live.adapter(site)
        if t - self._last_version.get(site.site, 0.0) >= VERSION_EVERY_S:
            self._last_version[site.site] = t
            try:
                adapter.version()
            except Exception as exc:  # reading the version is a check, not a reason to stop
                log.info("collector %s: version not read: %s", site.site, exc)
        drift = getattr(adapter, "drift", None)
        if drift is not None:
            adapt.note(store, site.site, drift.take(), self.now())

    def _queued(self, site: SiteConfig, store: Store) -> None:
        if not any(r["state"] == "queued" for r in store.transfers(site=site.site)):
            return
        ctx = Context(site, store, self.live.adapter, AgentInfo(None), source="collector")
        for out in move_actions.run_queued(ctx):
            log.info("collector %s: %s", site.site, out.summary)

    def _space(self, site: SiteConfig, store: Store) -> None:
        """Room on the storage, by folder, measured once a day (a free CPU job), so the data
        view and a transfer plan know it. Only where CPU-only jobs are free."""
        if not site.scheduler.free_cpu_jobs or not site.storage.workdir:
            return
        measured = store.get_setting(SPACE_KEY.format(site=site.site)) or {}
        last = measured.get("measured_at")
        if last and (self.now() - datetime.fromisoformat(last.replace("Z", "+00:00"))).days < 1:
            return
        ctx = Context(site, store, self.live.adapter, AgentInfo(None), source="collector")
        try:
            move_actions.space(ctx, refresh=True)
        except ActionRefused as exc:
            log.info("collector %s: space not measured: %s", site.site, exc)

    def _failed(self, name: str) -> float:
        n = self._failures.get(name, 0) + 1
        self._failures[name] = n
        return float(min(self.list_active_s * 2**n, BACKOFF_MAX_S))

    # Syncing

    def _lock(self, name: str) -> threading.Lock:
        with self._guard:
            return self._sync_locks.setdefault(name, threading.Lock())

    def _sync(self, site: SiteConfig, store: Store) -> SyncResult:
        with self._lock(site.site):
            try:
                adapter = self.live.adapter(site)
            except Exception:
                adapter = None
            result = sync_events(site, store, adapter)
            # more to read: go again at the next tick rather than in 10 minutes
            self._last_sync[site.site] = 0.0 if result.more else self.now().timestamp()
            return result

    def sync_now(self, site: SiteConfig, store: Store) -> SyncResult:
        """Sync one site now, waiting for a sync already under way rather than starting two."""
        return self._sync(site, store)
