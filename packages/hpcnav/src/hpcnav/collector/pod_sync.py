# Runs inside a throwaway CPU job (or on a login node), never on the laptop: prints the new
# lines of HPC Navigator's own event files since the offsets it is given. Read-only: it opens
# only *.jsonl files under the events folder, and, for progress readers (WP2.8), the newest
# regular file matching each tool's patterns inside that job's folder; it writes nothing.
# Standard library, Python 3.6+.
#
# Argument: base64 of zlib-compressed JSON {"dir", "cutoff", "offsets": {relpath: byte}, "limit",
# "tools": [{"key", "dir", "globs"}]}.
# Output, one block per file with new complete lines, then one line per tool file found:
#   @@hpcnav-sync start {"root": ..., "now": <epoch>}
#   @@hpcnav-sync file {"path": rel, "from": n, "to": m, "size": s}
#   <the lines>
#   @@hpcnav-sync tool {"key": k, "size": s, "data": base64 of zlib-compressed bytes}
#   @@hpcnav-sync end {"files": k, "more": bool}
import base64
import glob
import json
import os
import sys
import time
import zlib

MARK = "@@hpcnav-sync "
TOOL_MAX = 4000000


def say(kind: str, data: dict) -> None:  # type: ignore[type-arg]
    sys.stdout.write(MARK + kind + " " + json.dumps(data, separators=(",", ":")) + "\n")


def newest(folder: str, patterns: list) -> str:  # type: ignore[type-arg]
    root = os.path.realpath(os.path.expandvars(folder))
    if "$" in root or not os.path.isdir(root):
        return ""
    best = (0.0, "")
    for pattern in patterns:
        for path in glob.glob(os.path.join(root, pattern)):
            real = os.path.realpath(path)
            if not real.startswith(root + os.sep) or not os.path.isfile(real):
                continue
            mtime = os.path.getmtime(real)
            if not best[1] or mtime > best[0]:
                best = (mtime, real)
    return best[1]


def tools(items: list) -> None:  # type: ignore[type-arg]
    for item in items:
        try:
            path = newest(item["dir"], item["globs"])
            if not path:
                continue
            with open(path, "rb") as fh:
                data = fh.read(TOOL_MAX)
        except (OSError, KeyError, TypeError):
            continue
        packed = base64.b64encode(zlib.compress(data, 6)).decode()
        say("tool", {"key": item["key"], "size": len(data), "data": packed})


def main() -> None:
    args = json.loads(zlib.decompress(base64.b64decode(sys.argv[1])).decode("utf-8"))
    root = os.path.expandvars(args["dir"])
    cutoff = float(args.get("cutoff") or 0)
    offsets = args.get("offsets") or {}
    limit = int(args.get("limit") or 2000000)
    say("start", {"root": root, "now": time.time()})
    tools(args.get("tools") or [])
    if "$" in root or not os.path.isdir(root):
        say("end", {"files": 0, "more": False, "missing": True})
        return
    sent, files, more = 0, 0, False
    paths: list = []  # type: ignore[type-arg]
    for folder, _dirs, names in os.walk(root):
        for name in names:
            if name.endswith(".jsonl"):
                paths.append(os.path.join(folder, name))
    for path in sorted(paths):
        try:
            st = os.stat(path)
        except OSError:
            continue
        rel = os.path.relpath(path, root)
        if st.st_mtime < cutoff:
            continue
        start = int(offsets.get(rel, 0))
        if st.st_size < start:
            start = 0  # rotated or merged: read again; event ids make that safe
        if st.st_size == start:
            continue
        if sent >= limit:
            more = True
            break
        want = st.st_size - start
        with open(path, "rb") as fh:
            fh.seek(start)
            data = fh.read(min(want, limit - sent))
        end = data.rfind(b"\n") + 1  # complete lines only
        if end:
            say("file", {"path": rel, "from": start, "to": start + end, "size": st.st_size})
            sys.stdout.write(data[:end].decode("utf-8", "replace"))
            sent += end
            files += 1
        if len(data) < want:  # cut short by the limit: the rest comes next time
            if not end and not sent:
                continue  # one line longer than the whole limit: not an event; skip it
            more = True
            break
    say("end", {"files": files, "more": more})


if __name__ == "__main__":
    main()
