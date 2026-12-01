"""Print a manifest of a folder: every file's path, size and sha256 (WP2.3).

The format is the onboarding guide's ``manifest.py`` v1 (commit 50290a1), so either tool can
check what the other built: header lines ``# manifest v1``, ``# root:``, ``# created:``,
``# hash: sha256|none``, then ``relpath<TAB>size<TAB>sha256`` (``-`` without hashes), POSIX
separators, sorted, names in Unicode NFC. Symlinks are not followed; names holding a tab or a
newline are left out and counted. A last line ``# end files=N bytes=B skipped=S`` shows the
list arrived whole.

Standard library only, Python 3.9 or later: HPC Navigator sends this file's text into a free
CPU job to list what landed on the cluster's storage, and imports it to list what is here.

    python3 _builder.py [--no-hash] [--exclude GLOB ...] ROOT
"""

import datetime
import fnmatch
import hashlib
import os
import sys
import unicodedata
from typing import Iterable, Iterator, List, Optional, Sequence, Tuple

CHUNK = 1 << 20
DEFAULT_EXCLUDES = (".hist", ".DS_Store")
BAD_CHARS = ("\t", "\n", "\r")


def excluded(rel: str, excludes: Iterable[str]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    for glob in excludes:
        if "/" in glob:
            if fnmatch.fnmatchcase(rel, glob):
                return True
        elif fnmatch.fnmatchcase(name, glob):
            return True
    return False


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                return h.hexdigest()
            h.update(block)


def entries(
    root: str, hashed: bool = True, excludes: Sequence[str] = DEFAULT_EXCLUDES
) -> Iterator[Tuple[Optional[str], int, Optional[str]]]:
    """Yield (relpath, size, sha256 or None) sorted by path; then a final (None, skipped, None)."""
    found: List[Tuple[str, str]] = []
    skipped = 0
    for here, dirs, files in os.walk(root):
        rel_here = os.path.relpath(here, root).replace(os.sep, "/")
        rel_here = "" if rel_here == "." else rel_here + "/"
        keep = []
        for d in dirs:
            full = os.path.join(here, d)
            if os.path.islink(full):
                skipped += 1
            elif not excluded(rel_here + d, excludes):
                keep.append(d)
        dirs[:] = sorted(keep)
        for f in files:
            rel = rel_here + f
            full = os.path.join(here, f)
            if excluded(rel, excludes):
                continue
            if os.path.islink(full) or any(c in rel for c in BAD_CHARS):
                skipped += 1
                continue
            found.append((unicodedata.normalize("NFC", rel), full))
    for rel, full in sorted(found):
        try:
            size = os.path.getsize(full)
            digest = sha256(full) if hashed else None
        except OSError:
            skipped += 1
            continue
        yield rel, size, digest
    yield None, skipped, None


def main(argv: Sequence[str]) -> int:
    hashed, excludes, args = True, list(DEFAULT_EXCLUDES), list(argv)
    root: Optional[str] = None
    while args:
        a = args.pop(0)
        if a == "--no-hash":
            hashed = False
        elif a == "--exclude" and args:
            excludes.append(args.pop(0))
        else:
            root = a
    if not root or not os.path.isdir(root):
        sys.stderr.write("manifest: no such folder: {}\n".format(root))
        return 2
    # timezone.utc works on Python 3.9, which jobs may have
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = sys.stdout
    out.write("# manifest v1\n# root: {}\n# created: {}\n".format(root, now))
    out.write("# hash: {}\n".format("sha256" if hashed else "none"))
    sizes: List[int] = []
    for rel, size, digest in entries(root, hashed, excludes):
        if rel is None:
            out.write("# end files={} bytes={} skipped={}\n".format(len(sizes), sum(sizes), size))
            break
        out.write("{}\t{}\t{}\n".format(rel, size, digest or "-"))
        sizes.append(size)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
