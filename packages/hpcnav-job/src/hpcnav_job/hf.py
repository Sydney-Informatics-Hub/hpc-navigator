"""Hugging Face Trainer support, imported only when used:

    from hpcnav_job.hf import hpcnav_callback
    trainer = Trainer(..., callbacks=[hpcnav_callback()])

The callback reports progress in steps, records each checkpoint the Trainer saves, and on
SIGTERM asks the Trainer to save and stop at the end of the step. ``trainer.train(
resume_from_checkpoint=True)`` then resumes from the newest one on the next start.
"""

import contextlib
import os
from typing import Any, Optional

from hpcnav_job.reporter import Reporter, default_reporter
from hpcnav_job.stop import GracefulStop


def hpcnav_callback(reporter: Optional[Reporter] = None) -> Any:
    from transformers import TrainerCallback  # only when asked for

    rep = reporter or default_reporter()
    stop = GracefulStop(rep)

    class HpcnavCallback(TrainerCallback):  # type: ignore[misc]
        def on_step_end(self, args: Any, state: Any, control: Any, **kwargs: Any) -> Any:
            rep.progress(state.global_step, state.max_steps or None, unit="steps")
            if stop:
                control.should_save = True
                control.should_training_stop = True
            return control

        def on_save(self, args: Any, state: Any, control: Any, **kwargs: Any) -> Any:
            folder = os.path.join(args.output_dir, "checkpoint-{}".format(state.global_step))
            size = _folder_bytes(folder)
            rep.emit(
                "checkpoint.saved",
                {"path": folder, "bytes": size, "step": state.global_step, "epoch": state.epoch,
                 "verified": size is not None},
            )  # fmt: skip
            return control

        def on_train_end(self, args: Any, state: Any, control: Any, **kwargs: Any) -> Any:
            if stop:
                stop.exit()
            return control

    return HpcnavCallback()


def _folder_bytes(folder: str) -> Optional[int]:
    if not os.path.isdir(folder):
        return None
    total = 0
    for root, _, files in os.walk(folder):
        for f in files:
            with contextlib.suppress(OSError):
                total += os.path.getsize(os.path.join(root, f))
    return total
