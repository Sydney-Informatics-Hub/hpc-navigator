---
id: gpu-efficiency
title: Getting the most out of each GPU-hour
when: before asking for GPU time, when a GPU job looks slow, idle or stuck, when its verdict is anything but working well, or when planning a series of training runs
source: {tag: docs, url: "https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/GPU_EFFICIENCY_GUIDE.md", note: "§1, §2, §5, §6, §7, §9, §11"}
---
When to spend GPU time, how to check a running job, how to find the real bottleneck and how to
guard training code against silent waste. PyTorch first; the ideas carry to other frameworks.

Evidence tags: *verified* (measured or seen in real sessions on a GPU cluster with H200s,
September to November 2026), *vendor docs* (NVIDIA, PyTorch or scheduler documentation, not
re-measured), *unverified* (a hypothesis).

## Principles

- **An allocated GPU is billed whether it computes or not:** while the image pulls, while the
  job is stuck starting, while a notebook sits idle.
- **Most waste is held or idle GPUs, not slow kernels** (*verified*): a crash loop restarted
  five times with its GPU held; a job stuck starting for 11 minutes; 12 minutes of skipped
  non-finite losses; a sampler that silently yielded no batches; a job at 35 to 51 % busy,
  waiting on one CPU core. A check would have caught each one.
- **Measure before fixing.** Two plausible guesses at a bottleneck were both wrong; a
  measurement found the real one (below).
- **An unspent budget is not a reason to run.** Run because the experiment answers a question.
- **Decide the stop rule, the evaluation and which checkpoints to keep before the run,** and
  never tune on the evaluation set. A run without a stop rule ends when the budget does.
