"""The local store: SQLite in WAL mode, on local disk.

``events`` is append-only and idempotent on event id. ``workloads`` is a projection of the
events, so ``rebuild()`` can always recompute it, and ``rebuild_from_jsonl()`` can recreate the
whole store from the JSONL files written inside jobs.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

from hpcnav.events import Event, EventError, format_time, parse
from hpcnav.resources import home


def default_path() -> Path:
    return home() / "hpcnav.db"


def _now() -> str:
    return format_time(datetime.now(UTC))


def _migrations() -> list[tuple[int, str]]:
    folder = resources.files("hpcnav.store.migrations")
    out = []
    for item in folder.iterdir():
        name = item.name
        if name.endswith(".sql") and name[:4].isdigit():
            out.append((int(name[:4]), item.read_text(encoding="utf-8")))
    return sorted(out)


@dataclass
class IngestResult:
    path: str
    added: int = 0
    duplicates: int = 0
    bad_lines: int = 0
    read_to: int = 0


# Which workloads column each event kind updates (the latest event wins)
_LATEST = {
    "job.waiting": "waiting",
    "progress": "progress",
    "checkpoint.saved": "checkpoint",
    "job.metrics": "metrics",
    "job.verdict": "verdict",
    "job.exit": "exit",
    "job.guard": "guard",
    "job.record": "record",
}


class Store:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_path()
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _migrate(self) -> None:
        current = self.db.execute("PRAGMA user_version").fetchone()[0]
        for version, sql in _migrations():
            if version > current:
                # executescript commits any open transaction itself, so the script carries its own
                self.db.executescript(
                    f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version={version};\nCOMMIT;"
                )

    def _tx(self) -> _Tx:
        return _Tx(self.db)

    @property
    def schema_version(self) -> int:
        return int(self.db.execute("PRAGMA user_version").fetchone()[0])

    # Events

    def add(self, event: Event | Mapping[str, Any]) -> bool:
        """Store one event; False if an event with that id is already there."""
        with self._tx():
            return self._add(event)

    def add_many(self, events: Iterable[Event | Mapping[str, Any]]) -> int:
        with self._tx():
            return sum(self._add(e) for e in events)

    def _add(self, event: Event | Mapping[str, Any]) -> bool:
        ev = event if isinstance(event, Event) else parse(event)
        body = ev.to_dict()
        subject = ev.subject
        cur = self.db.execute(
            """INSERT OR IGNORE INTO events (id, time, site, project, user, source, kind,
               subject_type, subject_id, subject_name, severity, body, ingested_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                ev.id,
                body["time"],
                ev.site,
                ev.project,
                ev.user,
                ev.source,
                ev.kind,
                subject.type if subject else None,
                subject.id if subject else None,
                subject.name if subject else None,
                ev.severity,
                json.dumps(body, separators=(",", ":"), ensure_ascii=False),
                _now(),
            ),
        )
        if cur.rowcount == 0:
            return False
        self._project(ev, body["time"])
        return True

    def events(
        self,
        *,
        site: str | None = None,
        kind: str | None = None,
        since: datetime | None = None,
        subject_id: str | None = None,
        subject_name: str | None = None,
        limit: int | None = None,
        kinds: Sequence[str] | None = None,
    ) -> list[Event]:
        """Events in time order, oldest first (``kinds``: any of these)."""
        where, args = [], []
        if site:
            where.append("site = ?")
            args.append(site)
        if kind:
            where.append("kind = ?")
            args.append(kind)
        if kinds:
            where.append(f"kind IN ({', '.join('?' * len(kinds))})")
            args += list(kinds)
        if since:
            where.append("time >= ?")
            args.append(format_time(since))
        if subject_id:
            where.append("subject_id = ?")
            args.append(subject_id)
        if subject_name:
            where.append("(subject_name = ? OR (subject_name IS NULL AND subject_id = ?))")
            args += [subject_name, subject_name]
        sql = "SELECT body FROM events"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY time, seq"  # ties in the order they were stored
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [Event.model_validate_json(r["body"]) for r in self.db.execute(sql, args)]

    def last_seq(self) -> int:
        """The sequence number of the newest stored event (0 if none)."""
        return int(self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0])

    def events_after(self, seq: int, *, limit: int = 500) -> list[tuple[int, Event]]:
        """Events stored after sequence number ``seq``, in the order they were stored."""
        rows = self.db.execute(
            "SELECT seq, body FROM events WHERE seq > ? ORDER BY seq LIMIT ?", (seq, int(limit))
        )
        return [(int(r["seq"]), Event.model_validate_json(r["body"])) for r in rows]

    def count_events(self) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0])

    # Projection: events -> workloads

    def _project(self, ev: Event, time: str) -> None:
        s = ev.subject
        if s is None or s.type != "workload" or not (s.id or s.name):
            return
        job_id = s.id or s.name
        self.db.execute(
            """INSERT INTO workloads (site, job_id, name, project, user, first_seen, last_event)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (site, job_id) DO UPDATE SET
                 name = COALESCE(excluded.name, name),
                 project = COALESCE(excluded.project, project),
                 user = COALESCE(excluded.user, user),
                 first_seen = MIN(first_seen, excluded.first_seen),
                 last_event = MAX(last_event, excluded.last_event)""",
            (ev.site, job_id, s.name, ev.project, ev.user, time, time),
        )
        key = (ev.site, job_id)
        p = ev.payload
        if ev.kind == "job.state":
            self.db.execute(
                """UPDATE workloads SET state = ?, state_time = ?, plain = ?, raw_state = ?,
                   node = COALESCE(?, node)
                   WHERE site = ? AND job_id = ? AND (state_time IS NULL OR state_time <= ?)""",
                (p.get("to"), time, p.get("plain"), p.get("raw_phase"), p.get("node"), *key, time),
            )
        elif ev.kind == "job.restart":
            self.db.execute(
                "UPDATE workloads SET restarts = MAX(restarts, ?) WHERE site = ? AND job_id = ?",
                (int(p.get("count") or 0), *key),
            )
        elif ev.kind in _LATEST:
            col = _LATEST[ev.kind]
            value = json.dumps({**p, "time": time}, separators=(",", ":"), ensure_ascii=False)
            self.db.execute(
                f"""UPDATE workloads SET {col} = ?
                    WHERE site = ? AND job_id = ?
                    AND ({col} IS NULL OR json_extract({col}, '$.time') <= ?)""",
                (value, *key, time),
            )

    def workloads(self, site: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM workloads"
        args: list[Any] = []
        if site:
            sql += " WHERE site = ?"
            args.append(site)
        sql += " ORDER BY last_event DESC"
        out = []
        for row in self.db.execute(sql, args):
            d = dict(row)
            for col in (*_LATEST.values(),):
                if d.get(col):
                    d[col] = json.loads(d[col])
            out.append(d)
        return out

    def rebuild(self) -> int:
        """Recompute ``workloads`` by replaying every stored event. Returns events replayed."""
        n = 0
        with self._tx():
            self.db.execute("DELETE FROM workloads")
            for row in self.db.execute(
                "SELECT body, time FROM events ORDER BY time, id"
            ).fetchall():
                self._project(Event.model_validate_json(row["body"]), row["time"])
                n += 1
        return n

    # JSONL ingest

    def ingest_jsonl(self, path: Path | str, *, site: str) -> IngestResult:
        """Read new complete lines of one JSONL file since the last call.

        A partly written last line is left for next time. A file that got shorter than the
        saved offset (rotated or merged) is read again from the start; ids make that safe.
        """
        path = Path(path)
        start = self.read_to(site, str(path))
        size = path.stat().st_size
        if size < start:
            start = 0
        with path.open("rb") as fh:
            fh.seek(start)
            data = fh.read()
        end = data.rfind(b"\n") + 1  # only complete lines
        return self.ingest_lines(site, str(path), data[:end], read_to=start + end, size=size)

    def read_to(self, site: str, key: str) -> int:
        row = self.db.execute(
            "SELECT read_to FROM ingest_offsets WHERE site = ? AND path = ?", (site, key)
        ).fetchone()
        return int(row["read_to"]) if row else 0

    def offsets(self, site: str, prefix: str = "") -> list[tuple[str, int, str]]:
        """(key, read_to, updated_at) of a site's files, most recently advanced first."""
        rows = self.db.execute(
            """SELECT path, read_to, updated_at FROM ingest_offsets
               WHERE site = ? AND substr(path, 1, ?) = ? ORDER BY updated_at DESC""",
            (site, len(prefix), prefix),
        )
        return [(r["path"], int(r["read_to"]), r["updated_at"]) for r in rows]

    def ingest_lines(
        self, site: str, key: str, data: bytes, *, read_to: int, size: int
    ) -> IngestResult:
        """Store the events in ``data`` (complete JSONL lines) and record that the file named
        ``key`` has been read up to ``read_to``. In-job events that call their site ``local``
        (no ``HPCNAV_SITE`` in the job) belong to the site whose storage they were read from."""
        result = IngestResult(key)
        with self._tx():
            for raw in data.splitlines():
                if not raw.strip():
                    continue
                try:
                    ev = parse(raw.decode("utf-8"))
                    if ev.site == "local" and site != "local":
                        ev = ev.model_copy(update={"site": site})
                    added = self._add(ev)
                except (EventError, UnicodeDecodeError, ValueError):
                    result.bad_lines += 1
                    continue
                if added:
                    result.added += 1
                else:
                    result.duplicates += 1
            result.read_to = read_to
            self.db.execute(
                """INSERT INTO ingest_offsets (site, path, read_to, size, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (site, path) DO UPDATE SET read_to = excluded.read_to,
                     size = excluded.size, updated_at = excluded.updated_at""",
                (site, key, read_to, size, _now()),
            )
        return result

    def ingest_dir(self, folder: Path | str, *, site: str) -> list[IngestResult]:
        return [self.ingest_jsonl(p, site=site) for p in sorted(Path(folder).rglob("*.jsonl"))]

    # Settings

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        self.db.execute(
            """INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT (key) DO UPDATE SET
                 value = excluded.value, updated_at = excluded.updated_at""",
            (key, json.dumps(value), _now()),
        )

    # Approval requests and submissions (WP2.1). The rules about them live in hpcnav.actions;
    # these only read and write rows.

    def add_approval(self, row: Mapping[str, Any]) -> int:
        cols = (
            "site",
            "created_at",
            "expires_at",
            "state",
            "command",
            "agent",
            "session",
            "reason",
            "spec",
            "gpus",
            "gpu_hours",
            "summary",
        )
        values = [json.dumps(row[c]) if c == "spec" else row.get(c) for c in cols]
        cur = self.db.execute(
            f"INSERT INTO approvals ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            values,
        )
        return int(cur.lastrowid or 0)

    def approval(self, request_id: int) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM approvals WHERE id = ?", (request_id,)).fetchone()
        return _approval(row) if row else None

    def approvals(
        self, *, site: str | None = None, state: str | None = None
    ) -> list[dict[str, Any]]:
        """Newest first."""
        where, args = [], []
        if site:
            where.append("site = ?")
            args.append(site)
        if state:
            where.append("state = ?")
            args.append(state)
        sql = "SELECT * FROM approvals" + (" WHERE " + " AND ".join(where) if where else "")
        return [_approval(r) for r in self.db.execute(sql + " ORDER BY id DESC", args)]

    def decide_approval(
        self,
        request_id: int,
        *,
        state: str,
        by: str | None = None,
        via: str | None = None,
        result: Any = None,
        only_from: str = "requested",
    ) -> bool:
        """Move a request on from ``only_from``; False if it had already moved (another
        approval, a decline or an expiry got there first)."""
        cur = self.db.execute(
            """UPDATE approvals SET state = ?, decided_at = ?, decided_by = ?, via = ?, result = ?
               WHERE id = ? AND state = ?""",
            (
                state,
                _now(),
                by,
                via,
                None if result is None else json.dumps(result, default=str),
                request_id,
                only_from,
            ),
        )
        return cur.rowcount == 1

    def set_approval_result(self, request_id: int, result: Any) -> None:
        self.db.execute(
            "UPDATE approvals SET result = ? WHERE id = ?",
            (json.dumps(result, default=str), request_id),
        )

    def add_submission(self, row: Mapping[str, Any]) -> None:
        cols = (
            "site",
            "job_id",
            "name",
            "created_at",
            "agent",
            "session",
            "reason",
            "request_id",
            "spec",
            "gpus",
            "expected_hours",
        )
        values = [json.dumps(row[c]) if c == "spec" else row.get(c) for c in cols]
        self.db.execute(
            f"INSERT OR REPLACE INTO submissions ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' * len(cols))})",
            values,
        )

    def submission(self, site: str, job: str) -> dict[str, Any] | None:
        """By the scheduler's id or by name, the newest first."""
        row = self.db.execute(
            """SELECT * FROM submissions WHERE site = ? AND (job_id = ? OR name = ?)
               ORDER BY created_at DESC LIMIT 1""",
            (site, job, job),
        ).fetchone()
        return _submission(row) if row else None

    def submissions(
        self, *, site: str | None = None, since: str | None = None
    ) -> list[dict[str, Any]]:
        """Newest first; ``since`` is a time as events write it."""
        where, args = [], []
        if site:
            where.append("site = ?")
            args.append(site)
        if since:
            where.append("created_at >= ?")
            args.append(since)
        sql = "SELECT * FROM submissions" + (" WHERE " + " AND ".join(where) if where else "")
        return [_submission(r) for r in self.db.execute(sql + " ORDER BY created_at DESC", args)]

    def set_extended_hours(self, site: str, job_id: str, hours: float) -> None:
        self.db.execute(
            "UPDATE submissions SET extended_hours = ? WHERE site = ? AND job_id = ?",
            (hours, site, job_id),
        )

    # Alerts (WP2.4); the rules are in hpcnav.alerts

    def add_alert(self, row: Mapping[str, Any]) -> dict[str, Any]:
        cols = ("site", "rule", "subject", "first_seen", "title", "severity", "link", "gpu_hours")
        cur = self.db.execute(
            f"INSERT INTO alerts ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [row[c] for c in cols],
        )
        return dict(
            self.db.execute("SELECT * FROM alerts WHERE id = ?", (cur.lastrowid,)).fetchone()
        )

    def alerts(self, *, site: str | None = None, open_only: bool = False) -> list[dict[str, Any]]:
        where, args = [], []
        if site:
            where.append("site = ?")
            args.append(site)
        if open_only:
            where.append("closed_at IS NULL")
        sql = "SELECT * FROM alerts" + (" WHERE " + " AND ".join(where) if where else "")
        return [dict(r) for r in self.db.execute(sql + " ORDER BY id DESC", args)]

    def refresh_alert(self, alert_id: int, title: str, gpu_hours: float) -> None:
        self.db.execute(
            "UPDATE alerts SET title = ?, gpu_hours = ? WHERE id = ?", (title, gpu_hours, alert_id)
        )

    def mark_alert_opened(self, alert_id: int, at: str) -> None:
        self.db.execute("UPDATE alerts SET opened_at = ? WHERE id = ?", (at, alert_id))

    def close_alert(self, alert_id: int, at: str) -> None:
        self.db.execute(
            "UPDATE alerts SET closed_at = ? WHERE id = ? AND closed_at IS NULL", (at, alert_id)
        )

    # Transfers (WP2.3); the rules are in hpcnav.mover

    def add_transfer(self, row: Mapping[str, Any]) -> int:
        cols = ("site", "created_at", "updated_at", "state", "route", "src", "dst", "agent")
        cur = self.db.execute(
            f"INSERT INTO transfers ({', '.join(cols)}, plan, manifest) "
            f"VALUES ({', '.join('?' * len(cols))}, ?, ?)",
            [*(row[c] for c in cols), json.dumps(row["plan"]), row.get("manifest")],
        )
        return int(cur.lastrowid or 0)

    def transfer(self, transfer_id: int) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM transfers WHERE id = ?", (transfer_id,)).fetchone()
        return _transfer(row) if row else None

    def transfers(self, *, site: str | None = None) -> list[dict[str, Any]]:
        """Newest first."""
        if site:
            rows = self.db.execute(
                "SELECT * FROM transfers WHERE site = ? ORDER BY id DESC", (site,)
            )
        else:
            rows = self.db.execute("SELECT * FROM transfers ORDER BY id DESC")
        return [_transfer(r) for r in rows]

    def update_transfer(self, transfer_id: int, **changes: Any) -> None:
        allowed = {"state", "plan", "manifest", "request_id", "result"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"unknown transfer fields: {', '.join(sorted(unknown))}")
        values = {
            k: json.dumps(v, default=str) if k in ("plan", "result") and v is not None else v
            for k, v in changes.items()
        }
        sets = ", ".join(f"{k} = ?" for k in values)
        self.db.execute(
            f"UPDATE transfers SET {sets}, updated_at = ? WHERE id = ?",
            [*values.values(), _now(), transfer_id],
        )


def _transfer(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    out["plan"] = json.loads(out["plan"])
    out["result"] = json.loads(out["result"]) if out.get("result") else None
    return out


def _approval(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    out["spec"] = json.loads(out["spec"])
    out["result"] = json.loads(out["result"]) if out.get("result") else None
    return out


def _submission(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    out["spec"] = json.loads(out["spec"])
    return out


class _Tx:
    """BEGIN ... COMMIT, or ROLLBACK on error; nests by doing nothing when already inside one."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.outer = False

    def __enter__(self) -> None:
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
            self.outer = True

    def __exit__(self, exc_type: object, *rest: object) -> None:
        if self.outer:
            self.db.execute("ROLLBACK" if exc_type else "COMMIT")


def rebuild_from_jsonl(
    folder: Path | str, db_path: Path | str | None = None
) -> tuple[Path, list[IngestResult]]:
    """Recreate the store from JSONL files. The old store is kept next to it as ``.bak``.

    Each file's site comes from its events; offsets are keyed by the site of the first valid
    line, so a later incremental ingest of the same files continues where this left off.
    """
    target = Path(db_path) if db_path else default_path()
    tmp = target.with_name(target.name + ".rebuild")
    for leftover in (tmp, Path(f"{tmp}-wal"), Path(f"{tmp}-shm")):
        leftover.unlink(missing_ok=True)
    results = []
    with Store(tmp) as store:
        for path in sorted(Path(folder).rglob("*.jsonl")):
            results.append(store.ingest_jsonl(path, site=_first_site(path) or "unknown"))
        store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    if target.exists():
        shutil.copy2(target, target.with_name(target.name + ".bak"))
    for suffix in ("-wal", "-shm"):
        Path(f"{target}{suffix}").unlink(missing_ok=True)
    os.replace(tmp, target)
    return target, results


def _first_site(path: Path) -> str | None:
    for line in _lines(path):
        try:
            site = json.loads(line).get("site")
        except (json.JSONDecodeError, AttributeError):
            continue
        if isinstance(site, str):
            return site
    return None


def _lines(path: Path) -> Iterator[str]:
    with path.open(encoding="utf-8", errors="replace") as fh:
        yield from fh
