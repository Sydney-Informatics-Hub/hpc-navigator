"""Self-adaptation (WP2.7, part 1): keep up with a cluster that changed, with one approval.

HPC Navigator stays free of AI. It notices (``note``: what adapters met that their dialect
doesn't know, kept in the store for one "the cluster changed" alert), records (``record_into``:
the adapter's read-only commands, names removed), tests and applies; the researcher's agent
drafts the new dialect, a data file, in a work folder:

    ~/.hpcnav/adapt/<site>/<version>/
        recordings/       what the cluster answered, in the adapter's replay layout
        candidate.yaml    the dialect the agent edits (started as a copy of the nearest one)
        differences.json  what the nearest dialect didn't understand in the recordings
        TASK.md           what to do, for the agent
        test.json         the latest ``hpcnav adapt test``

A data addition (part 2: a known error, a fact, a template, a GPU preset, transfer settings or
a job setting, ``hpcnav.adapt.additions``) has a work folder named after it, holding
``addition.yaml`` instead of recordings and a candidate.

An approved dialect is copied to ``~/.hpcnav/overrides/<site>/dialects/``, which adapters load
before their bundled dialects (``hpcnav.dialects``); ``applied.json`` beside it says
what was applied, when and on which request. Undo moves it to ``undone/``: nothing is deleted.
The protected safety core can't be changed this way (``hpcnav.adapt.protect``).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from packaging.version import InvalidVersion, Version

from hpcnav.adapt.scrub import Scrubber, ScrubRefused, leaks
from hpcnav.adapters.base import Recording
from hpcnav.dialects import Dialect, override_dir
from hpcnav.events import format_time
from hpcnav.resources import home
from hpcnav.store import Store

DRIFT_KEY = "adapt.drift.{site}"
KEEP = timedelta(days=2)
"""A field, state or error not met again for this long is dropped from the drift record."""
ASK = "ask your agent to adapt HPC Navigator: hpcnav adapt start"


# Noticing


def note(
    store: Store, site: str, observed: dict[str, Any], now: datetime | None = None
) -> dict[str, Any]:
    """Merge what an adapter met (``DriftLog.take()``) into the site's drift record."""
    now = now or datetime.now(UTC)
    t = format_time(now)
    d = store.get_setting(DRIFT_KEY.format(site=site)) or {}
    version = observed.get("version")
    if version:
        old = d.get("version") or {}
        same = old.get("detected") == version["detected"]
        d["version"] = {**version, "first_seen": old["first_seen"] if same else t, "last_seen": t}
    elif observed.get("version_checked"):
        d.pop("version", None)
    for kind in ("fields", "states", "errors"):
        items = d.get(kind) or {}
        found = observed.get(kind) or {}
        for key in found:
            item = items.get(key) or {"first_seen": t}
            item["last_seen"] = t
            if kind == "fields":
                item["instead"] = found[key]
            items[key] = item
        cutoff = format_time(now - KEEP)
        d[kind] = {k: v for k, v in items.items() if v["last_seen"] >= cutoff}
    d = {k: v for k, v in d.items() if v}
    store.set_setting(DRIFT_KEY.format(site=site), d)
    return d


def current(store: Store, site: str) -> dict[str, Any]:
    """The site's drift record: empty when nothing unknown was met lately."""
    return store.get_setting(DRIFT_KEY.format(site=site)) or {}


def clear(store: Store, site: str) -> None:
    store.set_setting(DRIFT_KEY.format(site=site), {})


def drift_words(d: dict[str, Any]) -> list[str]:
    """What changed, one plain sentence per kind."""
    out = []
    v = d.get("version")
    if v:
        out.append(
            f"the scheduler is now version {v['detected']}, which has no dialect yet: reading "
            f"goes on with the {v['nearest']} dialect, and submitting and stopping are off"
        )
    if d.get("fields"):
        names = sorted(d["fields"])
        out.append(
            f"{_count(len(names), 'field')} not found in the scheduler's output "
            f"({', '.join(names)})"
        )
    if d.get("states"):
        states = ", ".join(sorted(d["states"]))
        out.append(f"{_count(len(d['states']), 'state')} it doesn't know ({states})")
    if d.get("errors"):
        out.append(
            f"{_count(len(d['errors']), 'error')} no known pattern explains "
            f"(first: {next(iter(d['errors']))[:120]})"
        )
    return out


