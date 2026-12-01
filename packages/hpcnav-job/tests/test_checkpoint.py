import json
import os
import signal

import pytest
from hpcnav_job.checkpoint import META, Checkpointer
from hpcnav_job.reporter import Reporter
from hpcnav_job.stop import GracefulStop


def test_save_is_atomic_and_reported(tmp_path, job_env) -> None:  # type: ignore[no-untyped-def]
    reporter = Reporter()
    ck = Checkpointer(str(tmp_path / "run1" / "ckpt"), reporter=reporter)
    path = ck.save_bytes(b"weights" * 100, step=3, epoch=1)
    assert os.path.basename(path) == "step_00000003.ckpt"
    assert not [n for n in os.listdir(ck.folder) if ".tmp" in n]
    assert reporter.path
    with open(reporter.path) as fh:
        [event] = [json.loads(line) for line in fh]
    assert event["kind"] == "checkpoint.saved"
    assert event["payload"]["path"] == os.path.join("ckpt", "step_00000003.ckpt")
    assert event["payload"]["bytes"] == 700 and event["payload"]["verified"] is True


def test_a_failed_write_leaves_no_checkpoint(tmp_path) -> None:  # type: ignore[no-untyped-def]
    ck = Checkpointer(str(tmp_path))

    def boom(path: str) -> None:
        with open(path, "wb") as fh:
            fh.write(b"half")
        raise RuntimeError("killed mid-write")

    with pytest.raises(RuntimeError):
        ck.save(boom, step=1)
    assert os.listdir(str(tmp_path)) == []


def test_resume_skips_incomplete_and_unloadable(tmp_path) -> None:  # type: ignore[no-untyped-def]
    ck = Checkpointer(str(tmp_path), keep=None)
    ck.save_bytes(b"good-1", step=1)
    ck.save_bytes(b"good-2", step=2)
    ck.save_bytes(b"bad", step=3)
    with open(ck.path_for(4), "wb") as fh:  # written without the checkpointer: no meta
        fh.write(b"partial")
    _obj, _path, step = ck.latest_valid()
    assert step == 3
    loaded, _path, step = ck.latest_valid(lambda p: _load_unless_bad(p))
    assert (loaded, step) == (b"good-2", 2)
    os.truncate(ck.path_for(2), 2)  # truncated after the fact: size no longer matches
    assert ck.latest_valid(_load_unless_bad)[2] == 1
    assert os.path.exists(ck.path_for(4))  # never deleted


def _load_unless_bad(path: str) -> bytes:
    with open(path, "rb") as fh:
        data = fh.read()
    if data == b"bad":
        raise ValueError("corrupt")
    return data


def test_keeps_the_newest_n_and_protected_copies(tmp_path) -> None:  # type: ignore[no-untyped-def]
    ck = Checkpointer(str(tmp_path), keep=2)
    first = ck.save_bytes(b"1", step=1)
    kept = ck.protect(first)
    for step in (2, 3, 4):
        ck.save_bytes(str(step).encode(), step=step)
    assert [s for s, _ in ck.checkpoints()] == [4, 3]
    assert os.path.exists(kept) and not os.path.exists(first + META)
    (tmp_path / "notes.txt").write_text("mine")
    ck.save_bytes(b"5", step=5)
    assert (tmp_path / "notes.txt").exists()  # only its own files are pruned


def test_done_marker(tmp_path) -> None:  # type: ignore[no-untyped-def]
    ck = Checkpointer(str(tmp_path))
    assert not ck.is_done()
    ck.mark_done("finished 10 epochs")
    assert ck.is_done()


def test_graceful_stop_sets_a_flag_and_exits_143(job_env) -> None:  # type: ignore[no-untyped-def]
    reporter = Reporter()
    stop = GracefulStop(reporter)
    try:
        assert not stop
        os.kill(os.getpid(), signal.SIGTERM)
        assert stop and stop.signal_name == "TERM"
        with pytest.raises(SystemExit) as exc:
            stop.exit()
        assert exc.value.code == 143
    finally:
        stop.restore()
    assert reporter.path
    with open(reporter.path) as fh:
        event = json.loads(fh.readline())
    assert event["kind"] == "job.exit" and event["payload"]["signal"] == "TERM"
