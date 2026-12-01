---
id: long-jobs
title: Long jobs that checkpoint, resume and finish cleanly
when: before a job that runs for hours, when writing or checking training code's checkpoint and resume logic, or when a job was preempted, stopped by a guard, hit its time cap or ended by maintenance
source: {tag: docs, url: "https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/GPU_EFFICIENCY_GUIDE.md", note: "§7.5 to §7.9, with APOLLO_AGENT_GUIDE.md §6.9"}
---
Long jobs end early for reasons outside the code: preemption, planned maintenance, the time cap,
the idle guard, or a researcher's stop. Whether the scheduler requeues a preempted job is the
site's matter; after maintenance you submit again (`hpcnav rerun JOB --reason ...`). One
discipline makes all of these safe: the job saves on a signal, resumes from where it was, and
knows when it is finished.

Evidence tags: *verified* (seen on a GPU cluster, with the date), *vendor docs*, *unverified*.

## What `hpcnav-run` already does

`hpcnav submit` runs every job's command under `hpcnav-run`, which:
- passes TERM, INT and HUP to the command, waits for it to exit so a checkpoint can finish, then
  exits 143, so the scheduler sees an interruption;
- after a normal end, logs the command's real exit code and exits 0, so a scheduler that
  re-creates failed jobs doesn't loop (one ignored a retry limit of 0 and retried 6 times,
  *verified*); after three failed starts in a row it doesn't start the command again;
- copies all output to a log on shared storage;
- sends TERM at the time cap (1.5 times `expected_hours`, moved on by `hpcnav extend`) and, with
  `idle_minutes` in the spec, once the GPU has sat idle that long; then waits 120 seconds
  before KILL.

So the training code only has to save on TERM, within those two minutes, and resume. The rest
of this page is that part.

## Make sure TERM reaches Python

`hpcnav-run` signals its own child. If the spec's command is
`bash -c "cd src && python train.py"`, the child is bash, and the signal can stop there
(*verified*). End such a command with `exec`: `bash -c "cd src && exec python train.py"`.

## Checkpoint atomically; resume from the newest that loads

```python
import os, torch
from pathlib import Path

def save_checkpoint(state, path: Path):
    tmp = path.with_name(path.name + ".tmp")
    torch.save(state, tmp)
    os.replace(tmp, path)          # atomic within one filesystem: never a half-written file

def load_latest(ckpt_dir: Path):
    for p in sorted(ckpt_dir.glob("step_*.pt"), key=lambda p: int(p.stem.split("_")[1]),
                    reverse=True):
        try:
            return torch.load(p, map_location="cpu", weights_only=False), p   # your own files only
        except Exception as e:     # cut short by a kill mid-write, or corrupt
            print(f"skipping unreadable checkpoint {p}: {e}")
    return None, None
```

- Checkpoint to shared storage, at a fixed step cadence **and** on TERM.
- Keep the last few, and keep the best one on the dev set **outside** that pruning.
- Time a checkpoint write: if it takes near two minutes, the KILL after TERM can cut it short.

## Save everything that decides the next step

```python
import random, numpy as np
state = {
    "model": model.state_dict(), "optimizer": opt.state_dict(), "scheduler": sched.state_dict(),
    "scaler": scaler.state_dict() if scaler is not None else None,
    "step": step, "epoch": epoch, "sampler": sampler_state,      # position within the epoch
    "rng": {"torch": torch.get_rng_state(), "numpy": np.random.get_state(),
            "python": random.getstate(),
            "cuda": torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None},
}
```

- Also save any module attribute that changes during training but is not in `state_dict()`. A
  resume test found one in a published model's code (*verified* 2026-09-29).
- On resume, **restore the RNG states after creating the DataLoader iterator:** creating it draws
  a seed from the torch RNG.

## Save on TERM, exit honestly, mark the end

```python
import signal, sys, time
stop = False
def on_term(signum, frame):
    global stop
    stop = True                    # finish this step, checkpoint, then leave
signal.signal(signal.SIGTERM, on_term)

if (run_dir / "DONE").exists():    # a finished run, submitted again: nothing to do
    sys.exit(0)

for batch in loader:
    train_step(batch)
    if stop:
        save_checkpoint(state(), ckpt_dir / f"step_{step}.pt")
        sys.exit(143)              # interrupted, not finished
...
(run_dir / "DONE").write_text(time.strftime("%Y-%m-%dT%H:%M:%S"))   # only at the real end
```

- **Exit 143 only after a real TERM.**
- **Write the done-marker only at the real end, and check for it at the start.** A finished job
  submitted again (`hpcnav rerun`, or after maintenance) then exits at once, so submitting again
  is always safe.
- `hpcnav-run` has a `--done-marker FILE` option that does the same check, but only when the
  spec's command starts with `hpcnav-run` itself; `hpcnav submit` then adds none of its other
  options (time cap, idle guard, log), so the check in the code above is simpler.

## The resume test

Before the first long job, in a CPU job, for free:
1. Train a tiny model for N steps without a break; save the final weights.
2. Train it again, send TERM mid-step around N/2, resume, and finish the N steps.
3. Compare the weights: they should match to about 1e-6. A bigger gap means some state isn't
   saved, or the RNG is restored in the wrong order.
4. Run the finished run again: it must exit at once without training.

Then a short dry run on the real data, also in a CPU job. The resume test and the dry run each
caught real bugs before a long run (*verified* 2026-09-29).

## Decide before the run

Write these down before the first step, so the run can't quietly become a budget sink:
- the stop rule (such as no dev improvement in K evaluations);
- the evaluation: data, metric, how often;
- which checkpoints are kept.

## When a long job ended early

Read why with `hpcnav status JOB --json` and `hpcnav logs JOB`: a guard (time cap, idle,
crash loop) says so in the log, and the scheduler's own record shows preemption or a node
going away. If it saved and the cause is gone, `hpcnav rerun JOB --reason ...` submits it
again and the code resumes from its last checkpoint; if it needs more time, give `--hours`. If it was the idle guard, find out
why it was idle before running it again (see `gpu-efficiency`).