def drift_title(d: dict[str, Any], display_name: str) -> str:
    words = drift_words(d)
    return f"{display_name} changed: " + "; ".join(words) if words else ""


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# Work folders


def adapt_dir(site: str) -> Path:
    return home() / "adapt" / site


def work_dir(site: str, name: str) -> Path:
    return adapt_dir(site) / name


def dialect_name(version: str) -> str:
    """``2.26.3`` -> ``2.26``: dialects cover a minor version."""
    try:
        v = Version(version)
    except InvalidVersion as exc:
        raise ValueError(f"cannot read the version {version!r}") from exc
    return f"{v.major}.{v.minor}"


def versions_for(name: str) -> str:
    v = Version(name)
    return f">={v.major}.{v.minor},<{v.major}.{v.minor + 1}"


def is_work(folder: Path) -> bool:
    return (folder / "recordings").is_dir() or (folder / "addition.yaml").is_file()


def work_file(folder: Path) -> Path:
    """What the agent edits and the test checks: ``addition.yaml`` or ``candidate.yaml``."""
    addition = folder / "addition.yaml"
    return addition if addition.is_file() else folder / "candidate.yaml"


def latest_work(site: str) -> Path | None:
    folders = [p for p in adapt_dir(site).glob("*") if is_work(p)]
    return max(folders, key=lambda p: work_file(p).stat().st_mtime) if folders else None


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record_into(rec: Recording, folder: Path, meta: dict[str, Any]) -> dict[str, Any]:
    """Write a recording with names removed. The previous one is kept as ``<folder>.previous``.
    Refused, with nothing written, if anything identifying is left."""
    scrub = Scrubber(rec.names, me=rec.me)
    files = {scrub.path(rel): scrub.file(rel, text) for rel, text in sorted(rec.files.items())}
    for rel, text in files.items():
        found = leaks(text) + leaks(rel)
        if found:
            raise ScrubRefused(f"{rel} would still hold {', '.join(found)}; nothing was recorded")
    meta = {
        **meta,
        "projects": [scrub.mapping.get(p, p) for p in rec.projects],
        "notes": [scrub.text(n) for n in rec.notes],
        "files": sorted(files),
    }
    if folder.exists():
        previous = folder.with_name(folder.name + ".previous")
        if previous.exists():
            shutil.rmtree(previous)  # HPC Navigator's own copy, never research data
        folder.rename(previous)
    for rel, text in files.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (folder / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def draft_candidate(source: Dialect, name: str, today: str, version: str | None = None) -> str:
    """The dialect file the agent starts from: the nearest dialect's text, comments and all,
    renamed for the new version. A ``name`` that isn't a version (``--name check-dec``) takes
    its version range from the detected ``version``, or keeps the source dialect's."""
    text = source.path.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^name:.*$", f'name: "{name}"', text, count=1)
    for v in (name, version):
        try:
            versions = versions_for(v) if v else None
        except InvalidVersion:
            continue
        if versions:
            text = re.sub(r"(?m)^versions:.*$", f'versions: "{versions}"', text, count=1)
            break
    header = (
        f"# Candidate dialect for version {name}, drafted from the {source.name} dialect by "
        f"hpcnav adapt start ({today}).\n# Edit what changed (data only), then: hpcnav adapt "
        "test. The comments below are the original dialect's.\n"
    )
    return header + text


def differences(old: Dialect, new: Dialect) -> list[str]:
    """How ``new`` differs from ``old``, one line each, for the summary the researcher sees."""
    out = []
    if str(old.versions) != str(new.versions):
        out.append(f"versions {old.versions} -> {new.versions}")
    for label, a, b in (
        ("command", old.commands, new.commands),
        ("field", old.fields, new.fields),
        ("state", old.states, new.states),
        ("waiting reason", old.waiting_reasons, new.waiting_reasons),
        ("note", old.state_notes, new.state_notes),
        ("error pattern", old.errors, new.errors),
        ("capability", old.capabilities, new.capabilities),
    ):
        for key in sorted(set(a) | set(b)):
            before, after = a.get(key), b.get(key)
            if before == after:
                continue
            if before is None:
                out.append(f"{label} {key} added: {_short(after)}")
            elif after is None:
                out.append(f"{label} {key} removed")
            else:
                out.append(f"{label} {key}: {_short(before)} -> {_short(after)}")
    return out


def _short(value: Any) -> str:
    text = " ".join(value) if isinstance(value, list) else str(getattr(value, "value", value))
    return text if len(text) <= 80 else text[:77] + "..."


# Overrides


def _applied_file(site: str) -> Path:
    return override_dir(site).parent / "applied.json"


def _override_file(site: str, name: str, kind: str) -> Path:
    folder = override_dir(site) if kind == "dialect" else override_dir(site).parent / "additions"
    return folder / f"{name}.yaml"


def applied(site: str) -> list[dict[str, Any]]:
    """The local dialects and data additions in use for a site, oldest first."""
    path = _applied_file(site)
    rows: list[dict[str, Any]] = json.loads(path.read_text()) if path.is_file() else []
    rows = [{"kind": "dialect", **r} for r in rows]
    return [r for r in rows if _override_file(site, r["name"], r["kind"]).is_file()]


def install(
    site: str, name: str, text: str, entry: dict[str, Any], *, kind: str = "dialect"
) -> Path:
    target = _override_file(site, name, kind)
    folder = target.parent
    folder.mkdir(parents=True, exist_ok=True)
    if target.exists():
        _put_away(site, target)
    target.write_text(text, encoding="utf-8")
    rows = [r for r in applied(site) if r["name"] != name] + [{**entry, "name": name, "kind": kind}]
    _applied_file(site).write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    return target


def undo(site: str, name: str | None = None) -> dict[str, Any]:
    """Stop using a local dialect or data addition (the newest if no name is given): back to
    what was released."""
    rows = applied(site)
    if not rows:
        raise LookupError(f"nothing is adapted locally for {site}")
    row = next((r for r in rows if r["name"] == name), None) if name else rows[-1]
    if row is None:
        raise LookupError(
            f"nothing local named {name} for {site} (there is: "
            f"{', '.join(r['name'] for r in rows)})"
        )
    _put_away(site, _override_file(site, row["name"], row["kind"]))
    rest = [r for r in rows if r["name"] != row["name"]]
    _applied_file(site).write_text(json.dumps(rest, indent=2) + "\n", encoding="utf-8")
    return row


def _put_away(site: str, path: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    folder = override_dir(site).parent / "undone"
    folder.mkdir(parents=True, exist_ok=True)
    return path.rename(folder / f"{stamp}-{path.name}")


def signature(site: str) -> tuple[tuple[str, int], ...]:
    """Changes when a local dialect or addition is applied or undone, so a running dashboard
    reloads its adapter."""
    files = [
        *override_dir(site).glob("*.yaml"),
        *(override_dir(site).parent / "additions").glob("*.yaml"),
    ]
    plugins = home() / "plugins.yaml"  # enabled local plugins may add job settings
    files += [plugins] if plugins.is_file() else []
    return tuple(sorted((f"{p.parent.name}/{p.name}", p.stat().st_mtime_ns) for p in files))


def overview(site: str) -> dict[str, Any]:
    """What is adapted locally, and the adaptations under way, for ``hpcnav adapt list``."""
    work = []
    for folder in sorted(adapt_dir(site).glob("*")):
        if not is_work(folder):
            continue
        test = _json(folder / "test.json")
        candidate = work_file(folder)
        if test and candidate.is_file() and test.get("sha256") != sha256(candidate):
            stage = "changed since tested"
        elif test:
            stage = "tested: passed" if test.get("passed") else "tested: failed"
        else:
            stage = "recorded" if candidate.name == "candidate.yaml" else "drafted"
        kind = "dialect" if candidate.name == "candidate.yaml" else _kind(candidate)
        work.append({"name": folder.name, "kind": kind, "folder": str(folder), "stage": stage})
    return {"site": site, "applied": applied(site), "work": work}


def _kind(path: Path) -> str:
    from hpcnav.yamlio import YAMLError, load_yaml

    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except YAMLError:
        return "addition"
    return str(data.get("kind") or "addition") if isinstance(data, dict) else "addition"


def _json(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text()) if path.is_file() else None


__all__ = [
    "ASK",
    "applied",
    "current",
    "dialect_name",
    "differences",
    "draft_candidate",
    "drift_title",
    "drift_words",
    "install",
    "note",
    "overview",
    "record_into",
    "signature",
    "undo",
    "work_dir",
]