- **Every GPU request is the researcher's decision.** State GPUs, hours and GPU-hours when
  asking (`hpcnav submit` states them, and waits for approval above the site's limits), and
  report what was actually used.

## Free gates before any GPU job

Each gate costs nothing or almost nothing and catches a failure that would otherwise be paid for
in GPU-hours. Run them in order and stop at the first that fails. For the CPU jobs, start from
the CPU template, edit its command, CPUs and image, then submit it:

```bash
hpcnav new-job cpu-check --name dry-run --out dry-run.yaml
hpcnav submit dry-run.yaml --reason "dry run on real data before a GPU job"
```

CPU-only jobs are free or nearly so on many clusters; the site's pages say.

| # | gate | how | catches | cost |
|---|---|---|---|---|
| 1 | the code runs on real data | a short dry run (tens to hundreds of steps) in a CPU-only job | data paths, shapes, crashes, host memory | free |
| 2 | it resumes exactly | the resume test in the `long-jobs` page, on a tiny model in a CPU job | unsaved state, RNG order, signals | free |
| 3 | every epoch yields batches | print batches per epoch, units per batch and the padding ratio in the dry run | samplers that yield nothing; padding waste | free |
| 4 | the input can keep up | `scripts/loader_bench.py` in a CPU job (below) | an input-bound job before it starts | free |
| 5 | the GPU code path works | a few steps on the smallest GPU fraction that fits | device placement, dtype, CUDA and library mismatches | a few GPU-minutes; ask first |
| 6 | throughput, for the estimate | up to 15 minutes on one whole GPU, input cache warm, steady units/s after warm-up | the number the estimate needs | about 0.25 GPU-h; ask first |

Gates 1 and 2 each caught real bugs before a long run (*verified* 2026-09-29). Gate 3 exists
because a bucketing sampler with large batches and `drop_last` yielded **zero** batches per
epoch with no error (*verified* 2026-09-30).

**The padding ratio** is padded elements ÷ real elements per batch. Near 1.0 is good; 1.5 means a
third of the compute is padding. Merging very short and very long sequences once padded batches
to 16 times their content and ended in non-finite losses and a crash (*verified*).

**A fraction is for correctness, not speed.** A GPU fraction is time-shared, so its timings are
not throughput figures (*verified*). Measure throughput on a whole GPU.

## Estimate, then ask

```
wall_hours = units_per_epoch × epochs ÷ units_per_s ÷ 3600 × (1 + validation_share) + start-up hours
GPU_hours  = wall_hours × GPUs
```

Put `wall_hours` in the spec's `expected_hours`; `hpcnav submit` states the GPU-hours, sets a
time cap at 1.5 times it, and asks for approval when the request is large.

- Take throughput from gate 6, on the hardware, data and batch size of the real run, never
  from a paper or a laptop.
- More GPUs don't scale linearly: measure with the planned count, or assume at most 0.9 per GPU
  and say so.
- Add start-up: image pulls, data staging, compilation. Minutes per job, more on a new node.
- Say it plainly when asking: "1 GPU for about 6 h, about 6 GPU-h; 2,400 units/s measured in a
  12-minute check; stop rule: no dev improvement in 3 evaluations."

## Watch the first ten minutes

Problems show early: a job idle, starved or looping in minute 5 is still wasting money in
hour 5. About 5 minutes into every long job, and again at about 10:

- `hpcnav status JOB --json`: its state, why it waits, restarts, the next step.
- `hpcnav verdict JOB --sample --json`: about 20 seconds of live GPU and process readings, a
  verdict, its evidence and one suggestion. Without `--sample` it judges the job's record and
  gives no verdict in the first 10 minutes.
- `hpcnav logs JOB`: the job's output, with known errors explained.

To read the GPU yourself, run `nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total,power.draw --format=csv`
a few times, seconds apart, plus `top -bn1`, inside the running job through the scheduler's own
read-only exec, and read them against the table.

| what you see | what it means | what to do |
|---|---|---|
| held but not started: no GPU readings, the job is not running | stuck starting, with its GPU allocated | read the scheduler's events; tell the researcher the node; offer to stop it (`hpcnav stop`, ask first) and submit again away from that node |
| the job restarted | a crash loop | stop it (ask first); read the log on shared storage; `hpcnav-run` already exits 0 after logging the code, and won't start the command again after three failed starts in a row |
| the log shows 5 or more non-finite losses in a row | the numerics have broken | stop it (ask first); fix the numerics before spending more |
| idle: busy at or below 2 % throughout | nothing uses the GPU | stop or suspend it (ask first); `idle_minutes` in the spec does this unasked (on a GPU fraction, once the job's own processes are idle) |
| waiting on data: median busy under 60 %, data wait over 20 % or several loader workers near a full core | the input is the limit | workers, storage, precomputed inputs |
| waiting on the CPU: median busy under 60 %, the main process at 95 % or more of one core, data wait low | Python on the host is the limit | host-device syncs, batch size, compile |
| bursty: busy swings between idle and full, data wait under 5 % | batch composition or per-step host work | profile the step |
| working well: median busy at 85 % or more | the GPU is the limit | tune batch size and precision, then leave it |
| too big a GPU: peak memory under 25 % of the GPU's | paying for memory nobody uses | a smaller fraction or GPU, or a bigger batch |
| unclear | none of the above | measure (next section) |

The thresholds are the guide's tested starting points, not laws: the evidence matters more than
the label.

**On a GPU fraction, the busy figure and power are the whole GPU's, other jobs included**
(*verified* 2026-10-14 and 2026-11-05: 100 % busy while the job slept). So a high or uneven
figure says nothing about the job; a low or idle one still holds, as an upper bound. The job's
own processes in `top` show whether it is working. `hpcnav verdict` takes this into account. A
MIG instance reports busy as `[N/A]`, which gives no verdict.

**The reference case:** one GPU at 35 to 51 % busy, about 200 W of a 700 W card, 17 of 141 GB,
the main Python process at 100 % of one core (*verified* 2026-09-29). That is waiting on the CPU,
with a GPU too big for it: a top-end GPU paid for to wait on the host.

## Diagnose by measuring

Fix nothing until a measurement says what to fix. All of these run in CPU jobs, for free, except
the data-wait share, which comes from the real run. The scripts are in `scripts/` beside these
pages; copy them to shared storage once so jobs can run them (see `python-environments` for how
code gets there).

**Data-wait share, in the training log.** The share of each logging window spent waiting for
the next batch. High means waiting on data; low with a low busy figure means the training step
itself. Log it beside throughput, one JSON line per window:

```python
import json, time, torch

def train_epoch(loader, train_step, log_file, device, log_every=50):
    it = iter(loader)
    wait, t0, step = 0.0, time.perf_counter(), 0
    while True:
        t = time.perf_counter()
        try:
            batch = next(it)
        except StopIteration:
            break
        wait += time.perf_counter() - t
        loss, units = train_step(batch)            # units: samples, tokens ... in this batch
        step += 1
        if step % log_every == 0:
            if device.type == "cuda":
                torch.cuda.synchronize()           # once per window, so wall time is honest
            window = time.perf_counter() - t0
            log_file.write(json.dumps({"step": step, "loss": float(loss),
                                       "data_wait_share": round(wait / window, 4)}) + "\n")
            log_file.flush()
            wait, t0 = 0.0, time.perf_counter()
```

A low busy figure with almost no data wait points at the step, not the input (*verified*).

**Per-phase step time and op counts: `scripts/step_profile.py`.** Times each phase of a step
(input transfer, forward, loss, backward, optimiser) and counts the top-level `aten::` ops in
each. `step_profile.py --demo` shows the output on a toy model; its header shows how to call
`profile_phases` with your own step. Reading it:
- many small ops, each quick: host-bound dispatch; fuse, compile or use bigger batches;
- a phase much slower than its op count explains: usually a hidden host-device sync;
- the same phase dominating on CPU and GPU: real compute; look at batch size and precision.

**Input capacity: `scripts/loader_bench.py`.** Builds your DataLoader and times batches after a
warm-up, in a CPU job with the same image, storage and CPU request as training:

```bash
python loader_bench.py --factory mypkg.data:make_loader --units mypkg.data:batch_units --batches 50
```

It prints the environment first (cores visible and allowed, the CPU quota, torch threads, the
thread variables, `/dev/shm` size), so a worker crash can't lose it. A loader delivering less
than about 1.5 times what the GPU consumes (gate 6) makes the job input-bound.

**Batch composition.** Log units per batch and the padding ratio. If slow windows recur at the
same steps across runs with the same seed, the cause is what is in those batches, not the
hardware (*verified*).

**Worked example: two wrong guesses** (*verified*). A sequence model trained at about 45 % busy.
Guess one, slow augmentation: `step_profile.py` put it under 5 % of the step. Guess two, the
loader: `loader_bench.py` delivered 2.3 times what training consumed, and the data wait was 1 to
5 %. The measurements found a fixed per-step host cost (hundreds of small ops and hidden syncs)
and slow windows at the same steps across seeded runs: mixed lengths, heavily padded. An
allocator change (`expandable_segments`) stopped memory growth but didn't change speed.

## Fix catalogue

Apply the fix the measurement points at, and measure again after each.

| fix | helps when | doesn't help when | evidence |
|---|---|---|---|
| bigger batches, learning rate scaled to match | host-bound with memory to spare: the fixed per-step cost is spread | already GPU-bound; convergence sensitive to batch size | *verified* |
| length-aware batching (bucket by size) | the padding ratio is high | lengths are uniform | *verified* (16× padding). The bucket buffer must fill a bucket, or `drop_last` yields zero batches: check batches per epoch |
| vectorise per-sample Python loops (augmentation, masking, collation) | the profile shows Python time per sample | the loop is already a tensor op | *verified* |
| remove hidden host-device syncs: `.item()`, `float(t)`, `.cpu()`, `.tolist()`, `lengths.max()` used for a shape, a finiteness check every step, printing tensors | host-bound, bursty | GPU-bound | *verified*. Accumulate on the GPU; read values once per logging window |
| cache module walks (such as `model.modules()` every step to set flags) | many small Python ops per step | | *verified* |
| pinned memory and `non_blocking=True` copies | input transfer shows in the profile | data already on the GPU | *vendor docs* |
| thread limits equal to the cores requested (`OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `torch.set_num_threads`) | always, on shared nodes. A job may have no CPU limit: `nproc` showed 224 in a job that asked for 8, and torch started 112 threads | | *verified*: a one-process CPU stage ran about 4 times faster with one thread. `hpcnav submit` sets the variables to the spec's `cpu`; set torch's yourself if you change it |
| more DataLoader workers, `persistent_workers=True`, enough shared memory | input-bound | host-bound: workers then compete for cores | *verified*. Workers die with "bus error ... insufficient shared memory" when `/dev/shm` is small |
| mixed precision (bf16 autocast on recent GPUs) | GPU-bound, matmul or convolution heavy | host-bound | *vendor docs* |
| `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` | memory growth or fragmentation | speed | *verified* once: memory, not speed |
| `torch.compile` or CUDA graphs | host-bound with many small kernels and stable shapes | shapes vary (recompiles); short jobs | *unverified* |
| precompute inputs (decode, resize, tokenise once into a fast format) | input-bound and the transform is deterministic | random augmentation | *vendor docs*, common practice |
| right-size the GPU | too big a GPU; a small model | | *verified* (17 of 141 GB) |
| evaluate and checkpoint less often | evaluation or checkpoint writes show as idle gaps | | *unverified* |
| more GPUs | only once one GPU is used well and scaling is measured | the job can't feed one GPU | |

## Guards in training code

Cheap, and each would have saved real GPU time. Checkpoints, resume, signals and the done-marker
are in the `long-jobs` page.

**Stop on a non-finite streak.** Skipping non-finite batches looks safe and isn't: a job skipped
them for 12 minutes and made almost no progress (*verified*).

```python
class NonFiniteGuard:
    """Raise after `limit` consecutive non-finite losses instead of skipping them for ever."""
    def __init__(self, limit=5):
        self.limit, self.streak = limit, 0

    def check(self, loss):
        if torch.isfinite(loss):    # a host-device sync: for very short steps, count on the
            self.streak = 0         # GPU and check once per logging window instead
            return True
        self.streak += 1
        if self.streak >= self.limit:
            raise RuntimeError(f"{self.streak} non-finite losses in a row; stopping")
        return False                # the caller skips this batch
```

**Refuse an epoch with no batches.**

```python
n = 0
for batch in loader:
    n += 1
    ...
if n == 0 and not resumed_mid_epoch:   # the tail of a resumed epoch may rightly be empty
    raise RuntimeError("epoch yielded no batches: check sampler bucket size, batch size, drop_last")
```

**Never pad very different lengths together.** When a run mixes sources of very different
sequence length, keep them in separate streams and alternate batches between them, rather than
one pool that pads short items to the long ones (*verified*: 16× padding and a crash).

**Time the data wait,** as above: one sync per logging window.

## Spending ladder

- **Climb from the cheapest rung:** CPU dry run, then a fraction, then a 15-minute throughput
  check, then a short run with evaluation, then the full run. Each rung is a gate; a failure
  stops the climb.
- **Parallel short runs** only when the quota allows, each gated on its own.
- **Stop early** on a failed gate or a met stop rule. GPU-hours already spent are not a reason
  to go on.
- **Leave unused budget unused.**

## Account for every hour

`hpcnav allocation` gives the GPU-hours used this period and when the allocation runs out at
this rate. For one job, take its window from the scheduler's own record (`hpcnav status JOB
--json`, under `facts`): from allocation to the end, not from when you remember submitting.
Count every restart: each one held the GPU. Whether a fraction is billed as a fraction is the
facility's answer; until you know it, give both fraction × wall hours and whole-GPU wall hours.

## Report back

After any GPU work, in this order:
1. anything still holding a GPU, first, always;
2. GPU-hours used, how fractions were counted, and the total against the allocation
   (`hpcnav allocation`);
3. what the GPU was doing (the verdict and its evidence) and what you changed because of it;
4. gates passed or failed, and where the stop rule stands;
5. what you couldn't check, and every error verbatim.
