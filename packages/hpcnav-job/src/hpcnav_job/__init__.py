"""HPC Navigator's in-job package: progress, checkpoints, GPU samples and the guards.

Standard library only, and importable on Python 3.9 and later, because it runs inside
researchers' own images. It writes events to ``$HPCNAV_EVENTS_DIR/<workload>/<part>.jsonl`` on
shared storage, so the job needs no network access, and it works while the researcher's laptop
sleeps. Five lines in a training script:

    import hpcnav_job
    ckpt = hpcnav_job.Checkpointer("/shared/run1/ckpt", reporter=hpcnav_job.default_reporter())
    state, _, step = ckpt.load_torch()                  # resume from the newest valid one
    stop = hpcnav_job.graceful_stop()                   # SIGTERM: save, then exit 143
    hpcnav_job.progress(step, total_steps, unit="steps")

And for any command, Python or not: ``hpcnav-run --log LOG --expected-hours 6 -- dorado ...``.
"""

from hpcnav_job.checkpoint import Checkpointer
from hpcnav_job.gpu import GpuSampler
from hpcnav_job.identity import Identity, detect
from hpcnav_job.record import write_record
from hpcnav_job.reporter import Reporter, default_reporter, progress
from hpcnav_job.stop import GracefulStop, graceful_stop

__version__ = "0.1.0"

__all__ = [
    "Checkpointer",
    "GpuSampler",
    "GracefulStop",
    "Identity",
    "Reporter",
    "default_reporter",
    "detect",
    "graceful_stop",
    "progress",
    "write_record",
]
