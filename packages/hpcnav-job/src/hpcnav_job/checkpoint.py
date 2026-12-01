"""Checkpoints that survive being killed mid-write (GPU_EFFICIENCY_GUIDE.md §7.5-7.6).

- **Atomic:** write to a temporary file in the same folder, ``fsync``, rename. A reader never
  sees a half-written checkpoint.
- **Verified:** a small ``.meta.json`` beside each file records its size and SHA-256 once the
  rename is done; a checkpoint without one, or whose size differs, is skipped on resume.
- **Pruned to the newest N** (default 3), counting only files this checkpointer wrote, by its
  own name pattern, in its own folder. ``protect()`` keeps a file (say, the best on dev) out of
  pruning. Pass ``keep=None`` to never remove any.
- **Done-marker:** ``mark_done()`` at the real end; ``is_done()`` at start, so a resubmitted
  finished job does nothing.

Framework-free: ``save()`` takes a function that writes to a path. ``save_torch()`` and
``load_torch()`` import torch only when called.
"""

import contextlib
import hashlib
import json
import os
import re
import time
from typing import Any, Callable, List, Optional, Tuple

from hpcnav_job.reporter import Reporter

META = ".meta.json"
DONE = "DONE"


class Checkpointer:
    def __init__(
        self,
        folder: str,
        *,
        keep: Optional[int] = 3,
        prefix: str = "step_",
        suffix: str = ".ckpt",
        reporter: Optional[Reporter] = None,
    ) -> None:
        if keep is not None and keep < 1:
            raise ValueError("keep must be at least 1, or None to keep every checkpoint")
        self.folder = folder
        self.keep = keep
        self.prefix = prefix
        self.suffix = suffix
        self.reporter = reporter
        self._pattern = re.compile(r"^{}(\d+){}$".format(re.escape(prefix), re.escape(suffix)))
        os.makedirs(folder, exist_ok=True)

    # Saving

    def path_for(self, step: int) -> str:
        return os.path.join(self.folder, "{}{:08d}{}".format(self.prefix, step, self.suffix))

    def save(self, write: Callable[[str], Any], step: int, *, epoch: Optional[float] = None) -> str:
        """Call ``write(tmp_path)``, then make the file appear atomically as this step's
        checkpoint. Returns its path."""
        started = time.monotonic()
        final = self.path_for(step)
        tmp = "{}.tmp.{}".format(final, os.getpid())
        try:
            write(tmp)
            _fsync_file(tmp)
            os.replace(tmp, final)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        _fsync_dir(self.folder)
        size, digest = _size_and_sha256(final)
        _write_json_atomic(
            final + META,
            {
                "bytes": size,
                "sha256": digest,
                "step": step,
                "epoch": epoch,
                "saved_at": time.time(),
            },
        )
        verified = self.is_valid(final)
        self._prune()
        if self.reporter is not None:
            self.reporter.emit(
                "checkpoint.saved",
                {
                    "path": os.path.relpath(final, os.path.dirname(self.folder) or "."),
                    "bytes": size,
                    "step": step,
                    "epoch": epoch,
                    "verified": verified,
                    "duration_s": round(time.monotonic() - started, 3),
                },
            )
        return final

    def save_bytes(self, data: bytes, step: int, *, epoch: Optional[float] = None) -> str:
        def write(path: str) -> None:
            with open(path, "wb") as fh:
                fh.write(data)

        return self.save(write, step, epoch=epoch)

    def save_torch(self, state: Any, step: int, *, epoch: Optional[float] = None) -> str:
        import torch  # only when asked for

        return self.save(lambda path: torch.save(state, path), step, epoch=epoch)

    # Finding and loading

    def checkpoints(self) -> List[Tuple[int, str]]:
        """(step, path) of this checkpointer's files, newest step first."""
        out = []
        for name in os.listdir(self.folder):
            m = self._pattern.match(name)
            if m:
                out.append((int(m.group(1)), os.path.join(self.folder, name)))
        return sorted(out, reverse=True)

    def is_valid(self, path: str) -> bool:
        try:
            with open(path + META, encoding="utf-8") as fh:
                meta = json.load(fh)
            return bool(os.path.getsize(path) == meta["bytes"])
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def latest_valid(
        self, load: Optional[Callable[[str], Any]] = None
    ) -> Tuple[Any, Optional[str], Optional[int]]:
        """The newest checkpoint that is complete and, with ``load``, loads.

        Returns ``(loaded object or path, path, step)``, or ``(None, None, None)`` with none.
        A checkpoint that fails is skipped with a message, never deleted.
        """
        for step, path in self.checkpoints():
            if not self.is_valid(path):
                print("[hpcnav-job] skipping incomplete checkpoint {}".format(path))
                continue
            if load is None:
                return path, path, step
            try:
                return load(path), path, step
            except Exception as exc:
                print("[hpcnav-job] skipping unreadable checkpoint {}: {}".format(path, exc))
        return None, None, None

    def load_torch(self, map_location: str = "cpu") -> Tuple[Any, Optional[str], Optional[int]]:
        import torch

        # weights_only=False: these are the researcher's own files, holding optimiser state too
        return self.latest_valid(
            lambda p: torch.load(p, map_location=map_location, weights_only=False)
        )

    # Pruning

    def protect(self, path: str) -> str:
        """Copy a checkpoint out of the pruned set (as ``<name>.keep``), e.g. the best on dev."""
        kept = path + ".keep"
        with open(path, "rb") as src, open(kept + ".tmp", "wb") as dst:
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    break
                dst.write(chunk)
        _fsync_file(kept + ".tmp")
        os.replace(kept + ".tmp", kept)
        return kept

    def _prune(self) -> None:
        if self.keep is None:
            return
        valid = [(s, p) for s, p in self.checkpoints() if self.is_valid(p)]
        for _, path in valid[self.keep :]:
            for f in (path, path + META):
                with contextlib.suppress(OSError):
                    os.unlink(f)

    # Done-marker

    def mark_done(self, note: str = "") -> str:
        path = os.path.join(self.folder, DONE)
        _write_json_atomic(path, {"done_at": time.time(), "note": note})
        return path

    def is_done(self) -> bool:
        return os.path.exists(os.path.join(self.folder, DONE))


def _fsync_file(path: str) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(folder: str) -> None:
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:  # not every file system allows it on a folder
        pass
    finally:
        os.close(fd)


def _write_json_atomic(path: str, data: Any) -> None:
    tmp = "{}.tmp.{}".format(path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _size_and_sha256(path: str) -> Tuple[int, str]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    return size, h.hexdigest()
