import json
import sys
import types
from types import SimpleNamespace

from hpcnav_job.reporter import Reporter


def test_trainer_callback_reports_and_stops_on_term(tmp_path, job_env, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    fake = types.ModuleType("transformers")
    fake.TrainerCallback = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", fake)
    from hpcnav_job.hf import hpcnav_callback

    reporter = Reporter()
    cb = hpcnav_callback(reporter)
    (tmp_path / "out" / "checkpoint-5").mkdir(parents=True)
    (tmp_path / "out" / "checkpoint-5" / "model.bin").write_bytes(b"x" * 10)
    args = SimpleNamespace(output_dir=str(tmp_path / "out"))
    state = SimpleNamespace(global_step=5, max_steps=100, epoch=0.5)
    control = SimpleNamespace(should_save=False, should_training_stop=False)
    cb.on_step_end(args, state, control)
    assert not control.should_save
    cb.on_save(args, state, control)
    import os
    import signal

    os.kill(os.getpid(), signal.SIGTERM)
    cb.on_step_end(args, state, control)
    assert control.should_save and control.should_training_stop
    assert reporter.path
    with open(reporter.path) as fh:
        kinds = [json.loads(line)["kind"] for line in fh]
    assert kinds == ["progress", "checkpoint.saved"]
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
