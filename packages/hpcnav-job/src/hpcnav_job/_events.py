"""Write hpcnav.event/1 events as JSON Lines, with the standard library only.

This is a small, separate writer from the one in ``hpcnav`` because this package must install in
any image with no dependencies. The repository's contract tests check that what it writes is
valid against ``schema/events/v1``.
"""

import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

SCHEMA = "hpcnav.event/1"
MAX_PAYLOAD_BYTES = 8192


def uuid7(unix_ms: Optional[int] = None) -> str:
    ms = time.time_ns() // 1_000_000 if unix_ms is None else unix_ms
    raw = bytearray(ms.to_bytes(6, "big") + os.urandom(10))
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    h = raw.hex()
    return "{}-{}-{}-{}-{}".format(h[:8], h[8:12], h[12:16], h[16:20], h[20:])


def utc_now() -> str:
    return format_time(time.time())


def format_time(epoch_s: float) -> str:
    dt = datetime.fromtimestamp(epoch_s, tz=timezone.utc)
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_event(
    kind: str,
    payload: Dict[str, Any],
    *,
    site: str,
    source: str,
    subject: Optional[Dict[str, Any]] = None,
    project: Optional[str] = None,
    user: Optional[str] = None,
    severity: str = "info",
    when: Optional[float] = None,
) -> Dict[str, Any]:
    event: Dict[str, Any] = {
        "schema": SCHEMA,
        "id": uuid7(None if when is None else int(when * 1000)),
        "time": utc_now() if when is None else format_time(when),
        "site": site,
        "source": source,
        "kind": kind,
        "severity": severity,
        "payload": payload,
    }
    if project:
        event["project"] = project
    if user:
        event["user"] = user
    if subject:
        event["subject"] = {k: v for k, v in subject.items() if v is not None}
    return event


class JsonlWriter:
    """Appends one event per line: one ``write`` and ``flush`` per line, in append mode, so
    several processes writing to one file never interleave inside a line.

    Never raises into the caller: the first failure prints one warning, later ones are silent.
    """

    def __init__(self, path: Optional[str]) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._warned = False

    def write(self, event: Dict[str, Any]) -> bool:
        if not self.path:
            return False
        try:
            if (
                len(json.dumps(event["payload"], separators=(",", ":")).encode())
                > MAX_PAYLOAD_BYTES
            ):
                raise ValueError("payload over {} bytes".format(MAX_PAYLOAD_BYTES))
            line = json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n"
            with self._lock:
                os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line)
                    fh.flush()
            return True
        except Exception as exc:  # reporting must never break the job
            if not self._warned:
                self._warned = True
                sys.stderr.write(
                    "[hpcnav-job] cannot write events to {}: {}; carrying on\n".format(
                        self.path, exc
                    )
                )
            return False
