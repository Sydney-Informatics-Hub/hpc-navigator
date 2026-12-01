"""The collector (§5): brings what jobs write on shared storage (progress, checkpoints, GPU
samples, guards, run records) into the store on this machine.

Two ways, chosen per site:

- **Local folder.** Where the events folder is readable here (a workspace with the PVC mounted,
  a login node, a test), its JSONL files are read directly.
- **A throwaway job.** Otherwise (a laptop), a free CPU-only check job runs ``pod_sync.py`` on
  the cluster, which prints the new complete lines of each event file since the offsets it is
  given. Offsets are only a saving: event ids make a re-read harmless. Where the scheduler
  allows it, the adapter submits the job to be removed soon after it completes; HPC Navigator
  never deletes a workload itself.

The job only reads ``*.jsonl`` under the site's ``storage.events_dir``, and the files progress
readers need from recent jobs' folders (WP2.8, ``hpcnav.progress``); it writes nothing there.
"""

from __future__ import annotations

import base64
import json
import re
import shlex
import time
import zlib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from hpcnav.adapters.base import AdapterError, NotSupported, SchedulerAdapter
from hpcnav.connect import ConnectError
from hpcnav.site.config import SiteConfig
from hpcnav.store import Store

POD_SCRIPT = Path(__file__).with_name("pod_sync.py")
MARK = "@@hpcnav-sync "
KEY_PREFIX = "pvc:"
"""Offsets of files read through a job are stored under this prefix plus the relative path."""
LIMIT_BYTES = 2_000_000
"""At most this much event text per job; the rest comes with the next one."""
ARGS_MAX = 4000
"""Characters of encoded offsets that fit in a check job's command with the script."""
CUTOFF_MARGIN_S = 900
"""Files unchanged since this long before the last sync started are skipped."""
TIMEOUT_S = 600.0


@dataclass
class SyncResult:
    site: str
    via: Literal["local", "job", "none"]
    ok: bool
    files: int = 0
    added: int = 0
    duplicates: int = 0
    bad_lines: int = 0
    progress: int = 0
    """Progress events stored from the files tools write (progress readers)."""
    more: bool = False
    missing: bool = False
    """The events folder doesn't exist yet: no job has written events there."""
    job: str | None = None
    duration_s: float = 0.0
    error: str | None = None
    fix: str | None = None
    time: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def state_key(site: str) -> str:
    return f"sync.{site}"


def last_sync(store: Store, site: str) -> dict[str, Any] | None:
    """The latest sync's result, as stored (None before the first)."""
    data = store.get_setting(state_key(site))
    return data.get("last") if isinstance(data, dict) else None


def events_folder(site: SiteConfig) -> str:
    """The events folder with the site's own variables filled in (``$WORKDIR``, ``$MOUNT``)."""
    env = site.storage.env()

    def fill(m: re.Match[str]) -> str:
        return env.get(m.group(1) or m.group(2), m.group(0))

    return re.sub(r"\$\{(\w+)\}|\$(\w+)", fill, site.storage.events_dir)


Mode = Literal["local", "job", "none"]


def how(site: SiteConfig, adapter: SchedulerAdapter | None) -> tuple[Mode, str | None]:
    """("local" | "job" | "none", why not when "none")."""
    folder = events_folder(site)
    if "$" not in folder and Path(folder).expanduser().is_dir():
        return "local", None
    if adapter is None or not adapter.capabilities.can_run_checks:
        return "none", f"{site.display_name} can't run a check job to read the event files"
    if not site.scheduler.free_cpu_jobs:
        return "none", "the site config doesn't say CPU-only check jobs are free"
    if "$" in folder:
        var = re.search(r"\$\{?(\w+)", folder)
        return "none", (
            f"storage.events_dir uses ${var.group(1) if var else '?'}: set storage.workdir "
            "(and storage.claim and storage.mount) in your site config"
        )
    return "job", None


def sync_events(
    site: SiteConfig,
    store: Store,
    adapter: SchedulerAdapter | None,
    *,
    via: Literal["auto", "local", "job"] = "auto",
    timeout: float = TIMEOUT_S,
) -> SyncResult:
    """Bring new in-job events into the store, and record the result for the status views."""
    t0 = time.monotonic()
    mode: Mode
    mode, why = how(site, adapter) if via == "auto" else (via, None)
    try:
        if mode == "local":
            result = _local(site, store)
        elif mode == "job":
            assert adapter is not None
            result = _job(site, store, adapter, timeout)
        else:
            result = SyncResult(site.site, "none", ok=False, error=why)
    except ConnectError as exc:
        result = SyncResult(site.site, "job", ok=False, error=str(exc), fix=exc.fix)
    except (AdapterError, NotSupported) as exc:
        result = SyncResult(site.site, mode, ok=False, error=str(exc))
    result.duration_s = round(time.monotonic() - t0, 1)
    state = store.get_setting(state_key(site.site), {}) or {}
    state["last"] = result.to_dict()
    if result.ok:
        state["last_ok"] = result.time
    store.set_setting(state_key(site.site), state)
    return result


def _local(site: SiteConfig, store: Store) -> SyncResult:
    from hpcnav import progress

    folder = Path(events_folder(site)).expanduser()
    result = SyncResult(site.site, "local", ok=True)
    for r in store.ingest_dir(folder, site=site.site):
        result.files += 1
        result.added += r.added
        result.duplicates += r.duplicates
        result.bad_lines += r.bad_lines
    result.progress = progress.sync_local(site, store, datetime.now(UTC))
    return result


