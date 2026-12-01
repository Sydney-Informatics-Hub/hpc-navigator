---
id: resources
title: Choosing resources on Apollo
when: sizing a job on Apollo (GPUs, a fraction, cores, memory, /dev/shm), picking an image, or reading the site's presets, environments and templates
source: {tag: docs, url: "https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/APOLLO_AGENT_GUIDE.md", note: "§5, §5.1, §5.2"}
---
## What a job costs

Apollo is fee-for-service. GPU use is billed to the billing codes the project gave when it was
provisioned (see the human step `dashr-provisioning`); rates are subsidised for University of
Sydney researchers, and each Chief Investigator has a small free tier for trial. An idle GPU left
held overnight spends someone's grant.

- A GPU is charged from the moment it is allocated: while the image is pulled (about 6 minutes for
  a multi-GB image on a cold node), and while a workspace sits idle.
- CPU-only jobs are free against the allocation (fact `free-cpu-jobs`), but they still take cores
  and memory on a shared node. Use them for checks, data preparation and file work.
- The scheduler does not enforce a project's own allocation. `hpcnav allocation` keeps the count;
  report it after GPU work.
- Whether a fraction is billed as a fraction is not known (fact `fraction-charging`). When you
  quote GPU-hours, say whether you counted fraction × wall time or whole-GPU wall time.

## Sizing a job

`hpcnav submit` takes `gpu`, `cpu` and `memory` from the job spec. Ask for the smallest that can do
the work: a fraction to test a code path, a whole GPU for real training or for timing.

The site's admins keep named compute presets, which show what sizes they intend. Reading them is
free and allowed:

```bash
runai compute list -p PROJECT
```

Each preset lists GPU devices, GPU memory and CPU memory, from a tenth of a GPU up to several GPUs,
plus CPU-only ones. Read the CPU memory column: a whole GPU with a token amount of RAM stalls a
data-heavy pipeline, and is the most common bad pick. `small-fraction` in particular has almost no
RAM (fact `small-fraction-ram`), so give any real check its own `cpu` and `memory`.

### Fractions

Write `gpu: 0.1` (or another fraction) in the spec. Inside the job, a fraction's memory figure is
its own share, but its busy figure is the whole GPU's (fact `fraction-memory-and-busy`). So a high
busy reading on a fraction does not show that this job is busy; judge it with `hpcnav verdict JOB`.
A fraction is time-shared with other jobs, so timings on one are not throughput figures.

### Threads

Pods have no CPU limit, and `nproc` shows the whole node (quirk `nproc-shows-node`). Libraries then
start one thread per node core and run several times slower. `hpcnav submit` sets
`OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS` and `NUMEXPR_NUM_THREADS` to the
spec's `cpu`. In PyTorch code also call `torch.set_num_threads(<cpu>)`. Data loader workers are
already single-threaded.

### /dev/shm for data loaders

Without a large `/dev/shm` it is 64 MB, and PyTorch DataLoader workers crash (quirk `small-shm`,
error `shm-bus-error`). `hpcnav submit` asks for a large one whenever the job asks for a GPU. A
CPU-only job with DataLoader workers needs it too: set it in the spec.

```yaml
extensions:
  runai:
    large_shm: true
```

## Images, environments and templates

Jobs run container images; there is no Apptainer and no sudo (fact `no-ssh`). Site checks use
`nvcr.io/nvidia/pytorch:25.06-py3`, which is cached on the nodes. The general page
`python-environments` covers virtual environments on the PVC and building your own image.

Two site assets are worth reading before you invent settings (both lists are allowed reads):

```bash
runai environment list -p PROJECT
runai template list -p PROJECT
```

- An **environment** pairs a base image with the tooling the web UI needs, such as a Jupyter
  server and its CONNECT button. SIH's environments name the site's base images: when you build an
  image for a UI workload, start `FROM` the one behind that environment so its tooling still works.
  The guide's [image page](https://sydney-informatics-hub.github.io/gpu-cluster-onboarding-guide/notebooks/docker_image_reference.html)
  lists what SIH's `sydneyinformaticshub` images hold (CUDA, Python, PyTorch and more); it is a
  snapshot, so for exact versions run the image's own `pip list` in a free CPU-only job.
- A **template** pre-fills a whole workload: image, compute and often storage. Templates are for
  workloads the researcher launches from the web UI (page `workspaces`). `hpcnav submit` does not
  take one; to reuse a template's choices in a job, read it with `runai template describe` and
  copy the image and sizes into the spec. A template marked `Mandatory fields missing` needs extra
  settings before it will submit.

The CLI can only read environments and templates. Registering a new one, so others can pick an
image from the web UI, is an admin step (human step `register-environment`).
