---
id: python-environments
title: Python packages, environments and images
when: installing Python packages, setting up or repairing a virtual environment, using an NVIDIA NGC image, building a container image, or getting the researcher's code onto shared storage
source: {tag: docs, url: "https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/APOLLO_AGENT_GUIDE.md", note: "§6.6, the parts that hold on any cluster"}
---
A job's container is thrown away when the job ends, so a `pip install` inside it goes with it.
Two durable answers: a virtual environment on shared storage (quick, no Docker needed) or a
container image of your own (reproducible). Iterate with the first; freeze into the second once
the packages settle. The site's pages say which base images it publishes and whether images can
be registered for its web interface.

Evidence tags: *verified* (seen on a GPU cluster, with the date), *vendor docs*, *unverified*.

## A. A virtual environment on shared storage

Make it in a CPU-only job, so it costs no GPU time. Start from the CPU template:

```bash
hpcnav new-job cpu-check --name setup-env --out setup-env.yaml
```

and edit it along these lines (keep the image block the template has for the scheduler):

```yaml
command: [bash, -c, "python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt && pip freeze > requirements.lock"]
workdir: $WORKDIR/my-project
env:
  PIP_CACHE_DIR: $WORKDIR/.cache/pip
gpu: 0
cpu: 4
memory: 16G
expected_hours: 0.5
```

Then submit it, and read the result with `hpcnav status` and `hpcnav logs`:

```bash
hpcnav submit setup-env.yaml --reason "make the project's Python environment"
```

Later jobs activate it:
`command: [bash, -c, ". venv/bin/activate && exec python train.py"]`.

A second, separate job, with no setup of its own, activated a venv made this way and imported
its package; `which python` resolved to the shared copy in both (*verified* 2026-09-22).

Get these right, or they bite:

- **The venv is bound to the image's Python.** It records the interpreter's path, so a new base
  image can break it. Rebuild the venv when the image changes, and keep `requirements.txt` and
  the lock file in the project's repository.
- **Put the caches on shared storage too,** or every job downloads the same gigabytes again. In
  the spec's `env`:

  ```yaml
  env:
    HF_HOME: $WORKDIR/.cache/hf
    PIP_CACHE_DIR: $WORKDIR/.cache/pip
    TORCH_HOME: $WORKDIR/.cache/torch
    XDG_CACHE_HOME: $WORKDIR/.cache
  ```
- **Imports come from a network filesystem,** slower than an image layer. A trivial pure-Python
  import took 0.06 s (*verified*), but a large framework with thousands of files is untested
  (*unverified*). If jobs start slowly, suspect this first; an image is the fix.
- **No system packages.** There is no `sudo` in a job, so anything that needs `apt-get` goes into
  an image.

### On an NVIDIA NGC framework image

Images such as `nvcr.io/nvidia/pytorch:<yy.mm>-py3` ship a tuned torch, and pin it in two ways a
venv inherits unless you undo them (*verified* 2026-09-29 on `pytorch:25.06-py3`):

- **`PIP_CONSTRAINT=/etc/pip/constraint.txt` pins the image's torch.** A venv that needs a
  different torch clears it for the install: `PIP_CONSTRAINT= pip install ...`. Otherwise pip
  resolves against the image's version.
- **The image puts its own torch's `lib/` first on `LD_LIBRARY_PATH`.** A venv with its own torch
  sets `LD_LIBRARY_PATH` itself, or it loads the image's libtorch.
- **CUDA forward-compatibility libraries** (the image's `/usr/local/cuda/compat/lib`) loaded over
  a newer driver cause `CUDA error 803: system has unsupported display driver / cuda driver
  combination` (*vendor docs*). If you see it, take the compat directory off `LD_LIBRARY_PATH`.

Then:
1. **Probe the image first, in a CPU job:** Python, torch and CUDA versions,
   `env | grep -i -e pip -e ld_library`, and which tools are missing (that image had no
   `ffmpeg`).
2. **Build in a CPU job,** caches on shared storage, `pip freeze` into a lock file kept in the
   repository. Rebuild when the image changes.
3. **Test once on a GPU fraction** (ask first): import torch and run one CUDA operation. A CPU
   job can't test CUDA start-up.

## B. A container image of your own

The durable, reproducible answer, for anything that runs more than a few times or that someone
else must reproduce. Start from the site's base image if it publishes one, so its tooling still
works:

```dockerfile
FROM <base image>:<tag>
# System packages go here: there is no sudo in a job.
RUN apt-get update && apt-get install -y --no-install-recommends <packages> \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
```

```bash
docker buildx build --platform linux/amd64 -t <user>/<image>:v1 . --push
```

- **Logging in to the registry (`docker login`) is the researcher's step,** once. Never type or
  store their password or token.
- **Build for `linux/amd64`** when building on an Apple Silicon Mac: GPU nodes are usually
  x86-64 (the site's pages say), and an arm64 image fails when pulled or run.
- **Tag versions (`v1`, `v2`), never `latest`.** Nodes cache images, so a moving `latest` gives
  runs you can't reproduce and stale copies you can't explain. A tag also lets you roll back.
- **Assume the image is public,** as registry repositories usually are so the cluster can pull
  without credentials. Code and dependencies only: no data, no credentials, no weights under a
  restrictive licence.
- **A first pull of a large image takes minutes on each new node, with any GPU already
  allocated.** Keep images lean and try a new one in a CPU job first.

## Getting code onto shared storage

Jobs run code that is already on shared storage, or in the image. In order of preference:
1. **`git clone` or `git pull` inside a CPU job,** submitted with `hpcnav submit`, when the
   repository is reachable from the cluster without credentials.
2. **A directory from the researcher's computer or another store:** `hpcnav move plan SRC DST`
   shows the route, sizes and steps without sending anything; then `hpcnav move start` (it waits
   for approval) and `hpcnav move check` against the source's manifest.

An image is the wrong carrier for code still changing: every change needs a new tag and a fresh
pull on each node. Never paste a long script into the spec's `command`: schedulers limit its
length, and `hpcnav submit` says so when it's too long. Put the script on shared storage and run
it from there.

Keep a `tools/` folder in the project's directory on shared storage with the few scripts jobs run
themselves, such as `step_profile.py` and `loader_bench.py` (see `gpu-efficiency`).