def job_script(site: SiteConfig, store: Store, tools: list[dict[str, Any]] | None = None) -> str:
    """The bash script the check job runs: the site's variables, then ``pod_sync.py``."""
    state = store.get_setting(state_key(site.site), {}) or {}
    offsets = {
        key[len(KEY_PREFIX) :]: read_to for key, read_to, _ in store.offsets(site.site, KEY_PREFIX)
    }
    code = base64.b64encode(zlib.compress(POD_SCRIPT.read_bytes(), 9)).decode()
    args = _args(site.storage.events_dir, float(state.get("cutoff") or 0), offsets, tools or [])
    lines = ["set -u"]
    lines += [f"export {k}={shlex.quote(v)}" for k, v in site.storage.env().items()]
    lines += [
        'command -v python3 >/dev/null || { echo "python3 is not in the check image"; exit 3; }',
        "python3 -I -c 'import base64,zlib;exec(zlib.decompress(base64.b64decode("
        f'"{code}")))\' {shlex.quote(args)}',
    ]
    return "\n".join(lines) + "\n"


def _args(folder: str, cutoff: float, offsets: dict[str, int], tools: list[dict[str, Any]]) -> str:
    """Encoded arguments for ``pod_sync.py``. Offsets that don't fit are left out: those
    files are read again from the start, which ids make harmless. Then tool files, likewise."""
    keep = list(offsets.items())  # most recently advanced first
    while True:
        doc = {
            "dir": folder,
            "cutoff": cutoff,
            "offsets": dict(keep),
            "limit": LIMIT_BYTES,
            "tools": tools,
        }
        text = base64.b64encode(zlib.compress(json.dumps(doc).encode(), 9)).decode()
        if len(text) <= ARGS_MAX or not (keep or tools):
            return text
        if keep:
            keep = keep[: len(keep) // 2]
        else:
            tools = tools[: len(tools) // 2]


def _job(site: SiteConfig, store: Store, adapter: SchedulerAdapter, timeout: float) -> SyncResult:
    from hpcnav import progress

    targets = {t.key: t for t in progress.targets(site, store, datetime.now(UTC))}
    script = job_script(site, store, [t.wire() for t in targets.values()])
    out = adapter.run_throwaway_check(script, timeout, purpose="sync")
    result = SyncResult(site.site, "job", ok=False, job=out.name)
    if out.timed_out:
        result.error = out.output
        result.fix = (
            f"it is left in place: look at {out.name} in your cluster's web page or command "
            "line, and delete it there if it never started (your step)"
        )
        return result
    parsed = parse_output(out.output)
    if parsed.get("start") is None:
        result.error = (
            f"the check job ended without reading anything (exit {out.exit_code}): "
            + (out.output.strip().splitlines() or ["no output"])[-1][:200]
        )
        return result
    for f in parsed["files"]:
        data, start = f["data"], int(f["from"])
        if len(data) != int(f["to"]) - start:  # cut short: keep only the complete lines
            data = data[: data.rfind(b"\n") + 1]
        r = store.ingest_lines(
            site.site,
            KEY_PREFIX + f["path"],
            data,
            read_to=start + len(data),
            size=int(f["size"]),
        )
        result.files += 1
        result.added += r.added
        result.duplicates += r.duplicates
        result.bad_lines += r.bad_lines
    for t in parsed["tools"]:
        target = targets.get(str(t.get("key")))
        try:
            text = zlib.decompress(base64.b64decode(t["data"])).decode("utf-8", "replace")
        except (KeyError, ValueError, zlib.error):
            continue
        if target is not None:
            result.progress += progress.record(site, store, target, text)
    end = parsed.get("end") or {}
    result.more = bool(end.get("more"))
    result.missing = bool(end.get("missing"))
    result.ok = parsed.get("end") is not None
    if not result.ok:
        result.error = "the check job's output was cut short; the next sync continues"
    else:
        state = store.get_setting(state_key(site.site), {}) or {}
        state["cutoff"] = float(parsed["start"].get("now") or 0) - CUTOFF_MARGIN_S
        store.set_setting(state_key(site.site), state)
    return result


def parse_output(text: str) -> dict[str, Any]:
    """Split ``pod_sync.py``'s output into its start, file blocks and end. A block whose
    header arrived without its end (cut off) is kept: only complete lines are in it."""
    out: dict[str, Any] = {"start": None, "files": [], "tools": [], "end": None}
    current: dict[str, Any] | None = None
    chunks: list[str] = []

    def close() -> None:
        if current is not None:
            current["data"] = "".join(chunks).encode()
            out["files"].append(current)

    for line in text.splitlines(keepends=True):
        if line.startswith(MARK):
            kind, _, rest = line[len(MARK) :].strip().partition(" ")
            try:
                data = json.loads(rest)
            except json.JSONDecodeError:
                continue
            close()
            current, chunks = None, []
            if kind == "file":
                current = data
            elif kind == "tool":
                out["tools"].append(data)
            elif kind in ("start", "end"):
                out[kind] = data
        elif current is not None:
            chunks.append(line)  # a cut-off last line has no newline and is dropped later
    close()
    return out


__all__ = [
    "SyncResult",
    "events_folder",
    "how",
    "job_script",
    "last_sync",
    "parse_output",
    "sync_events",
]
