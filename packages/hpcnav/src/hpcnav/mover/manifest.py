"""Manifests: what a folder holds (path, size, sha256), and a copy checked against them.

Built where the data is readable, the source's manifest travels with the transfer's record, and
the copy is listed where it landed (here, or by a free CPU job on the cluster) and compared. The
format is the onboarding guide's ``manifest.py`` v1, so manifests from either tool can be read.
The ``digest`` is the guide's too: equal on both sides exactly when everything matched.
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from hpcnav.mover import _builder

_END = re.compile(r"^# end files=(\d+) bytes=(\d+) skipped=(\d+)$")


class ManifestError(ValueError):
    pass


@dataclass
class Manifest:
    files: dict[str, tuple[int, str | None]] = field(default_factory=dict)
    """Path -> (size, sha256 or None)."""
    hashed: bool = True
    root: str | None = None
    created: str | None = None
    complete: bool = True
    """False when a listing that should end with ``# end`` didn't (cut off on the way)."""
    skipped: int = 0
    """Symlinks and unreadable or unrepresentable names left out."""

    @property
    def bytes(self) -> int:
        return sum(size for size, _ in self.files.values())

    def to_text(self) -> str:
        lines = [
            "# manifest v1",
            f"# root: {self.root or ''}",
            f"# created: {self.created or ''}",
            f"# hash: {'sha256' if self.hashed else 'none'}",
        ]
        lines += [f"{p}\t{size}\t{h or '-'}" for p, (size, h) in sorted(self.files.items())]
        lines.append(f"# end files={len(self.files)} bytes={self.bytes} skipped={self.skipped}")
        return "\n".join(lines) + "\n"

    def digest(self, *, sizes_only: bool = False) -> str:
        """sha256 over the sorted lines ``<sha256>  <path>`` (``<size>  <path>`` by size)."""
        by_size = sizes_only or not self.hashed
        lines = sorted(f"{size if by_size else h}  {p}\n" for p, (size, h) in self.files.items())
        return hashlib.sha256("".join(lines).encode()).hexdigest()


def build(root: Path | str, *, hashed: bool = True) -> Manifest:
    """List a folder on this machine (the same code a job runs on the cluster)."""
    if not Path(root).is_dir():
        raise ManifestError(f"{root} is not a folder")
    out = io.StringIO()
    with redirect_stdout(out):
        _builder.main([*([] if hashed else ["--no-hash"]), str(root)])
    return parse(out.getvalue(), expect_end=True)


def builder_source() -> str:
    """The builder's own text, to send into a job."""
    return resources.files("hpcnav.mover").joinpath("_builder.py").read_text(encoding="utf-8")


def parse(text: str, *, expect_end: bool = False) -> Manifest:
    m = Manifest(complete=not expect_end)
    hashed = None
    for n, line in enumerate(text.splitlines(), 1):
        if not line:
            continue
        if line.startswith("#"):
            if line.startswith("# hash:"):
                hashed = line.split(":", 1)[1].strip() != "none"
            elif line.startswith("# root:"):
                m.root = line.split(":", 1)[1].strip() or None
            elif line.startswith("# created:"):
                m.created = line.split(":", 1)[1].strip() or None
            elif end := _END.match(line):
                m.complete = int(end.group(1)) == len(m.files)
                m.skipped = int(end.group(3))
            continue
        parts = line.split("\t")
        if len(parts) != 3 or not parts[1].isdigit():
            raise ManifestError(f"line {n} is not path<TAB>size<TAB>sha256: {line[:80]!r}")
        path = unicodedata.normalize("NFC", parts[0])
        digest = None if parts[2] == "-" else parts[2].lower()
        if digest is not None and not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ManifestError(f"line {n}: {parts[2][:20]!r} is not a sha256")
        m.files[path] = (int(parts[1]), digest)
    if hashed is None and m.files:
        hashed = all(h is not None for _, h in m.files.values())
    m.hashed = bool(hashed) if hashed is not None else True
    return m


@dataclass
class Comparison:
    files_expected: int
    files_found: int
    bytes_expected: int
    missing: list[str]
    size: list[str]
    hash: list[str]
    unexpected: list[str]
    mode: str
    """``sha256`` or ``size``: how much could be compared."""
    digest: str
    """The copy's digest over the expected files: equal to the source's when all matched."""
    complete: bool

    @property
    def ok(self) -> bool:
        return self.complete and not (self.missing or self.size or self.hash)

    def words(self) -> str:
        if not self.complete:
            return "the copy's listing arrived cut off, so it couldn't be checked"
        if self.ok:
            how = "checksums" if self.mode == "sha256" else "sizes (no checksums to compare)"
            extra = f"; {len(self.unexpected)} other files there too" if self.unexpected else ""
            return f"all {self.files_expected} files match by {how}{extra}"
        bits = [
            f"{len(v)} {k}"
            for k, v in (
                ("missing", self.missing),
                ("with another size", self.size),
                ("with other contents", self.hash),
            )
            if v
        ]
        return f"{', '.join(bits)} of {self.files_expected} files"


def compare(expected: Manifest, found: Manifest) -> Comparison:
    """Check a copy (``found``) against the source's manifest."""
    mode = "sha256" if expected.hashed and found.hashed else "size"
    missing, size, hashes = [], [], []
    for path, (want_size, want_hash) in sorted(expected.files.items()):
        got = found.files.get(path)
        if got is None:
            missing.append(path)
        elif got[0] != want_size:
            size.append(path)
        elif mode == "sha256" and got[1] != want_hash:
            hashes.append(path)
    present = Manifest(
        files={p: found.files[p] for p in expected.files if p in found.files},
        hashed=mode == "sha256",
    )
    return Comparison(
        files_expected=len(expected.files),
        files_found=len(found.files),
        bytes_expected=expected.bytes,
        missing=missing,
        size=size,
        hash=hashes,
        unexpected=sorted(set(found.files) - set(expected.files)),
        mode=mode,
        digest=present.digest(sizes_only=mode == "size"),
        complete=found.complete,
    )
